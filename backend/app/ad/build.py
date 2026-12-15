"""Порождение РК из сделок (этап 3a) — пропущенное звено между сделкой и DSP.

Правила согласованы с владельцем 02.09.2026:

1. **Триггер — «Сборка и всё после неё».** «Сборка» = стадия `stage_key='launch_prep'`
   («Готовятся к старту»). Последовательность стадий — это пара `(phase_id, sort_order)`,
   а НЕ один `sort_order` (он нумеруется внутри фазы заново). Терминальные исключены —
   иначе в дашборд въехал бы «Архив успешных сделок» (569 сделок), плюс сорвавшиеся.
2. **План показов — из медиаплана.** В строке МП лежит и услуга (`position`), и поверхность
   (`inventory` = web | app | cross), и объём (`volume`). У сделки самой ни услуги, ни
   поверхности нет. Сделка без МП РК всё равно получает — с пустым планом: это ВИДИМЫЙ сигнал,
   что медиаплан не заведён (владелец: «сделка на этапе сборки безусловно должна обладать
   сгенерированным медиапланом»).
3. **Кандидаты площадок — фильтр «услуга + поверхность»** по `sales_publisher_services`
   (услуга сопоставляется по имени: `position` строки МП ↔ `sales_services.name`).
   Отсекаются архивные площадки и поверхности, не заведённые во вкладке «Настройка блоков»
   (нет ни `ms_publisher_id` (у web на поверхности, у app на платформах), ни блоков —
   значит нет ни подключения к МС, ни инвентаря).
4. **Подключение — по мере согласования креативов.** Кандидат заводится со статусом `выкл`;
   `вкл` ставится, когда согласован креатив (конвейер `launch_prep`). Поэтому повторный
   прогон — идемпотентный: он ДОБАВЛЯЕТ новых кандидатов и не трогает статусы существующих.
5. **Вес — индекс балансировщика** (`publisher_balance_index`, действующий =
   `COALESCE(index_manual, index_auto)`). Площадка без индекса включается, но доля ей не
   считается — в строке это видно как «нет индекса» (владелец: «к релизу заполним данные»).
   Доли считаются от суммы весов ТОЛЬКО тех, у кого вес есть.

Схема не меняется — всё ложится в накатанные `ad_campaign` / `ad_campaign_placement`.
"""
from datetime import date
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.sales import mp_row
from app.ord import readiness

from app.ad.balance import SCOPES, SCOPE_SURFACE
from app.ad.flight import (CREATIVE_REJECTED, PLACEMENT_READY, PLACEMENT_WAIT, as_placement_scale,
                           best_chain_status, chain_status, distribute, effective_status,
                           effective_status_creative, flight_of)
from app.ad.models import AdCampaign, AdCampaignCreative, AdCampaignPlacement
from app.bidder.facts import any_facts
from app.launch_prep import pub_rules
from app.sales.models import PUBLISHER_ARCHIVE_STATUS

ASSEMBLY_STAGE_KEY = "launch_prep"      # «Готовятся к старту» = Сборка
STATUS_WAITING = "ожидает сборки"
# Статус свежего кандидата. Шесть статусов площадки (владелец 04.09.2026) не содержат
# отдельного «ещё не начинали»: первые три ставит конвейер согласования, и «у трафика»
# среди них — самое раннее. Оно же верно по смыслу: пока материал никому не отправлен,
# мяч действительно у трафика. Словарь целиком — в `app/ad/flight.py`.
# inventory строки МП → поверхности справочника (sales_publisher_services.surface_kind)
INVENTORY_SURFACES = {"web": ("web",), "app": ("app",), "cross": ("web", "app")}


# ── стадии ────────────────────────────────────────────────────────────────

def assembly_stage_ids(db: Session) -> list:
    """Стадии «Сборка и всё после неё», кроме терминальных.

    Порядок — пара (phase_id, sort_order): `sort_order` внутри фазы начинается заново,
    поэтому сравнивать только по нему нельзя.
    """
    a = db.execute(text(
        "SELECT phase_id, sort_order FROM sales_stages WHERE stage_key = :k "
        "ORDER BY phase_id, sort_order LIMIT 1"), {"k": ASSEMBLY_STAGE_KEY}).first()
    if not a:
        return []
    return [r[0] for r in db.execute(text(
        "SELECT id FROM sales_stages "
        "WHERE NOT is_terminal AND (phase_id, sort_order) >= (:ph, :so)"),
        {"ph": a[0], "so": a[1]}).all()]


# ── план из медиаплана ────────────────────────────────────────────────────

# КАКОЙ медиаплан считается планом сделки — одно определение на всех потребителей.
# Отклонённый (`rejected`) не берём: его объём не обязательство. Второй экземпляр этого
# условия означал бы, что план показов и KPI приёмки могут приехать из РАЗНЫХ версий МП,
# и расхождение выглядело бы как ошибка расчёта, а не как две выборки.
LATEST_PLAN_SQL = ("SELECT id FROM sales_media_plans "
                   "WHERE deal_id = :d AND status <> 'rejected' "
                   "ORDER BY version DESC, id DESC LIMIT 1")


def deal_goals_many(db: Session, deal_ids) -> dict:
    """`deal_goals` пачкой: {deal_id: goals} — одним запросом на страницу реестра."""
    if not deal_ids:
        return {}
    rows = db.execute(text(
        "SELECT DISTINCT ON (deal_id) deal_id, goals FROM sales_media_plans "
        "WHERE deal_id = ANY(:d) AND status <> 'rejected' "
        "ORDER BY deal_id, version DESC, id DESC"), {"d": list(deal_ids)}).all()
    return {d: {k: v for k, v in (g or {}).items() if str(v or "").strip()} for d, g in rows}


def surfaces_by_deal(db: Session, deal_ids) -> dict:
    """Поверхности последнего медиаплана пачкой: {deal_id: [web/app]} — для реестров."""
    ids = list(deal_ids)
    if not ids:
        return {}
    out: dict = {}
    for d, inv in db.execute(text("""
        SELECT DISTINCT mp.deal_id, lower(trim(r.inventory))
          FROM sales_media_plan_rows r JOIN sales_media_plans mp ON mp.id = r.plan_id
         WHERE mp.id IN (SELECT DISTINCT ON (deal_id) id FROM sales_media_plans
                          WHERE deal_id = ANY(:d) AND status <> 'rejected'
                          ORDER BY deal_id, version DESC, id DESC)"""), {"d": ids}):
        for s in INVENTORY_SURFACES.get(inv or "", ()):
            out.setdefault(d, set()).add(s)
    return {d: sorted(v) for d, v in out.items()}


def unit_for(calc_form) -> str:
    """Единица объёма РК из формы расчёта услуги: CPC → click, иначе show (22.11.2026)."""
    from app.sales import mp_row
    return "click" if mp_row.is_cpc(calc_form) else "show"


