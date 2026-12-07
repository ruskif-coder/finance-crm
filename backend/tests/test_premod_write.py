# -*- coding: utf-8 -*-
"""Запись решения премодерации в SSP: флаг, allowlist, approve/decline (05.12.2026)."""
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from app import external_writes as EW
from app.premod import service, ssp
from app.premod.models import APPROVED, DECLINED


class FakeClient:
    def __init__(self):
        self.headers = {}


def _rpc_setup(monkeypatch):
    calls = []
    monkeypatch.setenv("PREMODE_WRITE", "on")
    monkeypatch.setenv("PREMODE_WRITE_UUIDS", "U1")
    monkeypatch.setattr(EW, "allowed", lambda: True)
    monkeypatch.setattr(ssp, "_client", lambda: nullcontext(FakeClient()))
    monkeypatch.setattr(ssp.admin, "_login", lambda c, url: None)
    monkeypatch.setattr(ssp.admin, "_rpc", lambda c, url, method, params, rid: calls.append((method, params)) or True)
    return calls


def test_off_by_default_does_not_touch_network(monkeypatch):
    monkeypatch.delenv("PREMODE_WRITE", raising=False)
    with pytest.raises(ssp.SspError) as e:
        ssp.approve("U1")
    assert "выключена" in str(e.value)


def test_allowlist_blocks_foreign_uuid(monkeypatch):
    _rpc_setup(monkeypatch)
    with pytest.raises(ssp.SspError) as e:
        ssp.approve("U2")
    assert "PREMODE_WRITE_UUIDS" in str(e.value)


def test_empty_allowlist_blocks_everything(monkeypatch):
    _rpc_setup(monkeypatch)
    monkeypatch.delenv("PREMODE_WRITE_UUIDS", raising=False)
    with pytest.raises(ssp.SspError) as e:
        ssp.approve("U1")
    assert "PREMODE_WRITE_UUIDS" in str(e.value)


def test_approve_and_decline_use_jsonrpc_methods(monkeypatch):
    calls = _rpc_setup(monkeypatch)
    assert ssp.approve("U1") is True
    assert ssp.decline("U1", 18, "нет маркировки") is True
    assert calls[0] == ("creativeModeration.approve", {"uuid": "U1"})
    assert calls[1] == ("creativeModeration.decline",
                        {"uuid": "U1", "reason": 18, "comment": "нет маркировки"})


def test_send_to_ssp_marks_only_success(monkeypatch):
    monkeypatch.setattr(ssp, "writes_enabled", lambda: True)

    def approve(uuid):
        if uuid == "bad":
            raise ssp.SspError("нет связи")
        return True

    monkeypatch.setattr(ssp, "approve", approve)
    monkeypatch.setattr(ssp, "decline", lambda uuid, reason, comment: (_ for _ in ()).throw(ssp.SspError("нет связи")))
    good = SimpleNamespace(id=1, request_id=10, verdict=APPROVED, reason_code=None, comment=None, sent_at=None)
    bad = SimpleNamespace(id=2, request_id=11, verdict=DECLINED, reason_code=18, comment=None, sent_at=None)
    db = SimpleNamespace(get=lambda model, i: SimpleNamespace(ssp_uuid="bad" if i == 11 else "ok"), flush=lambda: None)
    res = service.send_to_ssp(db, [good, bad])
    assert res["sent"] == 1 and len(res["errors"]) == 1
    assert good.sent_at is not None and bad.sent_at is None
