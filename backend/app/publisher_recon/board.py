# -*- coding: utf-8 -*-
"""Чтение сверок: статусы месяца, детализация площадки, сводная за год.

Факт — `publisher_placement_v` (миграция 2026-10-26): из неё же читает кабинет площадки (`pub.campaign_v1`),
поэтому «наши показы» у менеджера и у площадки — одно число, а не два расчёта одной формулы.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.final_recon.flow import FULL, PRIO
from app.sales import stage_slots as SS

# Сверки начинаются с октября 2026 (владелец 26.10.2026): раньше месяцы закрывались без них, и звать сверять
# всё лето было бы неправдой. Месяц раньше старта — «без сверки», в сводной только наши данные.
START = "2026-10"

WAIT, READY, OUT, ANSWER, DONE = "ждёт закрытия", "готово", "ожидает", "есть ответ", "согласовано"
ORDER = {ANSWER: 0, "late": 1, OUT: 2, READY: 3, WAIT: 4, DONE: 5}
AGREED = "согласовано"
DONE_STATUS = "завершён"        # статус строки витрины у окончившегося размещения
REFUSED = "отказ"


def period_ok(period: str) -> bool:
    try:
        datetime.strptime(period or "", "%Y-%m")
        return True
    except ValueError:
        return False


def status_of(total: int, done: int, req: Optional[dict], today: date) -> tuple:
    """(статус, просрочено). Чистая функция — проверяется таблицей случаев.

    Пока сверку не отправили, статус считается из размещений: «готово», когда окончены ВСЕ размещения площадки
    за месяц (владелец 12.10.2026). После отправки — по переписке: последнее несистемное сообщение площадки =
    «есть ответ» (ход наш), иначе «ожидает»; просрочено — ожидаем дольше срока."""
    if req is None:
        return (READY if total and done >= total else WAIT), False
    if req.get("verdict") == AGREED:
        return DONE, False
    if req.get("last_side") == "площадка":
        return ANSWER, False
    due = req.get("due_at")
    return OUT, bool(due and due < today)


# Строка сверки — размещение РК (`launch_prep_target`) или площадка приоритезации (`prio_placements`, 16.11.2026): номера из
# разных последовательностей, поэтому ключ строки — с видом: «t<id>» / «p<id>». Его же получает экран как `placement_id`.
_MONTH_SQL = """
    SELECT 't' || v.placement_id AS key, 'рк' AS kind, v.placement_id AS id, t.deal_id, v.publisher_id, v.site, v.brand,
           v.service, v.surface, v.date_from, v.date_to, v.plan, v.fact, v.cpm, v.erid, v.status,
           d.our_stage_id AS stage_id, COALESCE(pipe.closing_flow, :full) AS flow
      FROM publisher_placement_v v JOIN launch_prep_target t ON t.id = v.placement_id
      LEFT JOIN sales_deals d ON d.id = t.deal_id
      LEFT JOIN sales_services svc ON svc.id = d.service_id
      LEFT JOIN sales_pipelines pipe ON pipe.id = COALESCE(d.realization_pipeline_id, svc.realization_pipeline_id)
     WHERE to_char(v.date_from, 'YYYY-MM') = :p
       -- архивное = снятое нами (правило 16.09.2026) — в сверку не идёт; витрина отдаёт его с отметкой (29.10.2026)
       AND v.archived_at IS NULL
       -- «отказ» без показов — не размещение; с показами (успела открутить до отказа) — оплачивается, в сверке
       AND (v.status <> :refused OR v.fact > 0)
       AND (CAST(:pub AS integer) IS NULL OR v.publisher_id = :pub)
    UNION ALL
    SELECT 'p' || v.placement_id, 'приоритезация', v.placement_id, v.deal_id, v.publisher_id, v.site, v.brand,
           v.service, v.surface, v.date_from, v.date_to, v.plan, v.fact, v.cpm, v.erid, v.status,
           d.our_stage_id, :prio
      FROM publisher_prio_placement_v v
      LEFT JOIN sales_deals d ON d.id = v.deal_id
     WHERE to_char(v.date_from, 'YYYY-MM') = :p
       AND (v.status <> :refused OR v.fact > 0)
       AND (CAST(:pub AS integer) IS NULL OR v.publisher_id = :pub)
     ORDER BY fact DESC, key"""


def _deal_rank(db: Session) -> tuple:
    """(ранг каждой стадии, ранг «Итоговой сверки», стадии «сделка вышла из воронки») — порядок движения, как у
    `sales.catalog`: (этап, стадия).

    Одного `sort_order` мало: у «Согласования ДС» он 1 внутри своего этапа, а у «Итоговой сверки» — 3 своего, и
    сравнение напрямую ставило ДО раньше сверки.

    Терминальные стадии в ранг не входят (у них нет движения), но сделку они закрывают: «Сделка сорвалась» и «Сделка
    не случилась» — это отсутствие работы, а «Архив успешных» — сделка позади сверки. Иначе размещение такой сделки
    ждало бы «Завершить» вечно: кнопки на терминальной стадии нет (декабрь, GW3K5F — 14 строк)."""
    cached = db.info.get("recon_rank")
    if cached:
        return cached
    rows = db.execute(text("""
        SELECT s.id FROM sales_stages s JOIN sales_stage_phases p ON p.id = s.phase_id
         WHERE NOT s.is_terminal ORDER BY p.sort_order, s.sort_order, s.id""")).all()
    ranks = {r[0]: i for i, r in enumerate(rows)}
    recon = db.execute(text("SELECT id FROM sales_stages WHERE name = :n"), {"n": SS.RECON}).scalar()
    closed = set(db.execute(text("SELECT id FROM sales_stages WHERE is_terminal")).scalars())
    db.info["recon_rank"] = (ranks, ranks.get(recon, 10 ** 6), closed)
    return db.info["recon_rank"]


def _placements(db: Session, period: str, publisher_id: Optional[int] = None) -> List[dict]:
    rows = db.execute(text(_MONTH_SQL), {"p": period, "refused": REFUSED, "pub": publisher_id,
                                         "full": FULL, "prio": PRIO}).mappings().all()
    ranks, recon_rank, closed = _deal_rank(db)
    out = []
    for r in rows:
        # Чем размещение закрывается (ADR 004): трафик и приоритезация — своим статусом витрины, контур аккаунта и
        # прочие не-трафиковые услуги — только движением сделки. Даты в витрине закрывают их всех, поэтому статус
        # «завершён» у не-трафикового размещения сам по себе ничего не значит.
        traffic = (r["flow"] or FULL) == FULL
        out.append({**dict(r), "placement_id": r["key"], "traffic": traffic,
                    "explicit": traffic or r["kind"] == PRIO,
                    # сделка закрыта: прошла «Итоговую сверку» или вышла из воронки (терминальная стадия)
                    "deal_finished": r["stage_id"] in closed or ranks.get(r["stage_id"], -1) >= recon_rank})
    return out


def _explicit_close(p: dict) -> bool:
    """Закрывается ли размещение своим статусом (ход контура), а не календарём. Старые вызовы без флага — по-старому."""
    if "explicit" in p:
        return bool(p["explicit"])
    return (p.get("flow") or FULL) == FULL or p.get("kind") == PRIO


def _done(p: dict) -> bool:
    """Размещение окончено: отказ (с показами платим), сделка прошла «Итоговую сверку» или свой статус закрытия."""
    return (p.get("status") == REFUSED or bool(p.get("deal_finished"))
            or (_explicit_close(p) and p.get("status") == DONE_STATUS))


def _open_reason(p: dict) -> str:
    """Почему размещение не окончено — для счётчика «не окончены: N · …» (владелец 04.12.2026)."""
    if not _explicit_close(p) and p.get("status") == DONE_STATUS:
        return "ждёт «Завершить»"
    return p.get("status") or "—"


def _requests(db: Session, period: str) -> Dict[int, dict]:
    rows = db.execute(text("""
        SELECT r.id, r.publisher_id, r.asked_at, r.due_at, r.verdict, r.decided_at, r.decided_by, r.sent_by,
               rc.our_volume, rc.their_volume, rc.agreed_volume, rc.cpm AS agreed_cpm,
               (SELECT m.side FROM publisher_request_message m WHERE m.request_id = r.id AND m.side <> 'система'
                 ORDER BY m.id DESC LIMIT 1) AS last_side,
               (SELECT count(*) FROM publisher_request_message m
                 WHERE m.request_id = r.id AND m.side <> 'система') AS messages,
               (SELECT count(*) FROM publisher_request_message m WHERE m.request_id = r.id AND m.side = 'площадка'
                   AND m.created_at > COALESCE(r.our_seen_at, '-infinity'::timestamp)) AS unread,
               ARRAY(SELECT 't' || l.target_id FROM publisher_recon_line l WHERE l.request_id = r.id
                     UNION ALL
                     SELECT 'p' || l.prio_placement_id FROM publisher_recon_prio_line l WHERE l.request_id = r.id) AS line_targets,
               pb.domain AS site, pb.cpm_contract AS cpm
          FROM publisher_request r LEFT JOIN publisher_recon rc ON rc.request_id = r.id
          JOIN sales_publishers pb ON pb.id = r.publisher_id
         WHERE r.kind = 'сверка' AND r.period = :p"""), {"p": period}).mappings().all()
    return {r["publisher_id"]: dict(r) for r in rows}


def _amount(shows, cpm) -> Optional[float]:
    return round(shows * float(cpm) / 1000, 2) if shows is not None and cpm else None


def month_rows(db: Session, period: str, today: Optional[date] = None) -> List[dict]:
    """Строки экрана менеджера за месяц: площадка × месяц, наши и площадки показы, статус, переписка."""
    return assemble(period, _placements(db, period), _requests(db, period), today or date.today())


def assemble(period: str, placements: List[dict], reqs: Dict[int, dict], today: date) -> List[dict]:
    """Сборка строк из размещений месяца и сверок. Чистая функция — сценарии проверяются таблицей случаев.

    Правила (26.10.2026, дополнено 04.12.2026 — ADR 004):
      · размещение окончено — «завершён»; «отказ» с показами тоже окончено (открутила до отказа — платим);
      · сверка, у площадки которой за месяц не осталось размещений (сделку перенесли, удалили), не исчезает:
        строка остаётся со статусом по переписке и пометкой `orphan`;
      · согласованная сверка, у которой после итога поменялся наш факт или состав размещений, помечается
        `changed`: итог без возврата, но менеджер должен это видеть.
      · размещение окончено и тогда, когда его сделка уже прошла «Итоговую сверку» (владелец 04.12.2026: «блок
        сверки должен быть недоступен, пока кампании не отжали „Завершить“»);
      · **дата закрывает только трафик** (и приоритезацию — своим ходом): витрина ставит «завершён» по окончании
        периода всем, включая контур аккаунта, поэтому у не-трафиковых размещений статус витрины сам по себе не
        считается закрытием — иначе сверку отправили бы до кнопки."""
    by_pub: Dict[int, dict] = {}
    for p in placements:
        a = by_pub.setdefault(p["publisher_id"], {"site": p["site"], "total": 0, "done": 0, "fact": 0,
                                                  "cpm": p["cpm"], "targets": [], "open": {}})
        done = _done(p)
        a["total"] += 1
        a["done"] += done
        # «Одна висит непонятно» (владелец 04.12.2026): называем, сколько размещений не окончено и почему — статусом
        # витрины (в размещении / пауза / ждёт старта) или «ждёт „Завершить“» у не-трафиковых услуг.
        if not done:
            reason = _open_reason(p)
            a["open"][reason] = a["open"].get(reason, 0) + 1
        a["fact"] += int(p["fact"] or 0)
        a["targets"].append(p["placement_id"])
    for pid, req in reqs.items():
        by_pub.setdefault(pid, {"site": req.get("site"), "total": 0, "done": 0, "fact": 0, "cpm": req.get("cpm"),
                                "targets": [], "orphan": True})
    out = []
    for pid, a in by_pub.items():
        req = reqs.get(pid)
        st, late = status_of(a["total"], a["done"], req, today)
        agreed = st == DONE
        ours = int(req["our_volume"]) if agreed and req.get("our_volume") is not None else a["fact"]
        cpm = req["agreed_cpm"] if agreed and req.get("agreed_cpm") is not None else a["cpm"]
        theirs = req.get("their_volume") if req else None
        changed = bool(agreed and (a["fact"] != ours
                                   or sorted(a["targets"]) != sorted(req.get("line_targets") or [])))
        out.append({
            "publisher_id": pid, "site": a["site"], "period": period,
            "total": a["total"], "done": a["done"], "ours": ours, "theirs": theirs,
            "open_status": a.get("open") or {},
            "delta": (theirs - ours) if theirs is not None else None,
            "agreed": req["agreed_volume"] if agreed else None,
            "cpm": float(cpm) if cpm else None,
            # После итога — деньги от согласованной цифры, как в «Сводной» (ревью 26.10.2026)
            "amount": _amount(req["agreed_volume"] if agreed and req.get("agreed_volume") is not None else ours, cpm),
            "status": st, "late": late, "due_at": req["due_at"].isoformat() if req and req.get("due_at") else None,
            "messages": int(req.get("messages") or 0) if req else 0, "new": bool(req and req.get("unread")),
            "request_id": req["id"] if req else None,
            "decided_at": req["decided_at"].isoformat() if req and req.get("decided_at") else None,
            "decided_by": req.get("decided_by") if req else None,
            "orphan": bool(a.get("orphan")),
            # после итога: что сейчас — для пометки «изменилось после согласования»
            "changed": changed, "fact_now": a["fact"],
        })
    out.sort(key=lambda r: (ORDER["late" if r["late"] else r["status"]], -(r["amount"] or 0), r["site"] or ""))
    return out


def months_between(start: str, end: str) -> List[str]:
    y, m = map(int, start.split("-"))
    out = []
    while f"{y:04d}-{m:02d}" <= end:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def unagreed_before(db: Session, period: str, today: Optional[date] = None) -> List[dict]:
    """Прошлые месяцы (с октября 2026) с несогласованными сверками — для жёлтой строки на текущем месяце."""
    out = []
    prev = [m for m in months_between(START, period) if m < period]
    for m in prev:
        n = sum(1 for r in month_rows(db, m, today) if r["status"] != DONE)
        if n:
            out.append({"period": m, "count": n})
    return out


def last_period(db: Session) -> Optional[str]:
    """Последний месяц, за который сверку уже отправляли площадкам, — с него открывается вкладка «Сверки»
    (владелец 05.11.2026): в начале месяца текущий пуст, а работа идёт по прошлому. Нет ни одной — None."""
    return db.execute(text("SELECT max(period) FROM publisher_request WHERE kind = 'сверка' AND period ~ '^[0-9]{4}-[0-9]{2}$'")).scalar()


def board(db: Session, period: str, today: Optional[date] = None) -> dict:
    today = today or date.today()
    return {"period": period, "start": START, "active": period >= START,
            "rows": month_rows(db, period, today) if period >= START else [],
            "past": unagreed_before(db, period, today)}


def detail(db: Session, publisher_id: int, period: str, today: Optional[date] = None) -> Optional[dict]:
    """Модалка: строка площадки, кампании месяца, переписка с вложениями."""
    row = next((r for r in month_rows(db, period, today) if r["publisher_id"] == publisher_id), None)
    if row is None:
        return None
    return {"row": row, "campaigns": campaigns(db, _placements(db, period, publisher_id)),
            "thread": thread(db, row["request_id"]) if row["request_id"] else []}


def recon_state(placement_done, on_recon, confirmed_at, sent_at) -> tuple:
    """Состояние строки кампании в модалке сверки: что с этой сделкой делать дальше.

    «ждём» владельцу ничего не говорило (04.12.2026: «непонятно чего ждём»), поэтому ступени названы делом:
    «идёт» — размещение ещё крутится; «окончена» — размещение закончилось, а сделка ещё не на «Итоговой сверке»
    (закрыть РК — ход трафика); «сверка» — сделка на сверке, итог не подтверждён (ход аккаунта); «ок» — сверка
    подтверждена или уже ушла в ДО (можно отправлять к закрытию / уже закрыта).
    Факты те же, что у `master_deal.service.deal_status`: `sent_at` — «Отправить в ДО», `confirmed_at` — сверка."""
    if sent_at:
        return "ок", "в ДО"
    if confirmed_at:
        return "ок", "сверка готова — можно отправлять в ДО"
    if on_recon:
        return "сверка", "сверка идёт: итог не подтверждён"
    if placement_done:
        return "окончена", "РК окончена, сверки ещё нет"
    return "идёт", "РК идёт"


def _deal_recon(db: Session, deal_ids: List[int]) -> Dict[int, dict]:
    """Код РК и состояние сверки по сделкам — один запрос на всю таблицу кампаний."""
    ids = [i for i in dict.fromkeys(deal_ids) if i]
    if not ids:
        return {}
    rows = db.execute(text("""
        SELECT d.id, d.code, r.sent_at, r.confirmed_at, (s.name = :recon) AS on_recon
          FROM sales_deals d
          LEFT JOIN sales_stages s ON s.id = d.our_stage_id
          LEFT JOIN final_recon_deals r ON r.deal_id = d.id
         WHERE d.id = ANY(:ids)"""), {"ids": ids, "recon": SS.RECON}).mappings().all()
    return {r["id"]: {"deal_code": r["code"], "sent_at": r["sent_at"], "confirmed_at": r["confirmed_at"],
                      "on_recon": r["on_recon"]} for r in rows}


def campaigns(db: Session, places: List[dict]) -> List[dict]:
    """Кампании месяца для модалки и выгрузки — одна сборка на оба места.

    `deal_code` / `recon` (04.12.2026, владелец: «id РК и статус, чтобы видеть, какие сделки ещё не собрались»)
    — только для нашего экрана: кабинет читает `pub.campaign_v1`, а не эту сборку."""
    colors = _service_colors(db, [p["deal_id"] for p in places if p.get("deal_id")])
    recon = _deal_recon(db, [p["deal_id"] for p in places])

    out = []
    for p in places:
        info = recon.get(p.get("deal_id")) or {}
        finished = _done(p)
        state, label = recon_state(finished, info.get("on_recon"), info.get("confirmed_at"), info.get("sent_at"))
        # Не-трафиковое размещение витрина закрывает датой, но месяц ещё ждёт «Завершить» (ADR 004): подпись должна
        # говори́ть о ходе, а не «РК идёт».
        if not finished and not _explicit_close(p) and p.get("status") == DONE_STATUS:
            state, label = "окончена", "РК окончена — ждёт «Завершить», чтобы открыть сверку"
        out.append({**{k: p[k] for k in ("placement_id", "kind", "brand", "service", "surface", "erid", "status")},
                    "deal_id": p.get("deal_id"), "deal_code": info.get("deal_code"),
                    "recon": state, "recon_label": label, "open": not finished,
                    "service_color": colors.get(p.get("deal_id")),
                    "date_from": p["date_from"].isoformat() if p["date_from"] else None,
                    "date_to": p["date_to"].isoformat() if p["date_to"] else None,
                    "plan": int(p["plan"] or 0), "fact": int(p["fact"] or 0),
                    "amount": _amount(int(p["fact"] or 0), p["cpm"])})
    return out


def _service_colors(db: Session, deal_ids: List[int]) -> Dict[int, Optional[str]]:
    """Цвет услуги сделки из справочника услуг — маркер в таблице кампаний (дизайн 26.10); по сделке — и для РК,
    и для приоритезации."""
    if not deal_ids:
        return {}
    return {r[0]: r[1] for r in db.execute(text("""
        SELECT d.id, s.color FROM sales_deals d
          LEFT JOIN sales_services s ON s.id = COALESCE(d.service_id, (SELECT x.id FROM sales_services x WHERE x.name = d.product))
         WHERE d.id = ANY(:ids)"""), {"ids": list(set(deal_ids))})}


def thread(db: Session, request_id: int) -> List[dict]:
    msgs = db.execute(text("""
        SELECT id, side, author_name, body, volume, created_at FROM publisher_request_message
         WHERE request_id = :r ORDER BY id"""), {"r": request_id}).mappings().all()
    files: Dict[int, list] = {}
    for f in db.execute(text("""
            SELECT f.id, f.message_id, f.original_name, f.size_bytes FROM publisher_request_file f
              JOIN publisher_request_message m ON m.id = f.message_id WHERE m.request_id = :r ORDER BY f.id"""),
            {"r": request_id}).mappings().all():
        files.setdefault(f["message_id"], []).append({"id": f["id"], "name": f["original_name"],
                                                       "size_bytes": f["size_bytes"]})
    # Момент в UTC: экран переводит в Москву сам (`lib/dates`), двойной перевод сдвинул бы на 3 часа.
    return [{**dict(m), "created_at": m["created_at"].isoformat(), "files": files.get(m["id"], [])} for m in msgs]


def summary(db: Session, year: int, today: Optional[date] = None) -> dict:
    """Сводная: площадки × месяцы года; значение — итог сверки, до согласования — наши данные (дизайн 26.10)."""
    today = today or date.today()
    cur = today.strftime("%Y-%m")
    months = [f"{year:04d}-{m:02d}" for m in range(1, 13) if f"{year:04d}-{m:02d}" <= cur]
    pubs: Dict[int, dict] = {}
    for m in months:
        if m >= START:
            rows = month_rows(db, m, today)
        else:
            rows = [{"publisher_id": pid, "site": a["site"], "ours": a["fact"], "agreed": None, "theirs": None,
                     "cpm": a["cpm"], "status": None, "total": a["total"]}
                    for pid, a in _plain_month(db, m).items()]
        for r in rows:
            p = pubs.setdefault(r["publisher_id"], {"publisher_id": r["publisher_id"], "site": r["site"], "cells": {}})
            value = r["agreed"] if r.get("agreed") is not None else r["ours"]
            p["cells"][m] = {"shows": value, "amount": _amount(value, r["cpm"]), "status": r["status"],
                             "ours": r["ours"], "theirs": r.get("theirs"), "total": r.get("total"),
                             "no_cpm": not r["cpm"]}
    # Пустые месяцы в начале года не рисуем: размещения в системе есть не с января (на проде — с конца лета).
    used = [m for m in months if any(m in p["cells"] for p in pubs.values())]
    months = months[months.index(used[0]):] if used else []
    return {"year": year, "months": months, "start": START,
            "rows": sorted(pubs.values(), key=lambda p: -sum((c["amount"] or 0) for c in p["cells"].values()))}


def _plain_month(db: Session, period: str) -> Dict[int, dict]:
    out: Dict[int, dict] = {}
    for p in _placements(db, period):
        a = out.setdefault(p["publisher_id"], {"site": p["site"], "fact": 0, "cpm": p["cpm"], "total": 0})
        a["fact"] += int(p["fact"] or 0)
        a["total"] += 1
    return out


def target_facts(db: Session, publisher_id: int, period: str) -> Dict[str, int]:
    """Наш факт по строкам площадки за месяц (ключ «t<id>» / «p<id>») — основа разнесения итога."""
    return {p["placement_id"]: int(p["fact"] or 0) for p in _placements(db, period, publisher_id)}