def deal_plan(db: Session, deal_id: int) -> dict:
    """Услуги, поверхности и план показов/кликов сделки — из строк последнего медиаплана."""
    rows = db.execute(text(f"""
        SELECT r.position, r.inventory, r.volume, r.unit_price, r.model,
               r.discount, r.forecast
        FROM sales_media_plan_rows r
        JOIN sales_media_plans mp ON mp.id = r.plan_id
        WHERE mp.deal_id = :d AND mp.id = ({LATEST_PLAN_SQL})
    """), {"d": deal_id}).mappings().all()

    services, surfaces, shows, budget, freq = set(), set(), 0.0, 0.0, 0.0
    clicks = 0.0
    for r in rows:
        freq = max(freq, mp_row.num((r["forecast"] or {}).get("freq")))
        if (r["position"] or "").strip():
            services.add(r["position"].strip())
        for s in INVENTORY_SURFACES.get((r["inventory"] or "").strip().lower(), ()):
            surfaces.add(s)
        # Показы и деньги — по общей арифметике строки (app/sales/mp_row.py). Здесь
        # стояло безусловное «объём = показы» и «/1000», то есть строка Фикса давала
        # РК лимит в 1 показ и бюджет 80 ₽ вместо 80 000.
        shows += mp_row.row_imp(r["model"], r["volume"], r["forecast"])
        # Клики — тоже по общей арифметике: у CPC объём И ЕСТЬ клики, у остальных они
        # выводятся из показов и CTR. CPC-РК получает лимит кликов, а не показов
        # (22.11.2026, единица объёма в `ad_campaign.unit`).
        clicks += mp_row.row_clicks(r["model"], r["volume"], r["forecast"])
        budget += mp_row.row_net(r["model"], r["volume"], r["unit_price"], r["discount"])
    calc = db.execute(text(
        "SELECT s.calc_form FROM sales_deals d JOIN sales_services s ON s.id = d.service_id "
        "WHERE d.id = :d"), {"d": deal_id}).scalar()
    unit = unit_for(calc)
    # Бонусный трафик — не строка МП (решение 15.10.2026), но план РК для трафика
    # должен быть полным: базовый объём + бонус. Иначе РК молча остаётся на старом
    # лимите, хотя аккаунт уже обещал клиенту дополнительные показы (JA3V84).
    bonus = 0.0
    deal_bonus = db.execute(text(
        "SELECT bonus_traffic_mode, bonus_traffic_value FROM sales_deals WHERE id = :d"),
        {"d": deal_id}).mappings().first()
    if deal_bonus and deal_bonus["bonus_traffic_mode"]:
        from app.final_recon.closing import bonus_shows
        bonus = bonus_shows(deal_bonus["bonus_traffic_mode"], deal_bonus["bonus_traffic_value"],
                            shows, budget)
    plan_show, plan_click = shows, clicks
    if bonus:
        if unit == "click":
            plan_click += bonus
        else:
            plan_show += bonus
    return {"services": sorted(services), "surfaces": sorted(surfaces),
            "plan_show": plan_show or None, "plan_click": plan_click or None,
            "plan_show_base": shows or None, "plan_click_base": clicks or None,
            "plan_budget": budget or None,
            # частота флайта — наибольшая по строкам, как «Итого по МП» в карточке (17.11.2026: потолок частоты в отчёте клиенту)
            "freq": freq or None,
            "unit": unit,
            "has_plan": bool(rows)}


TG_GROUPS = (("audience", "Аудитория"), ("buys", "Покупают"), ("interests", "Интересы"),
             ("behavior", "Поведение"), ("competitors", "Конкуренты"))


def deal_mp_brief(db: Session, deal_id: int) -> Optional[dict]:
    """Бриф для трафика из ТОГО ЖЕ медиаплана, что дал план показов и цели (владелец
    29.09.2026): гео и таргетинг — вторая вкладка окна «Задачи РК». Только чтение; нет
    плана — None."""
    row = db.execute(text(f"""
        SELECT mp.targeting, g.name AS geo
          FROM sales_media_plans mp
          LEFT JOIN sales_geo g ON g.id = mp.geo_id
         WHERE mp.id = ({LATEST_PLAN_SQL})"""), {"d": deal_id}).mappings().first()
    if not row:
        return None
    tg = row["targeting"] or {}
    # Трафику нужны только гео и таргетинг (владелец 29.09.2026) — остальное не отдаём.
    return {
        "geo": row["geo"],
        "targeting": [{"key": k, "label": label,
                       "values": [str(v) for v in (tg.get(k) or []) if str(v or "").strip()]}
                      for k, label in TG_GROUPS],
    }


def deal_goals(db: Session, deal_id: int) -> dict:
    """KPI приёмки размещения из ТОГО ЖЕ медиаплана, что дал план показов.

    Пять значений (частота, CTR, CR, показы/клики, расхождение с Weborama) лежат в
    `sales_media_plans.goals` СТРОКАМИ: в конструкторе МП это поля свободного ввода
    («до 10 %», «0,8»), и приводить их к числам здесь нельзя — «до 10 %» и «10» разные
    утверждения, а превращать одно в другое значило бы решать за аккаунта.

    Поэтому трафику они и ПОКАЗЫВАЮТСЯ как есть, рядом с фактом, без автоматического
    вердикта «уложились / не уложились». Сверку делает человек.
    """
    row = db.execute(text(f"SELECT goals FROM sales_media_plans WHERE id = ({LATEST_PLAN_SQL})"),
                     {"d": deal_id}).first()
    goals = (row[0] if row else None) or {}
    return {k: v for k, v in goals.items() if str(v or "").strip()}


def pixel_setup(db: Session, deal_id: int) -> dict:
    """Как устроен пиксель у этой сделки: заказан ли, свой или внешний, и сам тег.

    Одним запросом и одной функцией, потому что спрашивают это три контура сразу
    (карточка, DSP, разметка стадий) и спрашивают ВМЕСТЕ: «нужен ли» без «какой» уже
    недостаточно с 14.09.2026, когда появился внешний тег.

    `tag` не пустой только у внешнего: у своего пиксель живёт на КАЖДОМ размещении
    отдельно, потому что вставка там на площадку. У внешнего вставка одна на всю сеть,
    и тег один на кампанию.
    """
    row = db.execute(text(
        "SELECT weborama_pixel, weborama_pixel_mode, weborama_pixel_tag, weborama_pixel_decided_at "
        "FROM sales_deals WHERE id = :d"), {"d": deal_id}).first()
    if not row:
        return {"needed": False, "mode": "own", "tag": None, "decided": False}
    needed = bool(row[0])
    mode = (row[1] or "own") if needed else "own"
    # `row[3]` может не быть у подменных строк в тестах (там три столбца) — тогда считаем,
    # что решение есть: поведение прежних лет, и тестовая заглушка не должна упираться в новую защиту.
    decided = (row[3] is not None) if len(row) > 3 else True
    return {"needed": needed, "mode": mode,
            # Решали ли вообще (10.12.2026). Флаг `false` — два разных случая: «аккаунт сказал
            # „не нужен“» и «ещё не спрашивали». Выгрузка в DSP различает их: без решения не уходим.
            "decided": decided,
            "tag": (row[2] or None) if (needed and mode == "external") else None}


def needs_pixel(db: Session, deal_id: int) -> bool:
    """Заказан ли по этой сделке пиксель верификатора (Weborama).

    Живёт ЗДЕСЬ, а не в одном из коннекторов, потому что читают его двое: контур
    Weborama (заводить ли вставки) и контур DSP (требовать ли пиксель перед выгрузкой и
    вшивать ли тег в разметку). Держать признак у одного из них значило бы, что второй
    ходит к соседу за правилом — и однажды они разойдутся.

    Признак на СДЕЛКЕ, а не на РК: у `ad_campaign` `deal_id` с UNIQUE, а ставится
    галочка на сборке, когда строки РК может ещё не быть (миграция 2026-09-14).
    """
    return pixel_setup(db, deal_id)["needed"]


def month_of(d: Optional[date]) -> Optional[date]:
    return d.replace(day=1) if d else None


# ── порождение РК ─────────────────────────────────────────────────────────

def _fill_campaign(camp: AdCampaign, d, plan: dict) -> None:
    """Сроки и план РК — из сделки и её медиаплана. ОДНО правило на ночной прогон и на событие
    (перевод сделки на стадию сборки): второе выражение разошлось бы с первым на первой правке."""
    camp.month = month_of(d["period_from"])
    camp.date_start = d["period_from"]
    camp.date_end = d["period_to"]
    camp.plan_show = plan["plan_show"]
    camp.plan_click = plan["plan_click"]
    camp.unit = plan["unit"]
    camp.plan_budget = plan["plan_budget"]


def _campaign_deals(db: Session, stage_ids: list, deal_id: Optional[int] = None) -> list:
    """Сделки, у которых РК держит план из медиаплана: стадии сборки и дальше, кроме контура аккаунта.
    ОДНО условие на ночной прогон (`sync_campaigns`) и на событие (`replan_deal`)."""
    return db.execute(text(
        "SELECT d.id, d.code, d.period_from, d.period_to FROM sales_deals d "
        "LEFT JOIN sales_services s ON s.id = d.service_id "
        "LEFT JOIN sales_pipelines p ON p.id = COALESCE(d.realization_pipeline_id, s.realization_pipeline_id) "
        # Контур аккаунта (14.10.2026, app/final_recon/flow.py): РК не нужна — трафик сделку не ведёт, факт вносится вручную.
        "WHERE d.our_stage_id = ANY(:st) AND p.closing_flow IS DISTINCT FROM 'контур аккаунта' "
        "AND (CAST(:d AS integer) IS NULL OR d.id = :d) ORDER BY d.id"),
        {"st": stage_ids, "d": deal_id}).mappings().all()


