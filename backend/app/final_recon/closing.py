# -*- coding: utf-8 -*-
"""Итоговая сверка сделки (владелец 15.10.2026, схема docs/СХЕМА_контур_закрытия_еФарм.md, макет docs/Макет_закрытие_по_услугам.html).

ОДИН расчёт для блока в карточке, конструктора закрытия и ДС пакета:
- строки — из той же функции, что собирает таблицу ДС (`annex.plan_rows`): базовая услуга и допы (платные / бонусом);
- план и факт показов — из РК (`ad_campaign_stat`, свои источники), план — объём РК, без РК — объём CPM-строк МП;
- бонусный трафик — особенность РК (`bonus_traffic_mode/value`), в показы пересчитывается здесь;
- сумма базовой услуги — пином: fact (факт, не больше МП) · plan (сумма МП) · manual (руками, ≤ МП, только мастер/админ).

До «Отправить в ДО» всё считается на лету; нажатие замораживает показы и итог (`final_recon_deals`)."""
from contextlib import contextmanager
from datetime import datetime
from typing import Optional

from sqlalchemy import text

from app.final_recon import money as M
from sqlalchemy.orm import Session

from app.final_recon.models import FinalReconDeal

MODES = ("fact", "plan", "manual")


class ClosingError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


_r2 = M.r2      # одно округление на сверку, раскладку и ДС (аудит 2.7.0, п. 2.5)


def bonus_shows(mode: Optional[str], value, plan_shows: float, base_net: float) -> float:
    """Бонус в единицах плана: % от плана, количество как есть, сумма — по цене единицы плана. Не заказан — 0.

    Цена единицы = сумма МП / план, поэтому одна формула годится и для показов (там это CPM / 1000), и для кликов
    CPC, и для пакетов фикса: «сумма» всегда переводится в те единицы, в которых задан план."""
    v = float(value or 0)
    if not mode or v <= 0:
        return 0.0
    if mode == "pct":
        return plan_shows * v / 100.0
    if mode == "qty":
        return v
    if mode == "rub":
        per = (base_net / plan_shows) if plan_shows else 0.0
        return v / per if per else 0.0
    return 0.0


def default_mode(plan_shows: float, fact_shows: Optional[float]) -> str:
    """План выполнен — по умолчанию «Под МП», иначе «По факту» (владелец 14.10)."""
    return "plan" if fact_shows is not None and plan_shows and fact_shows >= plan_shows else "fact"


UNDER_PCT, OVER_PCT = 97.0, 103.0       # пороги вывода и цвета факта — одни (дизайн 15.10.2026, docs/IS.zip)


def _sp(n) -> str:
    return f"{round(n):,}".replace(",", " ")


def verdict(plan: float, fact: Optional[float], bonus: float) -> dict:
    """Вывод по выполнению плана показов: < 97 % — недокрут; 97–103 % — в плане; выше — перекрут, но в пределах заказанного
    бонуса перекрутом не считается (бонус меняет только подпись, не сумму)."""
    if fact is None:
        return {"code": "no_fact", "tone": "off", "text": "Факта ещё нет"}
    if not plan:
        return {"code": "no_plan", "tone": "off", "text": "Плана нет"}
    pct = fact / plan * 100
    if pct < UNDER_PCT:
        return {"code": "under", "tone": "bad",
                "text": f"Недокрут {_sp(plan - fact)} · {f'{100 - pct:.1f}'.replace('.', ',')} %"}
    if pct <= OVER_PCT or (bonus and fact <= plan + bonus):
        return {"code": "in_plan", "tone": "ok", "text": "В плане"}
    over = fact - plan - (bonus or 0)
    return {"code": "over", "tone": "warn", "text": f"Перекрут {_sp(over)}"}


def period_of_deal(deal) -> Optional[str]:
    return deal.period_from.strftime("%Y-%m") if deal.period_from else None


def adfox_freshness(last_by_source: dict, date_end, yesterday) -> Optional[dict]:
    """Плашка «данные Adfox на <дату> — уточни у трафика» (долг 14.10).

    Adfox грузится руками и отстаёт от ночного съёма DSP. Опора — последний день DSP,
    а без него — конец РК (не позже вчера). None — Adfox у РК нет или он не отстаёт."""
    ad = last_by_source.get("adfox")
    if not ad:
        return None
    ref = last_by_source.get("dsp") or last_by_source.get("ms")
    if ref is None and date_end is not None:
        ref = min(date_end, yesterday)
    if ref is None or ad >= ref:
        return None
    return {"adfox_as_of": ad.isoformat(), "reference": ref.isoformat()}


def _last_days(db: Session, campaign_id: int) -> dict:
    from sqlalchemy import text
    rows = db.execute(text("SELECT source, max(date) FROM ad_campaign_stat WHERE campaign_id = :c "
                           "GROUP BY source"), {"c": campaign_id}).all()
    return {r[0]: r[1] for r in rows}


def _bulk(db: Session):
    """Предзагрузка реестра (см. `bulk`); вне её — None, helpers считают как раньше."""
    info = getattr(db, "info", None)
    return info.get("closing_bulk") if info is not None else None


