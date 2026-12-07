# -*- coding: utf-8 -*-
"""Отчёт клиенту по РК — данные (владелец 05.10.2026, план docs/ПЛАН_отчёт_клиенту_по_РК.md).

Аккаунт отправляет его клиенту, поэтому здесь только НАШ боевой факт (`stat_sources.COMBAT`:
DSP и Adfox) — Weborama не показываем, денег нет. Срезы — как в образце владельца: по
площадкам, по дням, по креативам × площадкам, по креативам × дням; в каждом показы и клики.
Уники — модель SIMB ID в ОБОИХ комплектах (владелец 24.10.2026: DSP уников не отдаёт); где Adfox
прислал реальные уники, его доля дня берётся реальной. В комплекте факта клики — реальные.

Период по умолчанию — от старта РК до последней даты, за которую есть данные; можно задать свой.

Откуда креатив:
* DSP — сырьё по креативу (`dsp_stat_raw` в аналитической базе), хеш → наша строка
  креатива через `stat_store.hash_map(...).rows` (текущие хеши + перевыгрузки из журнала);
* Adfox — разбивка импорта `adfox_creative_stat`.
Креатив в отчёте — комплект (`root_set_id`): один баннер на разных площадках — одна позиция.
Сумма креативов может быть меньше площадки: показы, которые DSP не разнесла по нашим
креативам, и дни Adfox, загруженные до 05.10.2026 без разбивки, в блоки креативов не попадают.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.ad.stat_sources import OWN

NO_PLACEMENT = "без площадки"


@dataclass
class Report:
    head: dict
    totals: dict
    by_placement: List[dict] = field(default_factory=list)
    by_day: List[dict] = field(default_factory=list)
    creatives: List[dict] = field(default_factory=list)   # [{label, by_placement, by_day}]
    # группы креативов (владелец 24.10.2026) — блоки того же вида, что креативы
    groups: List[dict] = field(default_factory=list)
    # площадка → {день: показы} — для листа «По неделям» (владелец 05.10.2026)
    # площадка → {день: [показы, клики]} — для листа «По неделям» (владелец 05.10.2026)
    site_days: Dict[str, Dict[date, list]] = field(default_factory=dict)
    # (строка креатива, день) → [показы, клики, уники] — уники по креативам для страницы «Отчёт по РК»
    pair_days: Dict[tuple, list] = field(default_factory=dict)


def _row(label, shows, clicks, uniques=None) -> dict:
    return {"label": label, "shows": int(shows or 0), "clicks": int(round(clicks or 0)),
            "uniques": None if uniques is None else int(round(uniques))}


def head_of(db: Session, campaign_id: int) -> Optional[dict]:
    r = db.execute(text("""
        SELECT c.id, c.date_start, c.date_end, c.plan_show, c.ms_campaign_xxhash,
               d.id AS deal_id, d.code, d.title,
               coalesce(a.short_name, a.name) AS advertiser, b.name AS brand,
               coalesce(ag.short_name, ag.name) AS agency
          FROM ad_campaign c JOIN sales_deals d ON d.id = c.deal_id
          LEFT JOIN sales_advertisers a ON a.id = d.advertiser_id
          LEFT JOIN sales_brands b ON b.id = d.brand_id
          LEFT JOIN sales_agencies ag ON ag.id = d.agency_id
         WHERE c.id = :c"""), {"c": campaign_id}).mappings().first()
    return dict(r) if r else None


def _spread_int(total: int, weights: list) -> list:
    """Разложить целое по весам так, чтобы сумма сошлась ровно.

    Остаток от округления раздаётся по одному самым крупным долям — иначе блоки
    креативов в сумме не сходятся с итогом площадки на единицы показов.
    """
    total = int(round(total))
    if total <= 0 or not weights:
        return [0] * len(weights)
    base = sum(weights)
    if base <= 0:
        return [0] * len(weights)
    raw = [total * w / base for w in weights]
    out = [int(x) for x in raw]
    order = sorted(range(len(raw)), key=lambda i: (raw[i] - out[i], weights[i]), reverse=True)
    for i in range(total - sum(out)):
        out[order[i % len(order)]] += 1
    return out


def period_of(*, start, end, first, last, date_from=None, date_to=None) -> dict:
    """Период отчёта и правый край колонок дней (ревью 05.10.2026).

    * начало — заданное, иначе старт РК, иначе первый день данных (у РК без дат был 500);
    * конец цифр — заданный, иначе последний день данных;
    * колонки дней — по умолчанию до конца флайта (будущие пустые), но не короче последнего
      дня данных: докрутка после конца флайта и РК без даты окончания не теряют дни;
      при заданном периоде — ровно по нему.
    """
    d1 = date_from or start or first
    d2 = date_to or last or end or d1
    if date_to:
        days_to = date_to
    else:
        days_to = max(x for x in (end, last, d2, d1) if x) if (d1 or d2) else None
    return {"from": d1, "to": d2, "days_to": days_to}


# Дни с данными: факт системы ИЛИ отчёт площадки по креативам (`ad_creative_stat`).
# У площадки вне нашей DSP (Купер) факта в `ad_campaign_stat` нет вовсе, и раньше отчёт
# считался пустым: «Первый день показов» не наступал, выгрузка отказывала (02.12.2026).
_DAYS_SQL = """
    SELECT {agg}(d) FROM (
      SELECT {agg}(date) AS d FROM ad_campaign_stat
       WHERE campaign_id = :c AND source = ANY(:s) AND shows > 0
      UNION ALL
      SELECT {agg}(s.date) FROM ad_creative_stat s
        JOIN ad_campaign_creative cr ON cr.id = s.creative_id
       WHERE cr.campaign_id = :c AND s.shows > 0
    ) t"""


def first_data_day(db: Session, campaign_id: int) -> Optional[date]:
    return db.execute(text(_DAYS_SQL.format(agg="min")),
                      {"c": campaign_id, "s": list(OWN)}).scalar()


def last_data_day(db: Session, campaign_id: int) -> Optional[date]:
    return db.execute(text(_DAYS_SQL.format(agg="max")),
                      {"c": campaign_id, "s": list(OWN)}).scalar()


def deal_report_ready(db: Session, deal_id: int) -> bool:
    """Отчёт клиенту доступен, только когда у РК сделки есть статистика хотя бы за день
    (владелец 05.10.2026) — пустой отчёт клиенту не отправляют."""
    has_fact = db.execute(text("""
        SELECT 1 FROM ad_campaign c JOIN ad_campaign_stat s ON s.campaign_id = c.id
         WHERE c.deal_id = :d AND s.source = ANY(:s) AND s.shows > 0 LIMIT 1"""),
        {"d": deal_id, "s": list(OWN)}).first()
    if has_fact:
        return True
    # Креативы площадки без нашего факта (Купер): отчёт клиенту тоже возможен.
    return bool(db.execute(text("""
        SELECT 1 FROM ad_campaign c
          JOIN ad_campaign_creative cr ON cr.campaign_id = c.id
          JOIN ad_creative_stat s ON s.creative_id = cr.id
         WHERE c.deal_id = :d AND s.shows > 0 LIMIT 1"""), {"d": deal_id}).first())


def _creative_labels(db: Session, campaign_id: int) -> Dict[int, tuple]:
    """строка креатива → (ключ комплекта, подпись, площадка, №, группа). Подпись — «Креатив №N · название»."""
    out = {}
    for cid, set_id, no, title, domain, pname, grp in db.execute(text("""
        SELECT cr.id, coalesce(cr.root_set_id, cs.id), coalesce(cs.no, cr.creative_no),
               cs.title, p.domain, p.name, cs.report_group
          FROM ad_campaign_creative cr
          LEFT JOIN launch_prep_pair pr ON pr.id = cr.pair_id
          LEFT JOIN launch_prep_creative_set cs ON cs.id = coalesce(cr.root_set_id, pr.set_id)
          LEFT JOIN ad_campaign_placement pl ON pl.id = cr.placement_id
          LEFT JOIN sales_publishers p ON p.id = pl.publisher_id
         WHERE cr.campaign_id = :c"""), {"c": campaign_id}).all():
        label = f"Креатив №{no}" + (f" · {title.strip()}" if title and title.strip() else "")
        out[cid] = (set_id or f"no{no}", label, domain or pname or NO_PLACEMENT, no or 0, grp)
    return out


def _dsp_creative_days(db: Session, dsp_db, camp: dict, d1: date, d2: date) -> Dict[tuple, list]:
    """(строка креатива, день) → [показы, клики] из сырья DSP — общий источник `ad/creative_fact`."""
    from app.ad import creative_fact
    return creative_fact.dsp_days(db, dsp_db, camp["id"], camp.get("ms_campaign_xxhash"), d1, d2)


def with_real_uniques(model_un: float, shows: int, adfox_shows: int, adfox_uniques) -> float:
    """Площадка-день: доля Adfox с РЕАЛЬНЫМИ униками заменяет свою долю модели (пропорционально показам)."""
    if adfox_uniques is None or not shows or not adfox_shows:
        return model_un
    share = min(1.0, adfox_shows / shows)
    return model_un * (1 - share) + float(adfox_uniques)


def report_groups(db: Session, campaign_id: int) -> List[str]:
    """Группы креативов РК — те, что аккаунт задал креативам сделки (владелец 24.10.2026)."""
    return [g for (g,) in db.execute(text("""
        SELECT DISTINCT cs.report_group FROM ad_campaign c JOIN launch_prep_creative_set cs ON cs.deal_id = c.deal_id
         WHERE c.id = :c AND cs.report_group IS NOT NULL ORDER BY 1"""), {"c": campaign_id}).all()]


def build(db: Session, campaign_id: int, date_from: Optional[date] = None,
          date_to: Optional[date] = None, dsp_db=None, model: bool = False,
          group: Optional[str] = None) -> Optional[Report]:
    """`group` — отчёт по группе креативов (владелец 24.10.2026): только её креативы, площадки и дни
    считаются из их пар, а не из факта площадки; плана нет — план РК к группе не относится.

    `model=True` — комплект «с поправкой» (SIMB ID, владелец 05.10.2026): показы те же,
    реальные; клики и уники — от коэффициентов пары «площадка × креатив» за день
    (`report_coef`, фиксируются разово). Показы, которые не разнесены по креативам, получают
    базовые коэффициенты без поправки."""
    camp = head_of(db, campaign_id)
    if camp is None:
        return None
    last = last_data_day(db, campaign_id)
    per_ = period_of(start=camp["date_start"], end=camp["date_end"],
                     first=first_data_day(db, campaign_id), last=last,
                     date_from=date_from, date_to=date_to)
    d1, d2 = per_["from"], per_["to"]
    src = list(OWN)

    # ── площадки и дни: факт системы ────────────────────────────────────────
    rows = db.execute(text("""
        SELECT s.date, coalesce(p.domain, p.name) AS site, sum(s.shows) AS shows, sum(s.clicks) AS clicks,
               sum(s.shows) FILTER (WHERE s.source = 'adfox' AND s.uniques IS NOT NULL) AS adfox_shows,
               sum(s.uniques) FILTER (WHERE s.source = 'adfox') AS adfox_uniques
          FROM ad_campaign_stat s
          LEFT JOIN ad_campaign_placement pl ON pl.id = s.placement_id
          LEFT JOIN sales_publishers p ON p.id = pl.publisher_id
         WHERE s.campaign_id = :c AND s.source = ANY(:s) AND s.date BETWEEN :a AND :b
         GROUP BY 1, 2"""), {"c": campaign_id, "s": src, "a": d1, "b": d2}).mappings().all()
    rows = [dict(r) for r in rows]
    # ── креативы: DSP-сырьё + разбивка Adfox ────────────────────────────────
    labels = _creative_labels(db, campaign_id)
    per: Dict[tuple, list] = dict(_dsp_creative_days(db, dsp_db, camp, d1, d2))
    # Отчёт площадки по креативам (`ad_creative_stat`, файл Купера) ЗАМЕНЯЕТ пару
    # «креатив × день», а не складывается с сырьём DSP (02.12.2026). Это один и тот же
    # показ, посчитанный двумя системами: 27.11 у cr9 сырьё дало 1 784, отчёт площадки —
    # 337, и сумма 2 121 уезжала в выгрузку клиенту. Ровно то же правило уже работает
    # в отчёте РК (`rk_analysis.creative_days_of`) — иначе экран и Excel расходятся.
    plat = db.execute(text("""
        SELECT cr.id, s.date, s.shows, s.clicks FROM ad_creative_stat s
          JOIN ad_campaign_creative cr ON cr.id = s.creative_id
         WHERE cr.campaign_id = :c AND s.date BETWEEN :a AND :b"""),
        {"c": campaign_id, "a": d1, "b": d2}).all()
    covered = set()
    plat_site_day: Dict[tuple, list] = defaultdict(lambda: [0, 0])
    for cid, day, shows, clicks in plat:
        per[(cid, day)] = [int(shows or 0), int(clicks or 0)]
        covered.add((cid, day))
        if cid in labels:
            acc = plat_site_day[(labels[cid][2], day)]
            acc[0] += int(shows or 0)
            acc[1] += int(clicks or 0)

    # Площадка-день по отчёту площадки: у Купера факта в `ad_campaign_stat` нет вовсе, и без
    # этого его строки не доходили до итогов вовсе (02.12.2026, «отчёт в Excel не бьётся»).
    if plat_site_day:
        by_key = {(r["site"] or NO_PLACEMENT, r["date"]): r for r in rows}
        for (site, day), v in plat_site_day.items():
            r = by_key.get((site, day))
            if r is None:
                r = {"date": day, "site": site, "shows": 0, "clicks": 0,
                     "adfox_shows": 0, "adfox_uniques": None}
                rows.append(r)
                by_key[(site, day)] = r
            r["shows"] = v[0]
            if not model:
                r["clicks"] = v[1]

    for cid, day, shows, clicks in db.execute(text("""
        SELECT a.creative_id, a.date, a.shows, a.clicks FROM adfox_creative_stat a
          JOIN ad_campaign_creative cr ON cr.id = a.creative_id
         WHERE cr.campaign_id = :c AND a.date BETWEEN :a AND :b"""),
            {"c": campaign_id, "a": d1, "b": d2}).all():
        if (cid, day) in covered:      # пара уже посчитана отчётом площадки
            continue
        acc = per.setdefault((cid, day), [0, 0])
        acc[0] += shows or 0
        acc[1] += clicks or 0
    per = {k: v for k, v in per.items() if k[0] in labels and (v[0] or v[1])
           and (group is None or labels[k[0]][4] == group)}

    # ── модель SIMB ID: уники (и в модели — клики) пары-дня от реальных показов ──
    from app.ad import report_coef
    from app.routers.simb_id import load as load_settings
    from app.ad.build import deal_plan
    settings = load_settings(db)
    mp_freq = deal_plan(db, camp["deal_id"])["freq"]          # частота флайта из МП (07.12.2026 — только для дней без фиксации)
    coefs = report_coef.ensure(db, [k for k, v in per.items() if v[0]], settings, mp_freq)
    # Частота МП НА ДАТУ (07.12.2026): она зафиксирована в строке дня вместе с остальными числами,
    # поэтому правка частоты в МП больше не двигает уники остатка и потолок недели задним числом.
    # Для дней, посчитанных до этой правки, значения нет — остаётся текущая частота МП (как было).
    day_freq = {day: c["mp_freq"] for (_cid, day), c in coefs.items() if c.get("mp_freq")}
    for k, v in per.items():
        d = report_coef.derive(v[0], coefs[k]) if k in coefs else {"uniques": 0, "clicks": 0, "reach": 0}
        # [показы, клики, уники, расчётный охват] — охват дня пары (16.11.2026): уники × (1 − повторы) × (1 − пересечение)
        per[k] = [v[0], d["clicks"] if model else v[1], d["uniques"], d["reach"]]
    rest_keep = (1 - report_coef.mid_reach(settings)[0] / 100) * (1 - report_coef.mid_reach(settings)[1] / 100)
    pair_site_day: Dict[tuple, list] = defaultdict(lambda: [0, 0, 0, 0])
    pairs_at: Dict[tuple, list] = defaultdict(list)
    # Креативы площадки за весь период: вес для остатка, у которого в этот день пар нет
    # (у Купера данные за 27–30.11 пришли «руками», без разбивки по креативам).
    site_weight: Dict[str, Dict[int, float]] = defaultdict(lambda: defaultdict(float))
    for (cid, day), v in per.items():
        pairs_at[(labels[cid][2], day)].append((cid, day))
        site_weight[labels[cid][2]][cid] += v[0] or 0
        acc = pair_site_day[(labels[cid][2], day)]
        for i, x in enumerate(v):
            acc[i] += x or 0

    if group is not None:
        # Группа: площадка-день — только её пары; остатка по базе нет (rest = 0).
        rows = [{"date": day, "site": site, "shows": v[0], "clicks": v[1], "adfox_shows": 0,
                 "adfox_uniques": None} for (site, day), v in pair_site_day.items()]

    # ── площадки и дни: факт системы (в модели — клики/уники из пар + остаток по базе) ─
    by_site: Dict[str, list] = defaultdict(lambda: [0, 0, 0])
    by_day: Dict[date, list] = defaultdict(lambda: [0, 0, 0])
    # [показы, клики, уники, расчётный охват] — уники модели читает и страница разбора РК; охват — лист «По неделям»
    site_days: Dict[str, Dict[date, list]] = defaultdict(lambda: defaultdict(lambda: [0, 0, 0, 0]))
    for r in rows:
        site, day, sh = r["site"] or NO_PLACEMENT, r["date"], r["shows"] or 0
        pv = pair_site_day.get((site, day), [0, 0, 0, 0])
        # Обратный случай: пары креативов БОЛЬШЕ площадки-дня (у Купера 27.11 сырьё DSP дало
        # 3 586, а день — 1 066, потому что остальное пришло ручной правкой). Ужимаем пары до
        # дня, иначе блоки креативов в сумме больше итога на ту же разницу (02.12.2026).
        keys_here = pairs_at.get((site, day), ())
        if keys_here and pv[0] > sh:
            weights = [max(per[k][0], 0) for k in keys_here]
            for k, val in zip(keys_here, _spread_int(sh, weights)):
                was = per[k][0]
                if was and not model:
                    per[k][1] *= val / was
                per[k][0] = val
            pv = pair_site_day[(site, day)] = [sh, pv[1], pv[2], pv[3]]
        rest = max(0, sh - pv[0])
        # База частоты этого дня — по частоте МП на дату (07.12.2026), а не по текущей.
        day_base_freq = report_coef.day_base(settings, day_freq.get(day, mp_freq))
        # Остаток, не разнесённый по креативам (ручная правка объёма, верификатор, площадка
        # без разбивки по дням): делим по фактическим долям того же дня. Без этого блоки
        # креативов в сумме меньше итога — у Купера 27–30.11 данные пришли «руками», и в
        # креативах их не было вовсе (владелец 02.12.2026).
        if rest > 0:
            keys = pairs_at.get((site, day)) or [(cid, day) for cid in site_weight.get(site, {})]
            weights = [max(per[k][0], 0) for k in keys] if pairs_at.get((site, day)) \
                else [max(site_weight[site][cid], 0) for cid, _ in keys]
            shares = _spread_int(rest, weights)
            ck_rest = (rest * settings["ctr_base"] / 100.0) if model \
                else max(0.0, float(r["clicks"] or 0) - pv[1])
            un_rest = (rest / day_base_freq) if day_base_freq else 0.0
            wsum = float(sum(weights)) or 1.0
            for k, add in zip(keys, shares):
                acc = per.setdefault(k, [0, 0, 0, 0])   # дня у креатива могло не быть вовсе
                acc[0] += add
                part = add / wsum
                if ck_rest:
                    acc[1] += ck_rest * part
                if un_rest:
                    acc[2] += un_rest * part
        ck = (pv[1] + rest * settings["ctr_base"] / 100) if model else (r["clicks"] or 0)
        rest_un = rest / day_base_freq if day_base_freq else 0
        un_model = pv[2] + rest_un
        un = with_real_uniques(un_model, sh, r["adfox_shows"] or 0, r["adfox_uniques"])
        if pv[2] > un:
            # реальные уники Adfox площадки-дня меньше модельных уников её креативов — креативы ужимаются до площадки,
            # иначе «по креативам» уников больше, чем у площадки (стало видно с частотой из МП, 17.11.2026)
            k_fit = un / pv[2]
            for key in pairs_at.get((site, day), ()):
                per[key][2] *= k_fit
                per[key][3] *= k_fit
        # Охват площадки-дня: доля «осталось после повторов и пересечения» — по парам дня, у остатка — середины диапазонов;
        # реальные уники Adfox получают ту же долю (они тоже за день, повторы недели в них есть)
        keep = (pv[3] + rest_un * rest_keep) / un_model if un_model else rest_keep
        site_days[site][day][0] += sh
        site_days[site][day][1] += ck
        site_days[site][day][2] += un
        site_days[site][day][3] += un * keep
        for acc in (by_site[site], by_day[day]):
            acc[0] += sh
            acc[1] += ck
            acc[2] += un

    def block(into: dict, key, label, no):
        return into.setdefault(key, {"label": label, "no": no,
                                     "site": defaultdict(lambda: [0, 0, 0]),
                                     "day": defaultdict(lambda: [0, 0, 0]),
                                     "site_day": defaultdict(lambda: defaultdict(lambda: [0, 0, 0, 0]))})

    groups: Dict[object, dict] = {}
    by_group: Dict[str, dict] = {}
    for (cid, day), v in per.items():
        key, label, site, no, grp = labels[cid]
        targets = [block(groups, key, label, no)]
        if grp and group is None:
            targets.append(block(by_group, grp, f"Группа «{grp}»", 0))
        for g in targets:
            g["site_day"][site][day][0] += v[0]
            g["site_day"][site][day][1] += v[1] or 0
            g["site_day"][site][day][2] += (v[2] if len(v) > 2 else 0) or 0
            g["site_day"][site][day][3] += (v[3] if len(v) > 3 else 0) or 0   # расчётный охват — «По неделям»
            for acc in (g["site"][site], g["day"][day]):
                for i in range(3):
                    acc[i] += (v[i] if i < len(v) else 0) or 0

    def mk(k, v):
        return _row(k, v[0], v[1], v[2])

    def site_rows(m):
        return [mk(k, v) for k, v in sorted(m.items(), key=lambda x: (-x[1][0], x[0]))]

    def day_rows(m):
        return [mk(k, v) for k, v in sorted(m.items())]

    def out_block(g):
        return {"label": g["label"], "by_placement": site_rows(g["site"]), "by_day": day_rows(g["day"]),
                "site_days": {k: dict(v) for k, v in g["site_day"].items()}}

    shows = sum(v[0] for v in by_site.values())
    clicks = int(round(sum(v[1] for v in by_site.values())))
    plan = None if group is not None else (int(camp["plan_show"] or 0) or None)
    return Report(
        head={**camp, "period_from": d1, "period_to": d2, "last_data": last,
              # колонки дней — до конца флайта, если период не задан (будущие дни пустые)
              "to_flight_end": date_to is None, "model": model,
              "days_to": per_["days_to"], "group": group,
              "mp_freq": mp_freq,                                  # текущая частота МП (для дней без фиксации)
              "day_mp_freq": day_freq},                            # частота МП на дату — потолок недели (07.12.2026)
        totals={"shows": shows, "clicks": clicks,
                "ctr": round(clicks / shows * 100, 2) if shows else None,
                "plan": plan, "done_pct": round(shows / plan * 100, 1) if plan else None},
        by_placement=site_rows(by_site),
        by_day=day_rows(by_day),
        site_days={k: dict(v) for k, v in site_days.items()},
        pair_days=per,
        creatives=[out_block(g) for g in sorted(groups.values(), key=lambda g: (g["no"], g["label"]))],
        groups=[out_block(by_group[k]) for k in sorted(by_group)],
    )