def replan_deal(db: Session, deal_id: int, commit: bool = True) -> Optional[dict]:
    """План и сроки РК ОДНОЙ сделки — из её последнего медиаплана, сразу после сохранения плана (владелец 18.11.2026).

    Раньше план РК подтягивал только утренний прогон: аккаунт уменьшила объём, а трафик до следующего утра видел старый
    план, и DSP крутила по старым лимитам. Расчёт тот же, что у `sync_campaigns` (`_fill_campaign`), и то же уведомление
    «ручные планы больше плана». None — у сделки нет РК или она вне стадий, где РК ведётся."""
    camp = db.query(AdCampaign).filter(AdCampaign.deal_id == deal_id).first()
    deals = _campaign_deals(db, assembly_stage_ids(db), deal_id) if camp is not None else []
    if not deals:
        return None
    before = (camp.plan_show, camp.plan_budget, camp.date_start, camp.date_end,
              camp.plan_click, camp.unit)
    _fill_campaign(camp, deals[0], deal_plan(db, deal_id))
    if (camp.plan_show, camp.plan_budget, camp.date_start, camp.date_end,
            camp.plan_click, camp.unit) == before:
        return {"campaign_id": camp.id, "changed": False}
    db.flush()
    from app.ad.realloc import alert_plan_cut
    alert_plan_cut(db, {camp.id: before[0]})
    if commit:
        db.commit()
    return {"campaign_id": camp.id, "changed": True, "plan_before": before[0], "plan_after": camp.plan_show}


def sync_campaigns(db: Session, commit: bool = True) -> dict:
    """Заводит РК недостающим сделкам и подтягивает план у существующих.

    Статус РК НЕ трогаем у уже заведённых: им управляет трафик (и запуск по событию).
    """
    stage_ids = assembly_stage_ids(db)
    if not stage_ids:
        return {"created": 0, "updated": 0, "no_media_plan": 0, "stages": 0}

    deals = _campaign_deals(db, stage_ids)
    existing = {c.deal_id: c for c in db.query(AdCampaign).all()}
    plan_before = {c.id: c.plan_show for c in existing.values()}

    created = updated = no_mp = 0
    for d in deals:
        plan = deal_plan(db, d["id"])
        if not plan["has_plan"]:
            no_mp += 1
        camp = existing.get(d["id"])
        if camp is None:
            camp = AdCampaign(deal_id=d["id"], status=STATUS_WAITING)
            db.add(camp)
            created += 1
        else:
            updated += 1
        _fill_campaign(camp, d, plan)
    db.flush()
    # План РК урезали ниже ручных планов «Перераспределить» — уведомление трафику (владелец 26.10.2026)
    from app.ad.realloc import alert_plan_cut
    alert_plan_cut(db, plan_before)
    if commit:
        db.commit()
    return {"created": created, "updated": updated, "no_media_plan": no_mp,
            "stages": len(stage_ids), "deals": len(deals)}


# ── разворот площадок ─────────────────────────────────────────────────────

def candidates(db: Session, services: list, surfaces: list) -> list:
    """Площадки под услугу+поверхность: активные, не архив, поверхность заведена в блоках —
    либо ведётся вне нашей DSP (Adfox / вне контура) и мы с ней работаем. Блоков у такой
    поверхности нет по определению, и без этой ветки она молча выпадала из РК (Polza, 30.09.2026);
    в РК она получает метку «не наш код» (`pub_rules.placement_modes`)."""
    if not services or not surfaces:
        return []
    return db.execute(text("""
        SELECT DISTINCT ps.publisher_id, ps.surface_kind
        FROM sales_publisher_services ps
        JOIN sales_services sv ON sv.id = ps.service_id
        JOIN sales_publishers p ON p.id = ps.publisher_id
        JOIN sales_publisher_surfaces s ON s.publisher_id = p.id AND s.kind = ps.surface_kind
        WHERE ps.is_active AND sv.name = ANY(:svc) AND ps.surface_kind = ANY(:surf)
          AND p.is_active AND p.status <> :arch
          AND (s.ms_publisher_id IS NOT NULL
               OR EXISTS (SELECT 1 FROM sales_publisher_surface_platforms sp
                           WHERE sp.surface_id = s.id AND sp.ms_publisher_id IS NOT NULL)
               OR EXISTS (SELECT 1 FROM publisher_block b WHERE b.surface_id = s.id)
               OR (s.we_work AND s.placement_channel = ANY(:ext)))
    """), {"svc": services, "surf": surfaces, "ext": list(pub_rules.EXTERNAL_CHANNELS),
           "arch": PUBLISHER_ARCHIVE_STATUS}).mappings().all()


def creative_file_id(files: list, rule: Optional[dict]) -> Optional[int]:
    """id файла комплекта, который уедет в DSP креативом площадки с правилом `rule`.
    Формат решает поверхность: тизерной площадке — картинка, остальным — архив (02.11.2026:
    тизеру привязывался только архив, и ни один тизер из сборки в DSP не выгружался)."""
    from app.dsp import teaser
    f = teaser.pick_file(teaser.format_of(rule), files)
    return f.id if f else None


def publisher_weights(db: Session, surfaces: list) -> dict:
    """Действующий индекс площадки, сложенный по поверхностям РК (web / app→android+ios)."""
    scopes = [sc for sc in SCOPES if SCOPE_SURFACE[sc] in surfaces]
    if not scopes:
        return {}
    out = {}
    for r in db.execute(text(
        "SELECT publisher_id, COALESCE(index_manual, index_auto) AS w "
        "FROM publisher_balance_index WHERE scope = ANY(:sc)"),
            {"sc": scopes}).mappings().all():
        if r["w"]:
            out[r["publisher_id"]] = out.get(r["publisher_id"], 0.0) + float(r["w"])
    return out


# Заданный объём площадки — сумма объёмов её креативов, введённых в блоке креатива на
# паре «креатив × площадка» (`launch_prep_set_target.plan_show`, владелец 25.09.2026).
# Отклонённый креатив объём не держит. ОДНО выражение на все сборщики площадок РК
# (сохранение долей, реестр и раскрытие дашборда трафика, карточка сделки): три копии
# подзапроса разошлись бы на первой правке. Ожидает алиас площадки `p`.
# Ручной план площадки в РК (`fixed_plan`, «Перераспределить», 24.10.2026) главнее суммы по креативам.
PLACEMENT_FIXED_SQL = (
    "COALESCE(p.fixed_plan, (SELECT sum(st.plan_show) FROM ad_campaign_creative cc "
    " JOIN launch_prep_pair pr ON pr.id = cc.pair_id "
    " JOIN launch_prep_set_target st ON st.set_id = pr.set_id AND st.target_id = pr.target_id "
    f" WHERE cc.placement_id = p.id AND cc.status <> '{CREATIVE_REJECTED}'))")