@contextmanager
def bulk(db: Session, deal_ids):
    """Массовая предзагрузка на время одного чтения: план, факт, РК, входы факта, отчёты и записи
    сверки берутся общими запросами на все сделки, а не по запросу на каждую (15.12.2026).
    Вне `bulk` helpers считают по одной сделке — пишущие пути и карточка работают как раньше."""
    from app.final_recon.models import FinalReconFactEntry
    from app.sales import annex as annex_mod
    from app.sales.deal_delivery import campaigns_by_deal
    from app.sales.models import SalesDealFile
    from app.sales.mp_amounts import mp_amounts_by_deal
    from app.traffic import delivery_facts as td
    ids = sorted({int(i) for i in (deal_ids or []) if i})
    data = {"plan_rows": {}, "mp": {}, "camps": {}, "delivery": {}, "last_days": {},
            "entries": {}, "reports": {}, "recs": {}}
    if ids:
        for r in annex_mod.plan_rows(db, ids):
            data["plan_rows"].setdefault(r.get("deal_id"), []).append(r)
        data["mp"] = mp_amounts_by_deal(db, ids)
        data["camps"] = campaigns_by_deal(db, ids)
        cids = sorted({c.id for c in data["camps"].values()})
        data["delivery"] = td._facts(db, cids)
        if cids:
            for cid, source, day in db.execute(text(
                    "SELECT campaign_id, source, max(date) FROM ad_campaign_stat "
                    "WHERE campaign_id = ANY(:c) GROUP BY campaign_id, source"), {"c": cids}).all():
                data["last_days"].setdefault(cid, {})[source] = day
        for e in (db.query(FinalReconFactEntry).filter(FinalReconFactEntry.deal_id.in_(ids))
                  .order_by(FinalReconFactEntry.id).all()):
            data["entries"].setdefault(e.deal_id, {})[e.mp_row_id] = e
        for f in (db.query(SalesDealFile).filter(SalesDealFile.deal_id.in_(ids), SalesDealFile.kind == "report")
                  .order_by(SalesDealFile.id).all()):
            data["reports"].setdefault(f.deal_id, f)
        for rec in db.query(FinalReconDeal).filter(FinalReconDeal.deal_id.in_(ids)).all():
            data["recs"][rec.deal_id] = rec
    info = getattr(db, "info", None)
    had = info is not None and "closing_bulk" in info
    prev = info.get("closing_bulk") if info is not None else None
    if info is not None:
        info["closing_bulk"] = data
    try:
        yield data
    finally:
        if info is not None:
            if had:
                info["closing_bulk"] = prev
            else:
                info.pop("closing_bulk", None)


def _rec_of(db: Session, deal):
    b = _bulk(db)
    if b is not None:
        return b["recs"].get(deal.id)
    return db.get(FinalReconDeal, deal.id)


def _plan_rows_of(db: Session, deal_id: int) -> list:
    b = _bulk(db)
    if b is not None:
        return b["plan_rows"].get(deal_id, [])
    from app.sales import annex as annex_mod
    return annex_mod.plan_rows(db, [deal_id])


def _mp_of(db: Session, deal) -> dict:
    b = _bulk(db)
    if b is not None:
        tup = b["mp"].get(deal.id)
        return {deal.id: tup} if tup is not None else {}
    from app.sales.mp_amounts import mp_amounts_by_deal
    return mp_amounts_by_deal(db, [deal.id])


def _campaign_of(db: Session, deal_id: int):
    b = _bulk(db)
    if b is not None:
        return b["camps"].get(deal_id)
    from app.sales.deal_delivery import campaigns_by_deal
    return campaigns_by_deal(db, [deal_id]).get(deal_id)


def _last_days_of(db: Session, campaign_id: int) -> dict:
    b = _bulk(db)
    if b is not None:
        return b["last_days"].get(campaign_id, {})
    return _last_days(db, campaign_id)


def _delivery_facts_of(db: Session, campaign_id: int) -> dict:
    b = _bulk(db)
    if b is not None:
        return b["delivery"].get(campaign_id) or {}
    from app.traffic import delivery_facts as td
    return td._facts(db, [campaign_id]).get(campaign_id) or {}


def _entries_of(db: Session, deal_id: int) -> dict:
    b = _bulk(db)
    if b is not None:
        return b["entries"].get(deal_id, {})
    return _entries(db, deal_id)


def _report_of(db: Session, deal):
    b = _bulk(db)
    if b is not None:
        return b["reports"].get(deal.id)
    from app.sales.models import SalesDealFile
    return db.query(SalesDealFile).filter(SalesDealFile.deal_id == deal.id, SalesDealFile.kind == "report").first()


def _freshness(db: Session, deal) -> Optional[dict]:
    from datetime import timedelta

    from app.dsp.stat_daily import today_msk
    camp = _campaign_of(db, deal.id)
    if not camp:
        return None
    return adfox_freshness(_last_days_of(db, camp.id), getattr(camp, "date_end", None),
                           today_msk() - timedelta(days=1))


def _facts(db: Session, deal) -> tuple:
    """(план показов, факт показов | None, факт кликов | None) по РК сделки; без РК — план из CPM-строк МП, факта нет.

    Показы нужны CPM и видео, клики — строке CPC: у неё план и факт живут в кликах (макет «Закрытие по услугам»,
    14.10.2026: «CPC — клики, на сумму влияют клики»). До 03.12.2026 блок брал показы для ВСЕХ моделей и подписывал
    их «клики»: у U5VYYQ (CPC, план 8 412 клика) сверка показывала «план 1 051 500 кликов» и считала сумму по доле
    показов вместо кликов."""
    camp = _campaign_of(db, deal.id)
    if not camp:
        return None, None, None
    f = _delivery_facts_of(db, camp.id)
    shows = f.get("shows")
    clicks = f.get("clicks")
    plan_show = float(camp.plan_show or 0)
    # В плане РК бонус уже сложен с базой (нужен трафику). Итоговая сверка
    # по-прежнему показывает план МП и бонус отдельной строкой — иначе бонус
    # посчитался бы дважды.
    if getattr(deal, "bonus_traffic_mode", None):
        from app.ad.build import deal_plan
        base = deal_plan(db, deal.id).get("plan_show_base")
        if base is not None:
            plan_show = float(base)
    return plan_show, (float(shows) if shows is not None else None), (float(clicks) if clicks is not None else None)


