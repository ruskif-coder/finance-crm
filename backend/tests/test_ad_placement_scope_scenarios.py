# -*- coding: utf-8 -*-
"""Сценарии правила «площадка РК = адресованная» (владелец 01.12.2026) — на живой базе, в транзакции.

Каждый сценарий заводит ВРЕМЕННУЮ цель той же сделки и уже существующую площадку, проверяет
`deal_publishers` и в конце всё откатывает: база остаётся как была (commit не вызывается).

Что проверяем:
  1. пара (креатив × площадка) без сета                → площадка в РК
  2. сет без пары (адресовали, ещё не отправили)       → площадка в РК
  3. пара и сет сразу                                  → площадка в РК
  4. ни пары, ни сета (авто-подстановка «все услуги»)  → площадки НЕТ
  5. пара есть, но площадка в архиве                   → площадки НЕТ (архив не крутим)
  6. пара отозвана (withdrawn)                          → площадка в РК: след адресования остался
     (решение осознанное: отзыв не переписывает историю заявки; если владелец захочет иначе —
     это отдельное правило, и прибор его зафиксирует)
"""
import pytest
from sqlalchemy import text

import app.launch_prep.models  # noqa: F401
import app.models  # noqa: F401
from app.ad import build
from app.database import SessionLocal


@pytest.fixture
def ctx():
    """Сделка со целями и сетом, свободная площадка под временную цель. Всё откатывается."""
    db = SessionLocal()
    deal_id, service_id, surface = db.execute(text("""
        SELECT t.deal_id, t.service_id, t.surface_kind
          FROM launch_prep_target t
          JOIN launch_prep_creative_set cs ON cs.deal_id = t.deal_id
         GROUP BY t.deal_id, t.service_id, t.surface_kind
         ORDER BY count(*) DESC LIMIT 1""")).first()
    set_id = db.execute(text("SELECT min(id) FROM launch_prep_creative_set WHERE deal_id = :d"),
                        {"d": deal_id}).scalar()
    # площадки, которых у этой сделки ещё нет, — иначе ассерт читал бы чужую цель
    pubs = [r[0] for r in db.execute(text("""
        SELECT p.id FROM sales_publishers p
         WHERE p.status <> :arch
           AND NOT EXISTS (SELECT 1 FROM launch_prep_target t
                            WHERE t.deal_id = :d AND t.publisher_id = p.id)
         ORDER BY p.id LIMIT 6"""), {"d": deal_id, "arch": build.PUBLISHER_ARCHIVE_STATUS}).all()]
    assert len(pubs) >= 4, "нет свободных площадок для временных целей"
    try:
        yield db, deal_id, service_id, surface, set_id, pubs
    finally:
        db.rollback()
        db.close()


def _target(db, deal_id, service_id, surface, pub):
    tid = db.execute(text("""
        INSERT INTO launch_prep_target (deal_id, publisher_id, service_id, surface_kind, state)
        VALUES (:d, :p, :s, :sf, 'согласование') RETURNING id"""),
        {"d": deal_id, "p": pub, "s": service_id, "sf": surface}).scalar()
    return tid


def _now(db):
    return db.execute(text("SELECT now()")).scalar()


def _pair(db, set_id, target_id, withdrawn=False):
    db.execute(text("""
        INSERT INTO launch_prep_pair (set_id, target_id, code, sent_at, withdrawn_at)
        VALUES (:s, :t, 'TEST-SCENARIO', now(), :w)"""),
        {"s": set_id, "t": target_id, "w": _now(db) if withdrawn else None})


def _in_set(db, set_id, target_id):
    nid = db.execute(text("SELECT coalesce(max(id), 0) + 1 FROM launch_prep_set_target")).scalar()
    db.execute(text("INSERT INTO launch_prep_set_target (id, set_id, target_id) VALUES (:i, :s, :t)"),
               {"i": nid, "s": set_id, "t": target_id})


def test_pair_only_is_in_scope(ctx):
    db, deal_id, service_id, surface, set_id, pubs = ctx
    tid = _target(db, deal_id, service_id, surface, pubs[0])
    _pair(db, set_id, tid)
    db.flush()
    assert pubs[0] in build.deal_publishers(db, deal_id), "адресовали парой — площадка обязана быть в РК"


def test_set_membership_without_pair_is_in_scope(ctx):
    db, deal_id, service_id, surface, set_id, pubs = ctx
    tid = _target(db, deal_id, service_id, surface, pubs[1])
    _in_set(db, set_id, tid)
    db.flush()
    assert pubs[1] in build.deal_publishers(db, deal_id), "адресовали сетом, отправка позже — площадка в РК"


def test_pair_and_set_is_in_scope(ctx):
    db, deal_id, service_id, surface, set_id, pubs = ctx
    tid = _target(db, deal_id, service_id, surface, pubs[2])
    _pair(db, set_id, tid)
    _in_set(db, set_id, tid)
    db.flush()
    assert pubs[2] in build.deal_publishers(db, deal_id)


def test_untouched_auto_target_is_out(ctx):
    db, deal_id, service_id, surface, set_id, pubs = ctx
    _target(db, deal_id, service_id, surface, pubs[3])      # авто-подстановка: цель есть, адресования нет
    db.flush()
    assert pubs[3] not in build.deal_publishers(db, deal_id), "цель без адресования — не площадка РК"


def test_archived_publisher_is_out_even_with_pair(ctx):
    db, deal_id, service_id, surface, set_id, pubs = ctx
    pub = pubs[0]
    db.execute(text("UPDATE sales_publishers SET status = :arch WHERE id = :p"),
               {"arch": build.PUBLISHER_ARCHIVE_STATUS, "p": pub})
    tid = _target(db, deal_id, service_id, surface, pub)
    _pair(db, set_id, tid)
    db.flush()
    assert pub not in build.deal_publishers(db, deal_id), "архивная площадка не крутится, даже если была заявка"


def test_withdrawn_pair_still_counts(ctx):
    """Отзыв заявки не делает вид, что её не было: след адресования остаётся (см. докстринг модуля)."""
    db, deal_id, service_id, surface, set_id, pubs = ctx
    tid = _target(db, deal_id, service_id, surface, pubs[1])
    _pair(db, set_id, tid, withdrawn=True)
    db.flush()
    assert pubs[1] in build.deal_publishers(db, deal_id)