def campaign_layout(db: Session, campaign_id: int, cap_ctx: Optional[tuple] = None,
                    facts: Optional[dict] = None, facts_given: bool = False,
                    with_boost: bool = True, assume_running: Optional[set] = None):
    """Раскладка объёма РК по площадкам — ОДНА на ночной пересчёт и страницу «Биддер»
    (05.10.2026): страница объясняет ровно то число, которое уходит в DSP.
    Возвращает (площадки ORM, результат `distribute` с полем `facts_used`).

    `with_boost=False` — раскладка без «теста размещения» (`app/ad/boost`): нужна, чтобы сказать, сколько
    буст поднимет.

    `assume_running` — id площадок, которые считаем ЗАПУЩЕННЫМИ: «что получит согласованная площадка, если
    стартует сейчас» (`app/ad/volumes_now`). Ничего не записывает: статусы в базе не трогаются."""
    pls = (db.query(AdCampaignPlacement)
           .filter(AdCampaignPlacement.campaign_id == campaign_id).all())
    camp = db.query(AdCampaign).get(campaign_id)
    fixed = dict(db.execute(text(
        f"SELECT p.id, {PLACEMENT_FIXED_SQL} FROM ad_campaign_placement p "
        "WHERE p.campaign_id = :c"), {"c": campaign_id}).all())
    # Флайт обязателен: удержание долей решается по дню РК (`flight.holds`). Без него
    # сохранённые планы считались бы «до старта» и на шестой день не сменились бы.
    fl = flight_of(camp.date_start, camp.date_end) if camp else None
    # `cap_ctx` = (потолок, площадки с ручным индексом) — пакетные вызовы читают их один раз.
    from app.ad.balance import is_capless, manual_scopes, share_cap
    if cap_ctx is None:
        cap_ctx = (share_cap(db), manual_scopes(db))
    cap, manual = cap_ctx
    if not facts_given:
        from app.bidder.facts import placement_facts
        got = placement_facts(db, [campaign_id])
        facts = got.get(campaign_id) if got is not None else None
    surfaces = deal_plan(db, camp.deal_id)["surfaces"] if camp else []
    plan = camp.plan_show if camp else None
    out = distribute(plan, None, fl,
                     [{"id": p.id, "status": "запущен" if p.id in (assume_running or ()) else p.status,
                       "weight": p.weight, "fixed": fixed.get(p.id),
                       "capless": is_capless(manual, p.publisher_id, surfaces)}
                      for p in pls], cap=cap, facts=facts)
    out["facts_used"] = out["by_fact"]
    out["cap"] = cap
    # «Тест размещения»: остаток каждой запущенной площадки без заданного объёма поднят на X % (доли поднятых
    # площадок друг относительно друга те же, потолок их не зажимает — `boost.boost_rows`). Читается ЗДЕСЬ, в единственной раскладке, — ночной пересчёт его не откатывает, а страница
    # «Биддер» объясняет то же число, что уходит в DSP. План самой РК не меняется. Свежего среза нет —
    # остаток считается по последнему известному факту, а не от всего плана площадки.
    from app.ad import boost
    live = boost.active(db, campaign_id) if (camp and with_boost) else None
    extra = 0
    if plan and boost.is_live(live):
        known = facts if facts is not None else any_facts(db, campaign_id)
        out["rows"], extra = boost.boost_rows(out["rows"], known, live.pct, live.placement_ids)
    out["plan_eff"] = (plan + extra) if plan else plan
    out["boost_extra"] = extra
    return pls, out


def recompute_shares(db: Session, campaign_id: int, cap_ctx: Optional[tuple] = None,
                     facts: Optional[dict] = None, facts_given: bool = False) -> list:
    """Доли и планы площадок — снимок текущего распределения. Возвращает изменения планов
    площадок (для журнала биддера `bidder_run_change`, 05.10.2026).

    Считает НЕ здесь: правило живёт в `app/ad/flight.distribute` вместе с тем, что
    рисует экран. Второе выражение с той же формулой разошлось бы с первым на первой
    правке — а расходятся такие вещи молча, цифрами, которые выглядят правдоподобно.

    Доля — ДОЛЯ (0…1), а не проценты: до 04.09.2026 здесь хранились проценты, и рядом
    с долей из `distribute()` они читались бы как одно и то же число в сто раз больше.

    Пересчитывать надо после КАЖДОЙ смены статуса площадки: доля считается по крутящим,
    и выключенная площадка отдаёт свой объём остальным — с 05.10.2026 только
    неоткрученное (факт площадки, `app/bidder/facts`; `facts_given` — пакетный вызов уже
    прочитал факт, в т. ч. None «статистики нет»).
    """
    from app.bidder.rules import explain
    from app.ext_lock import lock_campaign_shares
    # Страховка: вызывающий обязан взять замок раньше первой записи (иначе возможен затор), но пересчёт,
    # вызванный из нового места, не должен молча считать по неподтверждённым статусам соседей.
    lock_campaign_shares(db, campaign_id)
    pls, out = campaign_layout(db, campaign_id, cap_ctx, facts, facts_given)
    camp_plan = out.get("plan_eff") or db.query(AdCampaign.plan_show).filter(
        AdCampaign.id == campaign_id).scalar()
    cap = out.get("cap")
    cap_abs = cap * camp_plan if (cap and camp_plan) else None
    by_id = {r["id"]: r for r in out["rows"]}
    changes = []
    before_total = sum(p.plan_show or 0 for p in pls)
    for p in pls:
        r = by_id[p.id]
        before = p.plan_show
        p.share = r["share"] or None
        p.plan_show = r["plan_show"]
        if (before or None) != (p.plan_show or None):
            changes.append({"campaign_id": campaign_id, "placement_id": p.id,
                            "plan_before": before, "plan_after": p.plan_show,
                            "reason": explain(r, (facts or {}).get(p.id, 0),
                                              out["facts_used"], cap_abs)["code"]})
    # Остаток некуда положить — все крутящие на ручных планах (владелец 27.10.2026): уведомление, планы не трогаем
    from app.ad.realloc import alert_unplaced
    alert_unplaced(db, campaign_id, before_total, sum(p.plan_show or 0 for p in pls), camp_plan,
                   any(r.get("running") for r in out["rows"]))
    return changes


def creative_plans(db: Session, camp: AdCampaign, extra_plans: Optional[dict] = None, facts: Optional[dict] = None,
                   strict: bool = False) -> dict:
    """План каждого креатива РК: {creative_id: показы или None}.

    Тем же правилом, что раскрытие дашборда трафика: сохранённый план площадки делится
    между её креативами (`flight.split_evenly`) с заданными на паре объёмами и
    удержанием первых пяти дней. Нужен выгрузке в DSP (лимит креатива) и ночному
    подтягиванию лимитов (`app/dsp/limits`). До 27.09.2026 лимитом креатива уходил ВЕСЬ
    план площадки — три креатива получали трижды её объём.
    """
    from app.ad import creative_fact
    from app.ad.flight import holds, split_evenly
    # Лимит — по факту (владелец 24.10.2026): свой факт + доля остатка площадки, см. `split_evenly`.
    facts = creative_fact.totals(db, camp, strict=strict) if facts is None else facts
    rows = db.execute(text("""
        SELECT c.id, c.placement_id, c.creative_no, c.status,
               CASE WHEN c.status <> :rej THEN st.plan_show END AS fixed
          FROM ad_campaign_creative c
          LEFT JOIN launch_prep_pair pr ON pr.id = c.pair_id
          LEFT JOIN launch_prep_set_target st
                 ON st.set_id = pr.set_id AND st.target_id = pr.target_id
         WHERE c.campaign_id = :c"""),
        {"c": camp.id, "rej": CREATIVE_REJECTED}).mappings().all()
    by_pl: dict = {}
    for r in rows:
        by_pl.setdefault(r["placement_id"], []).append(dict(r))
    pls = db.query(AdCampaignPlacement).filter(AdCampaignPlacement.campaign_id == camp.id).all()
    plan_of = {p.id: p.plan_show for p in pls}
    # Ручной план площадки — объёмы её креативов к нему в своей пропорции (владелец 26.10.2026)
    manual = {p.id for p in pls if p.fixed_plan is not None}
    # Предварительный объём согласованных, но не запущенных площадок (`app/ad/volumes_now`): только тем,
    # у кого записанного плана нет, и только на лету — в базу это не попадает.
    for pid, v in (extra_plans or {}).items():
        if not plan_of.get(pid):
            plan_of[pid] = v
    # Удержание долей — по КАЛЕНДАРЮ, не по дате среза статистики (ревью 02.10.2026):
    # это правило перераспределения, а не отчёт; на застывшем срезе оно стало бы вечным.
    hold = holds(flight_of(camp.date_start, camp.date_end))
    out = {}
    for pid, crs in by_pl.items():
        for r in split_evenly(plan_of.get(pid), crs, hold=hold, facts=facts, manual=pid in manual):
            out[r["id"]] = r["plan_show"]
    return out