# Что вводит аккаунт — по МОДЕЛИ строки МП, не по названию услуги (макет «Закрытие по услугам» 14.10, владелец 19.10.2026):
#   cpm   — показы + клики;  video — показы + досмотры 100 % + клики, VTR считается;
#   cpc   — клики (объём строки в кликах);  fix — объём пакетами + показы справочно (на сумму не влияют).
FIX_MODELS = {"FIX", "ФИКС", "ПАКЕТ"}
_VIDEO = ("видео", "video", "in-stream", "instream", "olv")


def row_kind(r: dict) -> str:
    from app.sales import mp_row
    m = (r.get("model") or "").strip().upper()
    if m in FIX_MODELS:
        return "fix"
    if mp_row.is_cpc(m):
        return "cpc"
    text_ = " ".join(str(r.get(k) or "") for k in ("format", "position")).lower()
    return "video" if any(w in text_ for w in _VIDEO) else "cpm"


def _num_or_none(v):
    if v is None or v == "":
        return None
    v = float(v)
    if v < 0:
        raise ClosingError(400, "Факт — число не меньше нуля")
    return v


def _entries(db: Session, deal_id: int) -> dict:
    """Факт, введённый аккаунтом: {строка МП: запись}."""
    from app.final_recon.models import FinalReconFactEntry
    return {e.mp_row_id: e for e in db.query(FinalReconFactEntry).filter(FinalReconFactEntry.deal_id == deal_id).all()}


def _entry_rows(base: list) -> list:
    """Строки МП, по которым вводится факт: базовые, с объёмом и id."""
    return [r for r in base if r.get("row_id") and (r.get("volume") or 0) > 0]


def _fact_entry(db: Session, deal, base: list, has_rk: bool, frozen: bool) -> dict:
    """Ввод факта аккаунтом (владелец 19.10.2026): только в контуре аккаунта. Факт сделки — когда введены ВСЕ строки."""
    from app.models import User
    ent = _entries_of(db, deal.id)
    rows = _entry_rows(base)
    last = max(ent.values(), key=lambda e: e.entered_at, default=None)
    by = db.get(User, last.entered_by) if last and last.entered_by else None
    complete = bool(rows) and all(r["row_id"] in ent for r in rows)
    rep = _report_of(db, deal)

    def _row(r):
        e = ent.get(r["row_id"])
        shows = float(e.fact_volume) if e else None
        done = int(e.fact_views_completed) if e and e.fact_views_completed is not None else None
        return {"row_id": r["row_id"], "kind": row_kind(r),
                "name": " · ".join(x for x in (r.get("position"), r.get("device")) if x),
                "model": r.get("model"), "volume": float(r.get("volume") or 0),
                "fact": shows,
                "clicks": int(e.fact_clicks) if e and e.fact_clicks is not None else None,
                "completed": done,
                "vtr": round(done / shows * 100, 1) if (done is not None and shows) else None,
                "reference_shows": int(e.fact_reference_shows) if e and e.fact_reference_shows is not None else None}
    return {"can_enter": (not has_rk) and (not frozen) and bool(rows),
            # Отчёт платформы и себестоимость от строк МП не зависят: вносятся и без них (14.11.2026); без строк закрыт только факт.
            "open": (not has_rk) and (not frozen),
            "report": {"filename": rep.filename} if rep else None,
            "complete": complete,
            "rows": [_row(r) for r in rows],
            # float на каждой строке: из базы Numeric приходит Decimal, только что введённое — float (15.11.2026, был 500)
            "total": sum(float(ent[r["row_id"]].fact_volume) for r in rows) if complete else None,
            "plan": float(sum(r.get("volume") or 0 for r in rows)),
            "note": last.source_note if last else None,
            "by": (by.name or by.email) if by else None,
            "at": last.entered_at.isoformat(timespec="seconds") if last else None}


