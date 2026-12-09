# -*- coding: utf-8 -*-
"""Сборка конверта ЭДО (шаг 3, локально): что уйдёт, кому и почему нельзя — без Диадока и без записи."""
import pytest
from sqlalchemy import text

from app.database import SessionLocal
from app.edo import service as EDO
from app.edo import state as ES


def test_state_mapping_is_explicit():
    assert ES.document_state("signed_by_receiver") == ES.DOC_SIGNED
    assert ES.document_state("rejected") == ES.DOC_REJECTED
    assert ES.document_state("revoked") == ES.DOC_ANNULLED
    assert ES.document_state("какой-то новый факт") == ES.DOC_IN_MESSAGE   # не выдумываем состояние


@pytest.fixture(scope="module")
def package():
    db = SessionLocal()
    try:
        row = db.execute(text("""
            SELECT m.code FROM master_deals m
             WHERE EXISTS (SELECT 1 FROM master_deal_upds k WHERE k.master_deal_id = m.id)
               AND EXISTS (SELECT 1 FROM sales_annexes a WHERE a.master_deal_id = m.id AND a.no IS NOT NULL)
               -- ДС уже ушёл отдельным конвертом — закрывающий его не дублирует; нужен пакет с неотправленным ДС.
               AND EXISTS (SELECT 1 FROM sales_annexes a WHERE a.master_deal_id = m.id AND a.no IS NOT NULL
                            AND coalesce(a.sign_state, '') NOT IN ('выставлен', 'подписан'))
             ORDER BY m.id DESC LIMIT 1""")).scalar()
        if not row:
            pytest.skip("на стенде нет пакета с ДС и комплектами")
        from app.master_deal.models import MasterDeal
        yield db.get(MasterDeal, db.execute(text("SELECT id FROM master_deals WHERE code = :c"),
                                            {"c": row}).scalar())
    finally:
        db.close()


def test_envelope_has_ds_and_kit_and_recipient(package):
    db = SessionLocal()
    try:
        env = EDO.envelope(db, package)
    finally:
        db.close()
    assert env["package"] == package.code
    assert env["kind"] in (ES.KIND_PACKAGE, ES.KIND_START)
    assert env["recipient"].get("id"), "получатель — контрагент договора"
    kinds = {d["kind"] for d in env["docs"]}
    assert ES.DOC_DS in kinds
    if not any("нет XML УПД" in e for e in env["errors"]):   # на стенде файлов 1С может не быть
        assert ES.DOC_UPD in kinds
    if not any("XML УПД" in e for e in env["errors"]):     # на стенде файлы 1С могут отсутствовать на диске
        assert ES.DOC_INVOICE in kinds
    assert isinstance(env["ready"], bool) and isinstance(env["errors"], list)


def test_manifest_is_a_short_projection(package):
    db = SessionLocal()
    try:
        man = EDO.manifest(db, package)
    finally:
        db.close()
    assert man["package"] == package.code
    assert set(man["labels"]) and len(man["kinds"]) == len(man["labels"])
