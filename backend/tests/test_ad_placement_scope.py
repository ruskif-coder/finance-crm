# -*- coding: utf-8 -*-
"""Площадки РК = только те, кому креатив РЕАЛЬНО адресован (владелец 01.12.2026).

Повод — USMH8U (ноябрь 2026): в сборке было 19 целей (авто-подстановка «все площадки услуги»),
адресованы две, а в кабинете трафика и в удержании долей висели все 19. Признак адресования —
цель в сете креатива (`launch_prep_set_target`) или пара `креатив ↔ площадка` (`launch_prep_pair`).

Приборы идут по живой базе, а не по выдуманным данным: первый ищет цели БЕЗ адресования и требует,
чтобы их площадок не было в `deal_publishers`; второй — что адресованные не пропали. На старом коде
первый падает на реальных сделках (USMH8U и ещё семи).
"""
from datetime import date

from sqlalchemy import text

import app.launch_prep.models  # noqa: F401
import app.models  # noqa: F401
from app.ad import build
from app.database import SessionLocal

UNADDRESSED_SQL = """
    SELECT t.deal_id, t.publisher_id
      FROM launch_prep_target t
     WHERE NOT EXISTS (SELECT 1 FROM launch_prep_set_target st WHERE st.target_id = t.id)
       AND NOT EXISTS (SELECT 1 FROM launch_prep_pair pr WHERE pr.target_id = t.id)
"""

ADDRESSED_SQL = """
    SELECT DISTINCT t.deal_id, t.publisher_id
      FROM launch_prep_target t
      JOIN sales_publishers p ON p.id = t.publisher_id
     WHERE p.status <> :arch
       AND (EXISTS (SELECT 1 FROM launch_prep_set_target st WHERE st.target_id = t.id)
            OR EXISTS (SELECT 1 FROM launch_prep_pair pr WHERE pr.target_id = t.id))
"""


def _prio_publishers(db, deal_id: int) -> set:
    return {r[0] for r in db.execute(text(
        "SELECT pp.publisher_id FROM prio_placements pp JOIN prio_requests r ON r.id = pp.request_id "
        "WHERE r.deal_id = :d AND pp.status <> 'отказ'"), {"d": deal_id}).all()}


def test_unaddressed_target_never_becomes_campaign_placement():
    """Цель без сета и без пары не даёт площадки в РК — иначе пустышки держат долю плана 5 дней."""
    db = SessionLocal()
    try:
        rows = db.execute(text(UNADDRESSED_SQL)).all()
        assert rows, ("в базе нет ни одной неадресованной цели — прибор проверяет пустоту; "
                      "если авто-подстановку убрали совсем, прибор надо переписать")
        cache = {}
        bad = []
        for deal_id, pub_id in rows:
            if deal_id not in cache:
                cache[deal_id] = build.deal_publishers(db, deal_id)
            if pub_id in cache[deal_id] and pub_id not in _prio_publishers(db, deal_id):
                bad.append((deal_id, pub_id))
        assert not bad, ("не адресованы ни одному креативу, но попали в площадки РК: "
                         + ", ".join(f"сделка {d}/площадка {p}" for d, p in bad[:10]))
    finally:
        db.close()


def test_past_month_is_never_cleaned():
    """«Октябрь не трогаем»: пустышки убираются только в текущем и будущих месяцах.

    Синк идёт по всем РК (`sync_all`), и без отсечки первый же ночной прогон вычистил бы
    пустышки в закрытых месяцах — а по ним уже считали доли и сводили факт.
    """
    today = date(2026, 12, 1)
    assert build.cleanup_allowed(date(2026, 12, 1), today) is True
    assert build.cleanup_allowed(date(2027, 1, 1), today) is True
    assert build.cleanup_allowed(date(2026, 11, 1), today) is False
    assert build.cleanup_allowed(date(2026, 10, 1), today) is False
    assert build.cleanup_allowed(date(2026, 9, 1), today) is False
    assert build.cleanup_allowed(None, today) is True      # месяц не заведён — не история


def test_addressed_target_stays_in_scope():
    """Обратная сторона: адресованная площадка остаётся — правило не вычищает работающие."""
    db = SessionLocal()
    try:
        rows = db.execute(text(ADDRESSED_SQL), {"arch": build.PUBLISHER_ARCHIVE_STATUS}).all()
        assert rows, "в базе нет адресованных целей — прибор проверяет пустоту"
        cache, lost = {}, []
        for deal_id, pub_id in rows:
            if deal_id not in cache:
                cache[deal_id] = build.deal_publishers(db, deal_id)
            if pub_id not in cache[deal_id] and pub_id not in _prio_publishers(db, deal_id):
                lost.append((deal_id, pub_id))
        assert not lost, ("адресованы, но выпали из площадок РК: "
                          + ", ".join(f"сделка {d}/площадка {p}" for d, p in lost[:10]))
    finally:
        db.close()