def save_fact(db: Session, deal, values: dict, note: Optional[str], user) -> dict:
    """Сохранить факт по строкам МП. Только контур аккаунта (полный цикл — факт из статистики) и до «Отправить в ДО»."""
    from app.final_recon.models import FinalReconFactEntry
    from app.sales import annex as annex_mod
    from app.final_recon import flow as FLOW
    if not FLOW.is_account(db, deal):
        raise ClosingError(409, "Услуга полного цикла — факт приходит из статистики DSP / Adfox, вручную не вводится")
    rec = db.get(FinalReconDeal, deal.id)
    if rec and rec.sent_at:
        raise ClosingError(409, "Сделка уже отправлена в ДО — факт не меняется")
    allowed = {r["row_id"] for r in _entry_rows([r for r in annex_mod.plan_rows(db, [deal.id]) if r.get("kind") != "extra"])}
    if not values:
        raise ClosingError(400, "Введите факт хотя бы по одной строке")
    norm = {}
    for rid, v in values.items():
        if rid not in allowed:
            raise ClosingError(400, "Строки нет в медиаплане сделки — обновите страницу")
        v = v if isinstance(v, dict) else {"fact": v}     # старый вызов — одно число на строку
        fact = _num_or_none(v.get("fact"))
        if fact is None:
            raise ClosingError(400, "Основной факт строки (показы / пакеты / клики) — обязателен")
        norm[rid] = (fact, _num_or_none(v.get("clicks")), _num_or_none(v.get("completed")), _num_or_none(v.get("reference_shows")))
    ent = _entries(db, deal.id)
    now = datetime.utcnow()
    for rid, (fact, clicks, done, ref) in norm.items():
        e = ent.get(rid) or FinalReconFactEntry(deal_id=deal.id, mp_row_id=rid)
        e.fact_volume = round(fact, 2)
        e.fact_clicks = int(clicks) if clicks is not None else None
        e.fact_views_completed = int(done) if done is not None else None
        e.fact_reference_shows = int(ref) if ref is not None else None
        e.source_note = (note or "").strip()[:300] or None
        e.entered_by, e.entered_at = getattr(user, "id", None), now
        db.add(e)
    if rec:
        rec.confirmed_at = rec.confirmed_by = None      # факт изменился — подтверждение сверки снимается
    db.flush()
    return compute(db, deal, rec=rec)


def _user_name(db: Session, uid: Optional[int]) -> Optional[str]:
    from app.models import User
    u = db.get(User, uid) if uid else None
    return (u.name or u.email) if u else None


def _final_contract(db: Session, deal):
    """Доходный договор сделки: выбранный вручную, иначе найденный сам — единственный договор плательщика с отметкой ОРД
    (`resolve_final`, то же, что у требования стадии и блока ОРД)."""
    from app.models import Contract
    if deal.ord_final_contract_id:
        return db.get(Contract, deal.ord_final_contract_id)
    from app.ord import matching as M
    return M.resolve_final(db, deal).contract


def _closing_to(db: Session, deal) -> Optional[dict]:
    """На кого закрываем: контрагент доходного договора сделки (у контура аккаунта — посредник; владелец 19.10.2026:
    посредника присоединяем к агентству как контрагента, своей схемы «первичного заказчика» нет)."""
    from app.models import Counterparty
    c = _final_contract(db, deal)
    if c is None:
        return None
    cp = db.get(Counterparty, c.counterparty_id) if c and c.counterparty_id else None
    name = (cp.name if cp else None) or (c.counterparty_name if c else None)
    return {"name": name, "inn": (cp.inn if cp else None) or (c.inn if c else None),
            "contract": c.contract_number if c else None} if (c and name) else None


def save_cost(db: Session, deal, cost: Optional[float], user) -> dict:
    """Себестоимость сделки без НДС — вносит аккаунт на закрытии (макет 14.10). Пусто — снять. После «Отправить в ДО» — нельзя."""
    rec = _rec(db, deal.id)
    if rec.sent_at:
        raise ClosingError(409, "Сделка уже отправлена в ДО — себестоимость не меняется")
    if cost is not None and float(cost) < 0:
        raise ClosingError(400, "Себестоимость — число не меньше нуля")
    rec.cost_net = _r2(float(cost)) if cost is not None else None
    rec.updated_by, rec.updated_at = getattr(user, "id", None), datetime.utcnow()
    db.flush()
    return compute(db, deal, rec=rec)


def _unit_of(base: list) -> Optional[str]:
    """В каких единицах считать сверку: 'clicks' (все базовые строки CPC), 'fix' (все «Фикс/Пакет»), None — показы.

    Правило из макета «Закрытие по услугам» (14.10.2026, раздел 5): у CPM и видео деньги идут по показам, у CPC — по
    кликам, у фикса — по пакетам; показы фикса справочные и на сумму не влияют. Смешанный состав (CPM + CPC) остаётся
    в показах: одной цифрой его не описать, а доля каждой строки и так считается по её объёму в `_lines`."""
    from app.sales import mp_row
    models = [(r.get("model") or "").strip().upper() for r in base]
    if not models:
        return None
    if all(mp_row.is_cpc(m) for m in models):
        return "clicks"
    if all(m in FIX_MODELS for m in models):
        return "fix"
    return None


def _plan_fact(db: Session, deal, rec, base: list, base_net: float) -> dict:
    """План, факт и бонус в единицах СТРОКИ. Контур аккаунта (владелец 19.10.2026): факт вводит аккаунт — решает ЦИКЛ
    услуги, а не наличие РК (у части таких сделок стадии заводят пустую РК, и по ней «факта нет» навсегда). Отправленная
    в ДО сверка — замороженные числа (в тех же единицах, в каких считали на момент отправки)."""
    from app.final_recon import flow as FLOW
    from app.sales import mp_row
    account = FLOW.is_account(db, deal)
    unit = _unit_of(base)
    frozen = bool(rec and rec.sent_at)
    entry = _fact_entry(db, deal, base, not account, frozen)
    plan_rk, fact_shows, fact_clicks = (None, None, None) if account else _facts(db, deal)
    plan_mp = float(sum((r["volume"] or 0) for r in base if mp_row.is_cpm(r.get("model"))))
    if unit:
        # Единицы строки: план — объём МП в этих единицах, факт — клики из статистики (CPC). У фикса факта из
        # статистики нет вовсе: пакеты ведёт аккаунт, и без его ввода сверка честно остаётся без факта.
        plan = float(sum((r.get("volume") or 0) for r in base))
        fact = fact_clicks if unit == "clicks" else None
        source = "stats" if fact is not None else None
        if account and entry["complete"]:
            plan, fact, source = entry["plan"], entry["total"], "entered"
    else:
        source = "stats" if fact_shows is not None else None
        fact = fact_shows
        if account and entry["complete"]:
            plan_mp, fact, source = entry["plan"], entry["total"], "entered"
        plan = plan_rk or plan_mp
    if frozen:
        plan, fact = float(rec.plan_shows or 0), (float(rec.fact_shows) if rec.fact_shows is not None else None)
        bonus = float(rec.bonus_shows or 0)
    else:
        bonus = bonus_shows(deal.bonus_traffic_mode, deal.bonus_traffic_value, plan, base_net)
    return {"plan": plan, "fact": fact, "bonus": bonus, "source": source, "entry": entry, "frozen": frozen, "unit": unit}