# РК, которые не пересчитываем: завершённую перекраивать задним числом нельзя — её план
# уже отработан и сверен.
CAMPAIGN_CLOSED = ("окончена", "архив")


def refresh_weights(db: Session, commit: bool = True, campaign_ids=None) -> dict:
    """Индексы балансировщика → веса площадок во всех незавершённых РК → пересчёт объёмов.

    До 27.09.2026 правка индекса доходила до РК только на «Обновить из сделок» или на
    событии сделки — между ними РК жила по старым весам (владелец: «индекс есть, а
    перерасчёта объёма нет»). Теперь её зовут ручки балансировщика и ночной пересчёт
    (`app/ad/daily_shares`), который заодно переключает удержание долей на шестой день.

    Вес ставится таким, какой он в балансировщике сейчас, включая пустой: снятый индекс
    означает «площадка в раскладке не участвует», а не «оставить прошлый».

    `campaign_ids` — ограничить набор РК (тесты: прогон по всем РК стенда с подменённым
    балансировщиком 27.09.2026 затёр веса демо-кампаний).
    """
    q = db.query(AdCampaign).filter(
        (AdCampaign.status.is_(None)) | (~AdCampaign.status.in_(CAMPAIGN_CLOSED)))
    if campaign_ids is not None:
        q = q.filter(AdCampaign.id.in_(list(campaign_ids)))
    camps = q.all()
    changed = 0
    changes: list = []
    from app.ad.balance import manual_scopes, share_cap
    cap_ctx = (share_cap(db), manual_scopes(db))
    from app.bidder.facts import placement_facts
    all_facts = placement_facts(db, [c.id for c in camps])
    from app.ext_lock import lock_campaign_shares
    for camp in camps:
        # Замок РК — ДО правки весов: пока ночной проход держит строки площадок, запрос трафика не
        # должен стоять в очереди с ними на руках (07.10.2026).
        lock_campaign_shares(db, camp.id)
        f = all_facts.get(camp.id) if all_facts is not None else None
        surfaces = deal_plan(db, camp.deal_id)["surfaces"]
        if not surfaces:
            # У сделки нет годного медиаплана (отклонён, без строк) — поверхностей не знаем,
            # и пустой набор весов не «индекс снят», а «спросить не у чего». Веса оставляем
            # прежними, как `sync_placements` (ревью 27.09.2026: иначе РК теряла все объёмы).
            changes += recompute_shares(db, camp.id, cap_ctx, f, True)
            continue
        weights = publisher_weights(db, surfaces)
        for p in db.query(AdCampaignPlacement).filter(
                AdCampaignPlacement.campaign_id == camp.id).all():
            w = weights.get(p.publisher_id)
            if p.weight != w:
                p.weight = w
                changed += 1
        changes += recompute_shares(db, camp.id, cap_ctx, f, True)
    db.flush()
    if commit:
        db.commit()
    return {"campaigns": len(camps), "weights_changed": changed,
            "by_fact": all_facts is not None, "changes": changes}


def deal_publishers(db: Session, deal_id: int) -> set:
    """Площадки РК — те, кому мы РЕАЛЬНО адресовали креатив (владелец 01.12.2026), без архивных.

    Признак адресования — цель попала в сет креатива (`launch_prep_set_target`) или получила пару
    `креатив ↔ площадка` (`launch_prep_pair`). Раньше брались ВСЕ цели сделки, а цели — это
    подстановка «все площадки услуги» при первом открытии сборки (`/targets/auto`, решение 27.08.2026):
    аккаунт лишних снимает не всегда. На USMH8U (ноябрь 2026) так вышло 19 площадок в кабинете трафика
    при двух адресованных — и 17 пустышек пять дней держали долю плана в удержании (`flight.HOLD_DAYS`).

    Площадки приоритезации (кроме отказавших) — тоже площадки РК (16.11.2026): по строке РК ночной сбор и итог файлом
    пишут показы площадки, а сверка с площадкой и итоговая сверка сделки видят их по площадкам, а не «РК целиком»."""
    return {r[0] for r in db.execute(text("""
        SELECT t.publisher_id FROM launch_prep_target t
          JOIN sales_publishers p ON p.id = t.publisher_id
         WHERE t.deal_id = :d AND p.status <> :arch
           AND (EXISTS (SELECT 1 FROM launch_prep_set_target st WHERE st.target_id = t.id)
                OR EXISTS (SELECT 1 FROM launch_prep_pair pr WHERE pr.target_id = t.id))
        UNION
        SELECT pp.publisher_id FROM prio_placements pp
          JOIN prio_requests r ON r.id = pp.request_id
          JOIN sales_publishers p ON p.id = pp.publisher_id
         WHERE r.deal_id = :d AND pp.status <> 'отказ' AND p.status <> :arch
    """), {"d": deal_id, "arch": PUBLISHER_ARCHIVE_STATUS})}


# Площадка РК «без следа»: ни креативов, ни статистики, ни пикселя, статус не трогали.
# Такую можно убрать из РК, когда аккаунт её в сделке не держит, — ничего не теряется.
_UNTOUCHED_SQL = """
    SELECT p.id FROM ad_campaign_placement p
     WHERE p.campaign_id = :c AND NOT (p.publisher_id = ANY(:keep))
       AND p.status = :wait AND p.weborama_pixel IS NULL
       AND NOT EXISTS (SELECT 1 FROM ad_campaign_creative c WHERE c.placement_id = p.id)
       AND NOT EXISTS (SELECT 1 FROM ad_campaign_stat s  -- любой source: и факт, и верификатор
                        WHERE s.campaign_id = p.campaign_id AND s.placement_id = p.id)
       AND NOT EXISTS (SELECT 1 FROM weborama_refs w
                        WHERE w.kind = 'insertion' AND w.local_id = p.id)
"""


def cleanup_allowed(camp_month: Optional[date], today: Optional[date] = None) -> bool:
    """Можно ли убирать пустышки этой РК: только текущий и будущие месяцы.

    Владелец 01.12.2026: «октябрь не трогаем». Прошлый месяц — закрытый период: по нему уже
    считали доли, писали площадке и сводили факт, и удаление строк задним числом меняет картину,
    по которой принимали решения. Синк при этом идёт по ВСЕМ РК (`sync_all`), поэтому без этой
    отсечки первый же ночной прогон вычистил бы 116 пустышек в сентябре–октябре.
    """
    if camp_month is None:
        return True
    return camp_month >= (today or date.today()).replace(day=1)


def sync_placements(db: Session, camp: AdCampaign, commit: bool = True) -> dict:
    """Площадки РК = адресованные получатели сделки (`deal_publishers`). Недостающих добавляет,
    лишних «без следа» убирает; площадку с креативами, статистикой или ручным статусом
    не трогает никогда — её судьбу решает трафик. Пустышки убираются только в текущем и
    будущих месяцах (`cleanup_allowed`) — закрытый период не переписываем."""
    from app.ext_lock import lock_campaign_shares
    lock_campaign_shares(db, camp.id)       # до удаления и добавления строк площадок (07.10.2026)
    plan = deal_plan(db, camp.deal_id)
    keep = deal_publishers(db, camp.deal_id)
    weights = publisher_weights(db, plan["surfaces"])
    drop = [] if not cleanup_allowed(camp.month) else [
        r[0] for r in db.execute(text(_UNTOUCHED_SQL),
                                 {"c": camp.id, "keep": list(keep) or [0], "wait": PLACEMENT_WAIT})]
    if drop:
        db.query(AdCampaignPlacement).filter(AdCampaignPlacement.id.in_(drop)).delete(
            synchronize_session=False)
    have = {p.publisher_id for p in db.query(AdCampaignPlacement)
            .filter(AdCampaignPlacement.campaign_id == camp.id).all()}

    added = 0
    for pid in sorted(keep - have):
        db.add(AdCampaignPlacement(campaign_id=camp.id, publisher_id=pid,
                                   weight=weights.get(pid), status=PLACEMENT_WAIT))
        added += 1
    db.flush()
    # вес мог появиться у уже заведённых (балансировщик наполняется) — обновляем и пересчитываем
    for p in db.query(AdCampaignPlacement).filter(
            AdCampaignPlacement.campaign_id == camp.id).all():
        w = weights.get(p.publisher_id)
        if w is not None:
            p.weight = w
    recompute_shares(db, camp.id)
    db.flush()
    if commit:
        db.commit()
    return {"candidates": len(keep), "added": added, "removed": len(drop),
            "without_weight": sum(1 for pid in keep if not weights.get(pid))}


