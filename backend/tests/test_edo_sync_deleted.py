# -*- coding: utf-8 -*-
"""Ремонт «Статусы не получены» на M-0052: удалённые сообщения не должны воскрешаться в черновик."""
import pytest

import app.model_registry  # noqa: F401
from app.database import SessionLocal
from app.edo import service as EDO
from app.edo import sync as SY
from app.edo.models import EdoMessage
from app.master_deal.models import MasterDeal


def test_sync_package_skips_deleted_messages(monkeypatch):
    db = SessionLocal()
    try:
        m = db.get(MasterDeal, 52)
        if m is None:
            pytest.skip("на стенде нет M-0052")
        db.query(EdoMessage).filter(EdoMessage.master_deal_id == 52).delete(synchronize_session=False)
        db.add(EdoMessage(master_deal_id=52, kind="пакет", state="удалён",
                          message_id="dead-0052-0000-0000-000000000001"))
        db.add(EdoMessage(master_deal_id=52, kind="пакет", state="черновик",
                          message_id="live-0052-0000-0000-000000000002"))
        db.flush()
        seen = []
        monkeypatch.setattr(SY, "sync_message", lambda db_, msg, user=None: seen.append(msg.state) or {"ok": True})
        out = EDO.sync_package(db, m, None)
        assert seen == ["черновик"]
        assert out["parts"] == 1
    finally:
        db.rollback()
        db.close()