def _money(db: Session, deal, rec, pf: dict, base_net: float, base: list, extras: list, *, plan_only: bool = False) -> dict:
    """Режим и суммы ДС: по факту / под МП / вручную, платные допы, НДС, СК. СК (владелец 14.10): «скидка в счёт» уменьшает сумму ДС;
    «постоплата» — отдельным документом потом, сумму ДС не трогает."""
    from app.final_recon import sk as SK
    from app.sales.mp_amounts import vat_pct_of
    plan, fact = pf["plan"], pf["fact"]
    mode = "plan" if plan_only else ((rec.ds_mode if rec and rec.ds_mode else None) or default_mode(plan, fact))
    by_fact = _r2(min(fact, plan) / plan * base_net) if (fact is not None and plan) else None
    amounts = {"fact": by_fact, "plan": base_net,
               "manual": _r2(rec.ds_manual_net) if rec and rec.ds_manual_net is not None else None}
    base_ds = amounts.get(mode)
    if pf["frozen"] and rec.base_net is not None and not plan_only:
        base_ds = _r2(rec.base_net)
    paid_extras = _r2(sum((e["amount"] or 0) for e in extras if not e.get("bonus")))
    vat = vat_pct_of(deal, _mp_of(db, deal))
    total_net = _r2((base_ds or 0) + paid_extras) if base_ds is not None else None
    sk = SK.of_deal(db, deal)
    # База СК — базовая услуга, без платных допов (владелец 07.11.2026: «доп услуги не облагаются СК и тем более к ним
    # не применяется скидка в счёт»). Допы идут в ДС полной суммой.
    sk_net = _r2(base_ds * float(sk["percent"] or 0) / 100.0) if (base_ds is not None and sk["mode"] and sk["percent"]) else 0.0
    if sk["mode"] == "скидка в счёт" and total_net is not None:
        total_net = _r2(total_net - sk_net)
    mp_disc, double = double_sk(base, sk)
    # НДС — по строкам, как в ДС и УПД (владелец 22.10.2026): строки базы под сумму сверки, платные допы. Скидка в счёт — в цене
    # строк базы, отдельной строки нет (11.11.2026, как `layout._fold_discounts`).
    total_vat = None
    if total_net is not None:
        in_bill = sk_net if sk["mode"] == "скидка в счёт" else 0.0
        nets = (M.scale_to([r["amount"] or 0 for r in base], _r2((base_ds or 0) - in_bill))
                + [e["amount"] or 0 for e in extras if not e.get("bonus")])
        total_vat = M.doc_vat(nets, vat)
    return {"mode": mode, "amounts": amounts, "base_ds": base_ds, "paid_extras": paid_extras, "vat": vat, "total_net": total_net,
            "total_vat": total_vat,
            "sk": {**sk, "amount_net": sk_net, "mp_discount": mp_disc, "double": double,
                   "before_net": _r2(total_net + sk_net) if (total_net is not None and sk["mode"] == "скидка в счёт") else total_net}}


DOUBLE_SK = ("Скидка вычтется дважды: в строках медиаплана уже скидка {mp} %, а по агентским условиям — «скидка в счёт» {sk} %. "
             "Уберите скидку из медиаплана (скидка в счёт уменьшит цену в ДС сама) или поправьте СК по этой сделке")


DOUBLE_SK_GAP = 1.0      # п.п.: скидка в МП так близко к % СК — это сама СК, вписанная второй раз


def double_sk(base: list, sk: dict) -> tuple:
    """Скидка в строках МП поверх «скидки в счёт» по правилу (прод 06.11.2026: скидка и в МП, и по условиям).
    Двойной вычет — только когда СК пришла из правила: поправленная по сделке СК — осознанный выбор аккаунта (бывает законная
    скидка клиенту поверх агентской), её показываем, но не блокируем. И по правилу двойная — только когда в МП вписана сама СК:
    процент строки в пределах ±1 п.п. от процента правила (владелец 06.11.2026: у агентства 10 % в МП — скидка клиенту к CGV,
    45 % — комиссия агентства, законная пара; 45,8 % в МП при 44,8 % по правилу — та же СК с опечаткой)."""
    mp = sorted({round(float(r.get("discount") or 0) * 100, 2) for r in base if float(r.get("discount") or 0) > 0})
    pct = float(sk.get("percent") or 0)
    double = (sk.get("mode") == "скидка в счёт" and pct > 0 and sk.get("source") == "rule"
              and any(abs(x - pct) <= DOUBLE_SK_GAP for x in mp))
    return mp, double