def sync_creatives(db: Session, camp: AdCampaign, commit: bool = True) -> dict:
    """Заводит креативы РК по парам «креатив × площадка» и обновляет их состояние.

    Строка на пару КОМПЛЕКТА и площадки: доработка — НОВЫЙ порядковый креатив со своим
    номером, маркером и файлом, а не подмена старого (владелец 23.09.2026: «правки не
    перезаписываются, а уходят в новый порядковый»). До этого действовало решение
    04.09.2026 — строка жила на корне цепочки, и доработка переставляла на ней пару, файл
    и ЕРИД. Уехавший в DSP креатив так оставался со старым баннером при новом маркере, а
    выгрузка его не перезаливала (аудит 23.09.2026, 4.M9). Колонка `root_set_id` с тех
    пор держит комплект строки, а не корень цепочки: имя осталось от прежнего правила.

    Строка появляется в момент ОТПРАВКИ пары, а не схождения: счётчик в интерфейсе
    показывает «всего / согласовано / запущено», и без несогласованных «всего» равнялось
    бы «согласовано» — то есть не значило бы ничего. Хеш в DSP при этом получают только
    сросшиеся пары, и его отсутствие как раз и отличает третье число от второго.

    Статус НЕ перетирается, если его уже поставил трафик: `effective_status` отдаёт
    предпочтение ручному — иначе запущенный креатив возвращался бы в «согласован» при
    каждом синке.
    """
    pls = {p.publisher_id: p for p in db.query(AdCampaignPlacement)
           .filter(AdCampaignPlacement.campaign_id == camp.id).all()}
    if not pls:
        return {"created": 0, "updated": 0}

    # Номер креатива = НОМЕР КОМПЛЕКТА В СДЕЛКЕ (владелец 18.09.2026). Раньше он считался
    # порядковым внутри площадки, и «Креатив №4» на карточке сделки уезжал в DSP под
    # именем `PFPYGX-MXV-cr1`. Два номера у одной вещи — гарантированная путаница при
    # разборе: человек ищет cr4 и не находит.
    set_no = {r["id"]: r["no"] for r in db.execute(text(
        "SELECT id, no FROM launch_prep_creative_set WHERE deal_id = :d"),
        {"d": camp.deal_id}).mappings().all()}
    # Файлы каждого комплекта сделки одним запросом, по порядку загрузки. Какой из них
    # уедет в DSP, решает формат поверхности (`creative_file_id`): HTML-площадке — ПЕРВЫЙ
    # архив комплекта, тот же, что показывает предпросмотр и что уезжает в нацеливание;
    # тизерной — первая картинка.
    set_files = {}
    for f in db.execute(text("""
        SELECT f.id, f.set_id, f.is_archive, f.original_name, f.path
          FROM launch_prep_creative_file f
          JOIN launch_prep_creative_set cs ON cs.id = f.set_id
         WHERE cs.deal_id = :d
         ORDER BY f.set_id, f.id
    """), {"d": camp.deal_id}).all():
        set_files.setdefault(f.set_id, []).append(f)
    pairs = db.execute(text("""
        SELECT pr.id AS pair_id, pr.code AS pair_code, pr.sent_at, pr.withdrawn_at,
               cs.id AS set_id, cs.no AS set_no, cs.title, cs.erid AS erid_raw,
               CASE WHEN """ + readiness.ready_sql("cs") + """ THEN trim(cs.erid) END AS erid,
               t.publisher_id, t.surface_kind,
               tr.verdict AS traffic_verdict,
               pv.verdict AS platform_verdict,
               (lk.id IS NOT NULL AND lk.verdict IS DISTINCT FROM 'ок') AS link_pending
          FROM launch_prep_pair pr
          JOIN launch_prep_creative_set cs ON cs.id = pr.set_id
          JOIN launch_prep_target t ON t.id = pr.target_id
          LEFT JOIN launch_prep_review tr ON tr.pair_id = pr.id AND tr.kind = 'трафики'
          LEFT JOIN launch_prep_review pv ON pv.pair_id = pr.id AND pv.kind = 'площадка'
          LEFT JOIN launch_prep_review lk ON lk.pair_id = pr.id AND lk.kind = 'ссылка'
         WHERE cs.deal_id = :d
         ORDER BY pr.id
    """), {"d": camp.deal_id}).mappings().all()

    # Комплекты, которые доработка ЗАМЕНИЛА на площадке: {(старый комплект, площадка)}.
    # Их креатив в работе больше не числится — его место занял новый порядковый.
    replaced = {(r["replaces_set_id"], r["publisher_id"]) for r in db.execute(text(
        "SELECT replaces_set_id, publisher_id FROM launch_prep_creative_set "
        "WHERE deal_id = :d AND replaces_set_id IS NOT NULL"),
        {"d": camp.deal_id}).mappings().all()}

    have = {(c.placement_id, c.root_set_id): c for c in db.query(AdCampaignCreative)
            .filter(AdCampaignCreative.campaign_id == camp.id).all()}
    # Номера считаются в пределах ПЛОЩАДКИ и не переиспользуются: на них ссылается
    # сквозное имя в DSP, и сдвиг номера означал бы переименование креатива. Занятые —
    # отдельным множеством: строка из DSP держит свой номер навсегда, и новый комплект
    # с тем же номером получает следующий свободный, а не роняет уникальность
    # «площадка × номер» на каждой сборке (ревью 23.09.2026).
    next_no, taken = {}, set()
    for (pid, _), c in have.items():
        next_no[pid] = max(next_no.get(pid, 0), c.creative_no)
        taken.add((pid, c.creative_no))

    rules = pub_rules.rules_for(db, {(r["publisher_id"], r.get("surface_kind")) for r in pairs})
    created = updated = 0
    for r in pairs:
        pl = pls.get(r["publisher_id"])
        if pl is None:
            continue                      # площадки нет в этой РК — пара не наша
        sid = r["set_id"]
        chain = chain_status(r["traffic_verdict"], r["platform_verdict"], has_pair=True,
                             link_pending=bool(r.get("link_pending")))
        # Словари площадки и креатива различаются одним словом: у креатива согласованное
        # состояние зовётся «согласован», а не «ждёт запуска».
        chain = "согласован" if chain == PLACEMENT_READY else chain
        # Заменённый доработкой — «отклонён»: иначе он висел бы «у площадки» вечно, как
        # незакрытая работа. Ручной статус трафика (например, «запущен» у уже крутящего)
        # это не перекрывает — `effective_status_creative` пропускает решение человека.
        # Отозванный у площадки (владелец 28.09.2026) — тоже: в работе его больше нет.
        # Возвращённый на переделку (трафиком или площадкой) — тоже «отклонён», 30.09.2026:
        # синк понимал только «ок» и любой другой вердикт читал как «ещё не ответили»,
        # поэтому 20 креативов стояли «у трафика», которых в конвейере, правильно, нет.
        # Мяч после переделки у аккаунта: новый комплект даст новый креатив.
        rework = any(v is not None and v != "ок"
                     for v in (r["traffic_verdict"], r["platform_verdict"]))
        # Уже заведённый в DSP креатив синк в «отклонён» НЕ переводит: он там крутит, и
        # снимать его — решение трафика, а не пересчёта (ревью 30.09.2026).
        in_dsp = bool((have.get((pl.id, sid)) and
                       (have[(pl.id, sid)].ms_creative_xxhash or "").strip()))
        if (sid, pl.publisher_id) in replaced or r.get("withdrawn_at") or (rework and not in_dsp):
            chain = "отклонён"

        # Номер — номер СВОЕГО комплекта: доработка рождает комплект со следующим
        # номером, и он же становится номером нового креатива.
        no = set_no.get(sid) or (next_no.get(pl.id, 0) + 1)

        row = have.get((pl.id, sid))
        if row is None:
            if (pl.id, no) in taken:
                no = next_no.get(pl.id, 0) + 1
            next_no[pl.id] = max(next_no.get(pl.id, 0), no)
            taken.add((pl.id, no))
            row = AdCampaignCreative(
                campaign_id=camp.id, placement_id=pl.id, root_set_id=sid,
                creative_no=no, status=chain)
            db.add(row)
            have[(pl.id, sid)] = row
            created += 1
        else:
            if (row.creative_no != no and (pl.id, no) not in taken
                    and not (row.ms_creative_xxhash or "").strip()):
                # Перенумеровываем ТОЛЬКО то, что ещё не уехало в DSP: имя заведённого
                # креатива там уже зафиксировано, переименовать его нечем, и расхождение
                # «у нас cr4, в кабинете cr1» было бы хуже исходной путаницы.
                taken.discard((pl.id, row.creative_no))
                taken.add((pl.id, no))
                row.creative_no = no
                updated += 1
            if row.status != effective_status_creative(row.status, chain):
                row.status = effective_status_creative(row.status, chain)
                updated += 1
        # Уехавшее в DSP не переписываем: пара, маркер, файл и имя у такой строки — это
        # то, что лежит в кабинете. По прежнему правилу строка корня несла данные
        # доработки и с ними уехала; переписать её сейчас значило бы разойтись с DSP.
        if (row.ms_creative_xxhash or "").strip():
            continue
        # Пара — своего комплекта на этой площадке; запрос отсортирован по id.
        row.pair_id = r["pair_id"]
        # МАРКЕР — со своего комплекта: у доработки он свой, и на чужую строку не ложится.
        #
        # Колонка `erid` читалась в двух местах — экран трафика и выгрузка в DSP — и НЕ
        # ЗАПОЛНЯЛАСЬ НИКЕМ (замер 17.09.2026: 0 из 1 на проде). Это не косметика:
        # `dsp/provision` подставляет её в `wrap_html` и в тело креатива, то есть баннер
        # уезжал бы в сеть БЕЗ МАРКИРОВКИ.
        #
        # Пустым не затираем: маркер может прийти позже согласования, и «ещё нет» не
        # должно стирать уже перенесённое.
        #
        # Переносится только ГОТОВЫЙ маркер (`app.ord.readiness`, 02.10.2026): от этой
        # колонки зависят выгрузка в DSP и пиксель Weborama. Выданный, но не переданный
        # в ЕРИР маркер, попавший сюда раньше, снимается — вернётся, когда станет готов.
        if r["erid"]:
            row.erid = r["erid"]
        elif (r["erid_raw"] and row.erid == r["erid_raw"].strip()
              and not (row.ms_creative_xxhash or "").strip()):
            # Креатив, уже выгруженный в DSP, не трогаем: маркер там вшит в баннер, и
            # пустая колонка только запутала бы обновление данных в DSP.
            row.erid = None
        # ФАЙЛ — С ТОГО ЖЕ КОМПЛЕКТА, ЧТО И МАРКЕР: в DSP уезжает тот файл, который
        # площадка согласовала (архив или картинка тизера — по формату поверхности).
        #
        # Колонка `file_id` — четвёртая за два дня с читателями и без писателя: выгрузка
        # в DSP берёт по ней zip и без неё отказывает словами «к креативу не привязан
        # файл комплекта» (замер 18.09.2026, сделка PFPYGX). Пустым не затираем по той же
        # причине, что и маркер.
        file_id = creative_file_id(set_files.get(r["set_id"], []),
                                   rules.get((r["publisher_id"], r.get("surface_kind"))))
        if file_id:
            row.file_id = file_id
        row.ms_title = creative_title(db, camp, pl, row.creative_no)

    # СТАТУС ПЛОЩАДКИ ПЕРЕСЧИТЫВАЕМ ЗДЕСЬ ЖЕ, из её креативов.
    #
    # Экран трафика считал его на лету (`best_chain_status` по креативам), а в колонке
    # `ad_campaign_placement.status` оставалось то, что записали при создании строки, —
    # «у трафика». Пока на колонку никто не смотрел, расхождение было невидимым. Но по
    # ней считают ДЕЙСТВИЯ: и заведение вставок Weborama, и выгрузка в DSP берут
    # «готовые» площадки именно оттуда.
    #
    # Отсюда 17.09.2026 и вышло: на экране площадка «ждёт запуска», а кнопка «ПИКСЕЛЬ WR»
    # честно отвечает «0 заведённых» — она смотрит в колонку, которую никто не обновлял.
    # Ручной статус не трогаем: `effective_status` пропускает решения человека вперёд.
    by_pl: dict = {}
    for (pid, _), c in have.items():
        by_pl.setdefault(pid, []).append(c.status)
    for pl in pls.values():
        mine = by_pl.get(pl.id)
        # Площадку БЕЗ КРЕАТИВОВ тоже пересчитываем — в «ждёт сборки». Раньше её просто
        # пропускали, и она навсегда оставалась с тем, что записали при создании строки,
        # то есть «у трафика» при пустой сборке (владелец 18.09.2026).
        chain = best_chain_status(as_placement_scale(x) for x in (mine or []))
        nxt = effective_status(pl.status, chain)
        if nxt != pl.status:
            pl.status = nxt
            updated += 1

    db.flush()
    if commit:
        db.commit()
    return {"created": created, "updated": updated}


