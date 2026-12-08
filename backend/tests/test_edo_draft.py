# -*- coding: utf-8 -*-
"""Локальный черновик конверта ЭДО: идемпотентность и удаление, без сети."""
import pytest
from sqlalchemy import text

from app.database import SessionLocal
from app.edo import service as EDO
from app.master_deal.models import MasterDeal


@pytest.fixture
def package():
    db = SessionLocal()
    try:
        m = db.query(MasterDeal).filter_by(code="M-0067").first()
        if m is None:
            pytest.skip("на стенде нет M-0067")
        yield db, m
    finally:
        db.close()


def test_draft_is_idempotent_and_discardable(package, monkeypatch):
    db, m = package
    annex_id = db.execute(text("SELECT id FROM sales_annexes WHERE master_deal_id = :m AND no IS NOT NULL LIMIT 1"),
                          {"m": m.id}).scalar()
    if not annex_id:
        pytest.skip("у пакета нет подтверждённого ДС")
    content = {"h": "h"}
    markup = {"document_type": "Приложение к договору", "number": "17", "date": "2026-10-01"}
    monkeypatch.setattr(EDO, "message_docs",
                        lambda db, m, require_reports=True: [{"kind": "ДС", "annex_id": annex_id, "label": "ДС № 1", "filename": "ds.pdf",
                                        "content": b"x", "hash": content["h"], "markup": markup}])
    EDO.discard_draft(db, m)
    db.commit()
    one = EDO.create_draft(db, m)
    two = EDO.create_draft(db, m)
    db.commit()
    assert one["id"] == two["id"] and one["documents"] == 1
    from app.edo.models import EdoDocument
    assert db.query(EdoDocument).filter(EdoDocument.message_id == one["id"]).first().markup == markup
    content["h"] = "changed"
    three = EDO.create_draft(db, m)
    db.commit()
    assert three["id"] != one["id"] and three["rebuilt"] is True, "документ изменился — черновик пересобран"
    assert EDO.discard_draft(db, m) is True
    db.commit()
    assert EDO.discard_draft(db, m) is False


def test_upload_draft_stores_message_id(package, monkeypatch):
    db, m = package
    EDO.discard_draft(db, m)
    db.commit()
    annex_id = db.execute(text("SELECT id FROM sales_annexes WHERE master_deal_id = :m AND no IS NOT NULL LIMIT 1"),
                          {"m": m.id}).scalar()
    if not annex_id:
        pytest.skip("у пакета нет подтверждённого ДС")
    monkeypatch.setattr(EDO, "message_docs",
                        lambda db, m, require_reports=True: [{"kind": "ДС", "annex_id": annex_id, "label": "ДС", "filename": "ds.pdf",
                                        "content": b"x", "hash": "h", "markup": {}}])
    from app.edo import payload as P

    monkeypatch.setattr(P, "message_payload", lambda db, m, client, require_reports=True: {"FromBoxId": "f", "ToBoxId": "t"})

    class FakeClient:
        def post_message(self, payload, operation_id=None):
            return {"MessageId": "mid-1"}

        def recycle_draft(self, message_id):
            return {"ok": True}

    monkeypatch.setattr("app.edo.client.DiadokClient", FakeClient)
    out = EDO.upload_draft(db, m)
    db.commit()
    assert out["message_id"] == "mid-1" and out["remote"] is True
    from app.edo.models import EdoMessage, EdoRequest
    msg = db.get(EdoMessage, out["id"])
    assert msg.message_id == "mid-1"
    assert msg.created_at is not None, "дата выгрузки должна сохраняться"
    assert msg.sent_at is None, "черновик ещё не отправлен — дата отправки пустая"
    req = db.query(EdoRequest).filter(EdoRequest.message_id == msg.id, EdoRequest.kind == "отправить").one()
    assert req.master_deal_id == m.id and req.state == "ждёт подписи"
    EDO.discard_draft(db, m)
    db.commit()