def _assert_not_double(state: dict) -> None:
    sk = state["sk"]
    if sk.get("double"):
        mp = ", ".join(f"{x:g}" for x in sk["mp_discount"]).replace(".", ",")
        raise ClosingError(409, DOUBLE_SK.format(mp=mp, sk=f"{float(sk['percent']):g}".replace(".", ",")))


NO_CONTRACT = ("Не выбран доходный договор — сверку не подтвердить: по нему собираются ДС и закрывающие. Выберите договор в блоке ОРД "
               "карточки или отметьте «Прямой рекламодатель».")


def contract_missing(db: Session, deal) -> bool:
    """Основная воронка (полный цикл): без доходного договора сверку не подтвердить, кроме прямого рекламодателя (владелец 14.11.2026).
    Договор — тот же, что у требования стадии: выбранный вручную или единственный договор плательщика с отметкой ОРД (`resolve_final`).
    Контур аккаунта и приоритезацию не запирает."""
    from app.final_recon import flow as FLOW
    from app.ord import matching as M
    from app.ord import readiness
    if FLOW.of_deal(db, deal) != FLOW.FULL or readiness.is_direct(deal) or deal.ord_final_contract_id:
        return False
    return M.resolve_final(db, deal).contract is None


def _keep_resolved_contract(db: Session, deal) -> None:
    """Договор найден сам — при подтверждении сверки записываем его в сделку: пакет ДС собирается только по сохранённому
    (`master_deal.service`: «доходный договор — ключ пакета»). Иначе сверка подтверждена, а «Отправить в ДО» отказывает (14.11.2026)."""
    if deal.ord_final_contract_id:
        return
    c = _final_contract(db, deal)
    if c is not None:
        deal.ord_final_contract_id = c.id


def _assert_contract(db: Session, deal) -> None:
    if contract_missing(db, deal):
        raise ClosingError(409, NO_CONTRACT)


def drop_confirmation(db: Session, deal_id: int) -> None:
    """Сменились договор или плательщик — СК могла смениться, а с ней сумма ДС: подтверждение сверки снимается (06.11.2026:
    сверку подтвердили без договора, на сумму без СК, договор выбрали следом — и в ДО ушла другая сумма). Отправленную не трогаем."""
    rec = db.get(FinalReconDeal, deal_id)
    if rec is not None and not rec.sent_at and rec.confirmed_at:
        rec.confirmed_at = rec.confirmed_by = None


def _lines(base: list, extras: list, pf: dict) -> list:
    """Строки блока. Название — как в ДС: позиция и поверхность; факт строки — введённый аккаунтом, иначе доля факта РК по её объёму."""
    fact, entry = pf["fact"], pf["entry"]
    vol_base = float(sum((r.get("volume") or 0) for r in base)) or 0.0
    entered = {x["row_id"]: x["fact"] for x in entry["rows"]} if pf["source"] == "entered" else {}

    def row_fact(r):
        if r.get("row_id") in entered:
            return round(entered[r.get("row_id")])
        return round(fact * (r.get("volume") or 0) / vol_base) if (fact is not None and vol_base) else None
    return ([{"kind": "base", "name": " · ".join(x for x in (r.get("position"), r.get("device")) if x),
              "model": r.get("model"), "volume": r.get("volume"), "unit_price": r.get("unit_price"), "fact": row_fact(r),
              "plan_net": _r2(r["amount"])} for r in base]
            + [{"kind": "extra", "name": e.get("position"), "model": e.get("model"), "bonus": bool(e.get("bonus")),
                "unit_price": None if e.get("bonus") else e.get("unit_price"),
                "net": 0.0 if e.get("bonus") else _r2(e["amount"])} for e in extras])


def _meta(db: Session, rec, frozen: bool, base_net: float, paid_extras: float) -> dict:
    """Отметки сверки: подтверждение, отправка, себестоимость, «закрыть без документов», кто поставил ручную сумму."""
    has = rec is not None
    return {
        "frozen": frozen, "sent_at": rec.sent_at if has else None,
        "confirmed": bool(has and rec.confirmed_at), "confirmed_at": rec.confirmed_at if has else None,
        "cost_net": _r2(float(rec.cost_net)) if has and rec.cost_net is not None else None,
        # Бонусное размещение (19.10.2026): сумма МП 0 ₽ (база и платные допы) → «Закрыть без документов», сразу в архив, без ДС.
        "no_docs": {"eligible": (not frozen) and _r2(base_net) == 0 and _r2(paid_extras) == 0,
                    "closed_at": rec.closed_no_docs_at.isoformat(timespec="seconds") if has and rec.closed_no_docs_at else None,
                    "closed_by": _user_name(db, rec.closed_no_docs_by) if has and rec.closed_no_docs_by else None},
        "manual_by": _user_name(db, rec.updated_by) if (has and rec.ds_mode == "manual") else None,   # подпись на пине «Вручную»
        "manual_volume": int(rec.ds_manual_volume) if has and rec.ds_manual_volume else None,
        "mode_set": bool(has and rec.ds_mode),
    }


