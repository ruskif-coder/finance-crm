# -*- coding: utf-8 -*-
"""ЭДО, этап 1: схема и права (04.12.2026, план `docs/ПЛАН_ЭДО_этап1.md`, версия 3).

Проверяем то, на чём стоит остальной код: шесть таблиц, их ключевые колонки, уникальность активного черновика
и права из `SECTIONS`. Данные ролей не проверяем: доступ могли осознанно отозвать, и тест не должен этому мешать.
"""
from sqlalchemy import text

from app.permissions import SECTIONS

TABLES = {
    "edo_messages": {"master_deal_id", "kind", "message_id", "state", "created_by", "sent_at"},
    "edo_documents": {"message_id", "kind", "annex_id", "upd_id", "content_hash", "markup", "state", "reject_reason",
                      "reject_at", "reject_signer", "annul_state", "source"},
    "edo_events": {"event_id", "type", "message_id", "document_id", "payload"},
    "edo_sync_state": {"box_id", "after_index_key", "last_run_at", "last_error", "pages"},
    "edo_requests": {"kind", "master_deal_id", "message_id", "document_id", "reason", "state", "closed_at"},
    "edo_attachments": {"master_deal_id", "kind", "filename", "path", "message_id", "state"},
}


def _columns(db, table):
    return {r[0] for r in db.execute(text(
        "SELECT column_name FROM information_schema.columns WHERE table_name = :t"), {"t": table})}


def _indexes(db, table):
    return {r[0] for r in db.execute(text(
        "SELECT indexname FROM pg_indexes WHERE tablename = :t"), {"t": table})}


def test_six_edo_tables_and_their_columns(db):
    for table, cols in TABLES.items():
        assert cols <= _columns(db, table), f"{table}: нет колонок {cols - _columns(db, table)}"


def test_only_one_live_draft_per_package(db):
    """Два черновика на пакет — два разных конверта в Диадоке; индекс держит один."""
    assert "ux_edo_messages_draft" in _indexes(db, "edo_messages")


def test_one_document_of_each_kind_in_a_message(db):
    """ДС — один на конверт; у комплекта — одна УПД и один счёт; повтор ловится индексом."""
    idx = _indexes(db, "edo_documents")
    assert "ux_edo_documents_message_annex" in idx
    assert "ux_edo_documents_message_upd_kind" in idx


def test_document_has_exactly_one_owner(db):
    """Колонки ДС и комплекта взаимоисключающие — иначе документ «висит» на двух владельцах."""
    row = db.execute(text("""
        SELECT pg_get_constraintdef(oid) FROM pg_constraint
         WHERE conname = 'edo_documents_owner_chk'""")).scalar()
    assert row and "annex_id" in row and "upd_id" in row


def test_edo_permissions_are_in_sections():
    keys = {s["key"] for s in SECTIONS}
    assert {"master_deals_sign", "edo_requests"} <= keys
    by_key = {s["key"]: s for s in SECTIONS}
    assert by_key["master_deals_sign"]["group"] == "Финансы"
    assert by_key["edo_requests"]["group"] == "Финансы"
    assert set(by_key["master_deals_sign"]["actions"]) == {"view", "edit"}
    assert set(by_key["edo_requests"]["actions"]) == {"view", "edit"}