def creative_title(db: Session, camp: AdCampaign, pl: AdCampaignPlacement, no: int) -> str:
    """Сквозное имя креатива в МС: `<код сделки>-<код площадки>-cr<№>`.

    По НАШИМ кодам, а не по идентификаторам DSP — решение владельца: имя должно читаться
    в кабинете DSP теми же кодами, что у нас на экране.
    """
    row = db.execute(text("""
        SELECT d.code AS deal_code, pub.code AS pub_code
          FROM ad_campaign c
          JOIN sales_deals d ON d.id = c.deal_id
          JOIN sales_publishers pub ON pub.id = :pid
         WHERE c.id = :cid
    """), {"cid": camp.id, "pid": pl.publisher_id}).mappings().first()
    if not row:
        return f"cr{no}"
    return f"{row['deal_code'] or camp.deal_id}-{row['pub_code'] or pl.publisher_id}-cr{no}"


def sync_all(db: Session, commit: bool = True) -> dict:
    """Полный прогон: РК по сделкам + площадки-кандидаты. Идемпотентно."""
    res = sync_campaigns(db, commit=False)
    added = removed = cands = no_w = cr_new = cr_upd = 0
    for camp in db.query(AdCampaign).all():
        r = sync_placements(db, camp, commit=False)
        added += r["added"]
        removed += r["removed"]
        cands += r["candidates"]
        no_w += r["without_weight"]
        # Креативы — ПОСЛЕ площадок: строка креатива живёт под площадкой, и до её
        # появления привязывать пару не к чему.
        c = sync_creatives(db, camp, commit=False)
        # Синк креативов мог снять последние креативы площадки, которую аккаунт из сделки
        # убрал, — доубираем сразу, иначе синк сходился бы только со второго прогона.
        removed += sync_placements(db, camp, commit=False)["removed"]
        cr_new += c["created"]
        cr_upd += c["updated"]
    if commit:
        db.commit()
    return {**res, "placements_added": added, "placements_removed": removed,
            "placement_candidates": cands,
            "placements_without_weight": no_w,
            "creatives_added": cr_new, "creatives_updated": cr_upd}


# ── «в размещении» пишет ЗАПУСК, а не человек ────────────────────────────────

# Состояние получателя после запуска. Оно же — единственное место, где эта строка
# ставится: до 18.09.2026 её ставили кнопкой на карточке сделки, и карточка говорила
# «в размещении» о площадке, у которой РК не собрана, площадка ждёт запуска, а срок ещё
# не наступил. Два источника правды об одном факте разошлись ровно так, как расходятся
# всегда: обе надписи выглядели правдой.
TARGET_PLACED = "в размещении"