def compute(db: Session, deal, *, rec: Optional[FinalReconDeal] = None, plan_only: bool = False) -> dict:
    """Состояние блока «Итоговая сверка» сделки. `rec` — строка сверки (если уже загружена). `plan_only` — суммы «под МП»
    независимо от выбранного режима: ДС на старте выпускается на план, когда факта и сверки ещё нет (02.11.2026).

    В реестре мастер-сделок (`memo`) сверка одной сделки считается один раз за запрос: «что сделать», раскладка и
    эффективность звали её до трёх раз (аудит 21.10.2026, F1). Вне `memo` — всегда свежий расчёт. Ключ — (сделка, plan_only):
    до 15.11.2026 расчёт «под МП» шёл мимо памятки, и пакет с ДС на старте считал сверку сделки дважды (раскладка и сумма в `ready`)."""
    memo = getattr(db, "info", {}).get("cl_memo") if rec is None else None
    if memo is None:
        return _compute(db, deal, rec=rec, plan_only=plan_only)
    key = (deal.id, bool(plan_only))
    if key not in memo:
        memo[key] = _compute(db, deal, plan_only=plan_only)
    import copy
    return copy.deepcopy(memo[key])


class memo:
    """`with CL.memo(db):` — кэш сверки на время ОДНОГО чтения (реестр). Пишущие пути его не включают."""
    def __init__(self, db: Session):
        self.db = db

    def __enter__(self):
        self.db.info["cl_memo"] = {}
        return self

    def __exit__(self, *exc):
        self.db.info.pop("cl_memo", None)
        return False


def _compute(db: Session, deal, *, rec: Optional[FinalReconDeal] = None, plan_only: bool = False) -> dict:
    """Расчёт сверки без кэша. Шаги — `_plan_fact`, `_money`, `_lines`, `_meta`."""
    rec = rec if rec is not None else _rec_of(db, deal)
    rows = _plan_rows_of(db, deal.id)
    base = [r for r in rows if r.get("kind") != "extra"]
    extras = [r for r in rows if r.get("kind") == "extra"]
    base_net = _r2(sum(r["amount"] or 0 for r in base))
    pf = _plan_fact(db, deal, rec, base, base_net)
    mo = _money(db, deal, rec, pf, base_net, base, extras, plan_only=plan_only)
    plan, fact, mode, total_net = pf["plan"], pf["fact"], mo["mode"], mo["total_net"]
    meta = _meta(db, rec, pf["frozen"], base_net, mo["paid_extras"])
    # Можно ли ещё менять сумму ДС (мастеру и админу; кто именно — решает роутер): до отправки — да, после — пока пакет не ушёл в 1С.
    meta["sum_open"] = (not pf["frozen"]) or (not (rec and rec.closed_no_docs_at) and _sum_open(package_status(db, deal.id)))
    return {
        "deal_id": deal.id, "deal_code": deal.code,
        "calculated_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "period": period_of_deal(deal),
        "fact_pct": round(fact / plan * 100, 1) if (fact is not None and plan) else None,
        "thresholds": {"under": UNDER_PCT, "over": OVER_PCT},     # пороги недо/перекрута — экран читает отсюда, своей копии не держит
        "sk": mo["sk"], **meta,
        "plan_shows": round(plan) if plan else 0,
        "fact_shows": round(fact) if fact is not None else None,
        "bonus": {"mode": deal.bonus_traffic_mode, "value": float(deal.bonus_traffic_value) if deal.bonus_traffic_value else None,
                  "shows": round(pf["bonus"])},
        "bonus_fact_shows": round(max((fact or 0) - plan, 0)) if fact is not None else None,
        "verdict": verdict(plan, fact, pf["bonus"]),
        "adfox_stale": _freshness(db, deal),
        "fact_source": pf["source"],
        "closing_to": _closing_to(db, deal),
        "contract_missing": contract_missing(db, deal),        # экран гасит «Подтвердить сверку» тем же правилом
        "fact_entry": pf["entry"],
        "lines": _lines(base, extras, pf),
        "base_plan_net": base_net,
        # Единицы в ДС: ручные — при «Вручную», по факту — факт (не больше плана), иначе план.
        "ds_volume": (int(rec.ds_manual_volume) if (mode == "manual" and rec and rec.ds_manual_volume)
                      else (round(min(fact, plan)) if (mode == "fact" and fact is not None) else round(plan) if plan else None)),
        "amounts": mo["amounts"],
        "mode": mode, "mode_default": default_mode(plan, fact),
        "base_ds_net": mo["base_ds"],
        "paid_extras_net": mo["paid_extras"],
        "vat_rate": mo["vat"],
        "total_net": total_net,
        "total_vat": mo["total_vat"],
        "total_gross": _r2(total_net + mo["total_vat"]) if total_net is not None else None,
    }


def _rec(db: Session, deal_id: int) -> FinalReconDeal:
    rec = db.get(FinalReconDeal, deal_id)
    if rec is None:
        rec = FinalReconDeal(deal_id=deal_id)
        db.add(rec)
        # Сразу в сессию: `db.get` не видит НЕзаписанный объект, и второй вызов после отказа (400) создал бы дубль ключа.
        db.flush()
    return rec


# Сумма ДС после «Отправить в ДО» (владелец 22.10.2026): «до 1С можно, но только мастеру и админу». В «согласовании» ДС
# уже собраны из этой суммы — молча поменять её значит разойтись с документом, поэтому пакет сперва возвращают в раскладку.
OPEN_PACKAGE = ("черновик",)
AGREEMENT = "согласование"


def package_status(db: Session, deal_id: int) -> Optional[str]:
    """Статус мастер-сделки, в которую входит сделка; None — в пакет ещё не взята."""
    return db.execute(text("""SELECT m.status FROM master_deal_items i JOIN master_deals m ON m.id = i.master_deal_id
                               WHERE i.deal_id = :d LIMIT 1"""), {"d": deal_id}).scalar()


