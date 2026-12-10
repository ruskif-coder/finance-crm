# -*- coding: utf-8 -*-
"""Счётчик «Закрывающих документов» в меню: заявки на документы + пакеты «Требует внимания».

Сломает: счётчик посчитан своим правилом, а не тем, что показывает экран, — бухгалтер видит в меню «3», а во вкладке 2
(архивные пакеты, вернувшиеся аккаунту или уже внесённые комплекты попали в число)."""
import uuid

from sqlalchemy import text

import app.model_registry  # noqa: F401
from app.database import SessionLocal
from app.onec_desk import board as B
from app.onec_desk.service import DONE, OPEN
from app.routers import onec_desk as R


def _shown(s) -> int:
    return sum(1 for r in B.board(s)["requests"] if r["status"] == "wait")


def test_menu_count_equals_wait_tab_of_the_board():
    """Внесённый комплект стенда на время транзакции снова «ждёт» — без этого на пустой очереди сравнивались бы два нуля."""
    s = SessionLocal()
    try:
        kid = s.execute(text("SELECT id FROM master_deal_upds WHERE onec_state = :d ORDER BY id LIMIT 1"), {"d": DONE}).scalar()
        if kid is not None:
            s.execute(text("UPDATE master_deal_upds SET onec_state = NULL WHERE id = :k"), {"k": kid})
            s.execute(text("UPDATE master_deals SET status = :o WHERE id = (SELECT master_deal_id FROM master_deal_upds WHERE id = :k)"),
                      {"o": sorted(OPEN)[0], "k": kid})
            s.flush()
            assert _shown(s) >= 1
        assert R.desk_count(db=s, user=None) == {"waiting": _shown(s) + B.attention_count(s)}
        assert len(B.board(s)["attention"]) == B.attention_count(s)
    finally:
        s.rollback()
        s.close()


def test_deleted_message_does_not_keep_a_package_in_attention():
    """Старый аннулированный документ из удалённого сообщения не должен держать
    пакет в «Требует внимания» после перевыпуска (M-0052: ДС 9, Aктикс)."""
    s = SessionLocal()
    try:
        before = B.attention_ids(s)
        kit = s.execute(text("""
            SELECT k.id, k.master_deal_id
              FROM master_deal_upds k
              JOIN master_deals m ON m.id = k.master_deal_id
             WHERE k.onec_state = :d AND m.status = ANY(:open)
             ORDER BY k.id DESC
        """), {"d": DONE, "open": list(OPEN)}).all()
        pair = next((k for k in kit if k.master_deal_id not in before), None)
        if pair is None:
            return
        mid = s.execute(text("""
            INSERT INTO edo_messages (master_deal_id, kind, message_id, state)
            VALUES (:m, 'пакет', :mid, 'удалён') RETURNING id
        """), {"m": pair.master_deal_id, "mid": f"test-deleted-{uuid.uuid4().hex}"}).scalar()
        s.execute(text("""
            INSERT INTO edo_documents (message_id, kind, upd_id, state, annul_initiator)
            VALUES (:mid, 'УПД', :k, 'аннулирован', 'контрагент')
        """), {"mid": mid, "k": pair.id})
        s.flush()
        assert pair.master_deal_id not in B.attention_ids(s)
    finally:
        s.rollback()
        s.close()