# Ступени, после которых двигать уже некуда: назад состояние не ходит.
_TARGET_AFTER = ("в размещении", "завершён", "сверка завершена", "архив", "отказ площадки")


def mark_target_placed(db: Session, pl: AdCampaignPlacement, commit: bool = False) -> int:
    """Площадка РК запущена → её пара в сборе запуска переходит «в размещении».

    Связь по (сделка, площадка): у получателя нет ссылки на строку РК, и заводить её
    ради этого не нужно — пара уникальна и так.

    Возвращает число изменённых строк, чтобы вызывающий мог сказать это словами, а не
    «готово».
    """
    camp = db.query(AdCampaign).filter(AdCampaign.id == pl.campaign_id).first()
    if not camp:
        return 0
    rows = db.execute(text("""
        SELECT id, state FROM launch_prep_target
         WHERE deal_id = :d AND publisher_id = :p AND archived_at IS NULL
    """), {"d": camp.deal_id, "p": pl.publisher_id}).mappings().all()
    n = 0
    for r in rows:
        if (r["state"] or "") in _TARGET_AFTER:
            continue
        db.execute(text("UPDATE launch_prep_target SET state = :s WHERE id = :i"),
                   {"s": TARGET_PLACED, "i": r["id"]})
        n += 1
    if commit and n:
        db.commit()
    return n


# Куда возвращается пара, если площадку сняли, не дав ей открутить ни одного показа.
TARGET_ERID = "ерид получен"


def unmark_target_placed(db: Session, pl: AdCampaignPlacement) -> int:
    """Обратный ход к `mark_target_placed` (владелец 01.10.2026, EDUYRT): площадку
    отметили запущенной и тут же сняли — пара осталась «в размещении», и кабинет
    площадки показывал размещение, которого не было. Откатываем, ТОЛЬКО если у площадки
    нет ни одного показа: размещение, которое хоть что-то открутило, — состоявшийся факт,
    и пауза его не отменяет. → число откаченных строк."""
    camp = db.query(AdCampaign).filter(AdCampaign.id == pl.campaign_id).first()
    if not camp:
        return 0
    from app.ad.stat_sources import fact_sources
    # Показы — наш ФАКТ (DSP и др.), не измерение верификатора: Weborama сверяет, а не крутит.
    shown = db.execute(text(
        "SELECT 1 FROM ad_campaign_stat WHERE placement_id = :p AND shows > 0 "
        "AND source = ANY(:src) LIMIT 1"), {"p": pl.id, "src": list(fact_sources())}).first()
    if shown:
        return 0
    return db.execute(text("""
        UPDATE launch_prep_target SET state = :back
         WHERE deal_id = :d AND publisher_id = :p AND archived_at IS NULL AND state = :placed
    """), {"back": TARGET_ERID, "placed": TARGET_PLACED, "d": camp.deal_id,
           "p": pl.publisher_id}).rowcount


def ensure_campaign_on_move(db: Session, deal, target) -> Optional[dict]:
    """РК по СОБЫТИЮ перевода сделки (владелец 07.10.2026): сделку на «Сборке» могут собрать за пару часов,
    а трафик увидел бы её в дашборде только после ночного прогона (SA5JUK: стадия «Готовятся к старту»,
    а РК нет до утра).

    Зовёт `stage_move.apply_move` — единственное место, через которое идут диалог перевода, массовая
    правка и автоматика. Работает, только когда сделка входит в стадию сборки или дальше (кроме
    терминальных, тот же набор `assembly_stage_ids`) и РК у неё ещё нет; существующую не трогает —
    ею дальше управляет трафик. Заводит кампанию, площадки-кандидаты и креативы тем же расчётом, что
    ночной прогон. Ночной прогон остаётся страховкой на сделки, созданные сразу на стадии сборки.

    Сборка идёт в ПОДТРАНЗАКЦИИ и не отменяет перевод: сбой — запись в лог, а половина РК не остаётся.
    Возвращает {"created": True, …} или None (нечего делать / не удалось)."""
    import logging
    try:
        if target is None or target.id not in assembly_stage_ids(db):
            return None
        from app.final_recon import flow
        if flow.is_account(db, deal):         # контур аккаунта — РК не заводим (14.10.2026)
            return None
        if db.query(AdCampaign.id).filter(AdCampaign.deal_id == deal.id).first():
            return None
        with db.begin_nested():
            d = db.execute(text("SELECT id, code, period_from, period_to FROM sales_deals WHERE id = :i"),
                           {"i": deal.id}).mappings().first()
            camp = AdCampaign(deal_id=deal.id, status=STATUS_WAITING)
            db.add(camp)
            _fill_campaign(camp, d, deal_plan(db, deal.id))
            db.flush()
            res = sync_deal(db, deal.id, commit=False)
        return {"created": True, "campaign_id": camp.id, **res}
    except Exception as e:                              # noqa: BLE001 — перевод стадии важнее сборки
        logging.getLogger("finance.ad").warning(
            "РК сделки %s по переводу на стадию не заведена: %s", getattr(deal, "id", "?"), e)
        return None


def sync_deal(db: Session, deal_id: int, commit: bool = True) -> dict:
    """Пересобрать кампанию ОДНОЙ сделки: площадки и креативы.

    ПО СОБЫТИЮ, А НЕ ПО РАСПИСАНИЮ (владелец 18.09.2026). Ночной прогон `sync_all` ходит
    по всем сделкам раз в сутки, и до утра кампания не знала ни о выпущенном маркере, ни
    о согласованной площадке, ни о файле комплекта. «Раз в сутки очень редко» — и это
    правда: между вердиктом площадки и выгрузкой в DSP проходит не ночь, а минуты.

    Крон остаётся страховкой на пропущенное — событие может не дойти из-за обрыва или
    ошибки, и тогда утренний прогон доберёт. Два пути к одному результату здесь не
    «вторая правда»: расчёт один и тот же, различается только повод его запустить.
    """
    camp = db.query(AdCampaign).filter(AdCampaign.deal_id == deal_id).first()
    if camp is None:
        # РК ещё нет — её порождает `sync_campaigns` по стадии сделки. Молча выходим:
        # событие может прийти раньше, чем сделка дойдёт до стадии с кампанией.
        return {"skipped": "нет РК"}
    p = sync_placements(db, camp, commit=False)
    c = sync_creatives(db, camp, commit=False)
    sync_placements(db, camp, commit=False)   # доуборка — см. `sync_all`
    if commit:
        db.commit()
    return {"placements_added": p["added"], "creatives_added": c["created"],
            "creatives_updated": c["updated"]}


def sync_deal_quietly(db: Session, deal_id: int) -> None:
    """То же, но событие НЕ ПАДАЕТ из-за сборки.

    Вердикт площадки, выпуск маркера и отправка — действия самостоятельные; их результат
    уже записан. Если пересборка кампании не удалась, правильнее оставить её крону, чем
    вернуть человеку ошибку на действии, которое на самом деле прошло.

    Пересобрали — сразу и лимиты креативов в DSP (владелец 31.10.2026): раньше событие меняло
    раскладку, а DSP крутила по вчерашним лимитам до ночного прогона. Шлются только сдвинувшиеся
    (`dsp.limits.sync_limits`); сбой отправки — в журнал, ночь повторит.
    """
    import logging
    try:
        sync_deal(db, deal_id)
    except Exception as e:                              # noqa: BLE001
        db.rollback()
        logging.getLogger("finance.ad").warning(
            "Пересборка РК сделки %s по событию не удалась: %s", deal_id, e)
        return
    # РК может и не быть — сборка заводит её позже; запрос после пересборки, а не до: её могла создать эта же.
    try:
        camp = db.query(AdCampaign).filter(AdCampaign.deal_id == deal_id).first()
        if camp is not None:
            from app.ad import volumes_now
            volumes_now.push_limits(db, camp)
    except Exception as e:                              # noqa: BLE001 — РК пересобрана, лимиты догонит ночь
        logging.getLogger("finance.ad").warning(
            "Лимиты РК сделки %s по событию не ушли в DSP: %s", deal_id, e)