def _sum_open(status: Optional[str]) -> bool:
    return status is None or status in OPEN_PACKAGE


def _assert_sum_open(db: Session, deal_id: int, privileged: bool):
    if not privileged:
        raise ClosingError(403, "Сделка уже отправлена в ДО — сумму меняет мастер или админ")
    st = package_status(db, deal_id)
    if st == AGREEMENT:
        raise ClosingError(409, "Пакет на согласовании: ДС уже собраны из этой суммы. Верните пакет в раскладку и поменяйте сумму")
    if not _sum_open(st):
        raise ClosingError(409, f"Пакет ушёл в 1С («{st}») — сумма ДС зафиксирована")


def set_mode(db: Session, deal, mode: str, manual_net: Optional[float], user, *, privileged: bool,
             manual_volume: Optional[float] = None) -> dict:
    """Пин суммы ДС. «Вручную» — только мастер/админ и не больше суммы МП; после «Отправить в ДО» — тоже только они."""
    if mode not in MODES:
        raise ClosingError(400, "Сумма в ДС: по факту / под МП / вручную")
    rec = _rec(db, deal.id)
    if rec.sent_at:
        if rec.closed_no_docs_at:
            raise ClosingError(409, "Сделка закрыта без документов — ДС не будет, сумму менять незачем")
        _assert_sum_open(db, deal.id, privileged)
    if mode == "manual":
        if not privileged:
            raise ClosingError(403, "Ручная сумма — только мастер или админ")
        state = compute(db, deal, rec=rec)
        v = float(manual_net or 0)
        if v <= 0:
            raise ClosingError(400, "Укажите сумму больше нуля")
        if M.dec(_r2(v)) > M.dec(_r2(state["base_plan_net"])):
            raise ClosingError(400, f"Сумма не больше суммы МП ({state['base_plan_net']:,.2f})".replace(",", " "))
        rec.ds_manual_net = _r2(v)
        rec.ds_manual_volume = int(round(manual_volume)) if manual_volume and manual_volume > 0 else None
    rec.ds_mode = mode
    rec.confirmed_at = rec.confirmed_by = None      # расчёт изменился — подтверждение снимается
    rec.updated_by = getattr(user, "id", None)
    rec.updated_at = datetime.utcnow()
    if rec.sent_at:                      # отправленная: итог пересчитывается под новый пин
        rec.base_net = None
        db.flush()
        rec.base_net = compute(db, deal, rec=rec)["base_ds_net"]
    db.flush()
    return compute(db, deal, rec=rec)


def freeze(db: Session, deal, user) -> dict:
    """«Отправить в ДО»: заморозить показы, бонус, пин и итог базовой услуги. Повтор — не перезаписывает."""
    rec = _rec(db, deal.id)
    if rec.sent_at:
        return compute(db, deal, rec=rec)
    state = compute(db, deal, rec=rec)
    if state["base_ds_net"] is None:
        raise ClosingError(409, "Сумма в ДС не определена: факта ещё нет — выберите «Под МП» или дождитесь статистики")
    _assert_not_double(state)
    rec.plan_shows = state["plan_shows"]
    rec.fact_shows = state["fact_shows"]
    rec.bonus_shows = state["bonus"]["shows"]
    rec.ds_mode = state["mode"]
    rec.base_net = state["base_ds_net"]
    rec.sent_at = datetime.utcnow()
    rec.sent_by = getattr(user, "id", None)
    db.flush()
    return compute(db, deal, rec=rec)


def reopen(db: Session, deal) -> bool:
    """Снять заморозку сверки — когда пакет вернули в раскладку (03.12.2026, U5VYYQ): ДС пакета удалены, в 1С ничего
    не ушло, значит и фиксировать цифры нечем. Снимок (план/факт/бонус/сумма) стирается: собранная ранее сверка должна
    считаться заново, по свежей статистике. Пин режима остаётся — это осознанный выбор аккаунта, а не состояние отправки.
    Подтверждение снимается: цифры могли измениться, и подтверждать их должен человек. → True, если размораживали."""
    rec = _rec(db, deal.id)
    if not rec.sent_at:
        return False
    rec.sent_at = rec.sent_by = None
    rec.plan_shows = rec.fact_shows = rec.bonus_shows = None
    rec.base_net = None
    rec.confirmed_at = rec.confirmed_by = None
    rec.updated_at = datetime.utcnow()
    db.flush()
    return True


def confirm(db: Session, deal, on: bool, user) -> dict:
    """«Подтвердить сверку» / снять подтверждение. После «Отправить в ДО» не меняется."""
    rec = _rec(db, deal.id)
    if rec.sent_at:
        raise ClosingError(409, "Сделка уже отправлена в ДО — сверка зафиксирована")
    state = compute(db, deal, rec=rec)
    if on and state["base_ds_net"] is None:
        raise ClosingError(409, "Сверка не посчиталась: факта ещё нет — выберите «Под МП» или дождитесь статистики")
    if on:
        _assert_not_double(state)
        _assert_contract(db, deal)
        _keep_resolved_contract(db, deal)
    rec.confirmed_at = datetime.utcnow() if on else None
    rec.confirmed_by = getattr(user, "id", None) if on else None
    db.flush()
    return compute(db, deal, rec=rec)
