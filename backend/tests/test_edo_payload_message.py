# -*- coding: utf-8 -*-
"""MessageToPost для черновика: состав, base64, типы, получатель/отправитель."""
from types import SimpleNamespace

from app.edo import service as EDO
from app.edo import payload as P


def test_payload_has_draft_and_attachments(monkeypatch):
    env = {"errors": [], "recipient": {"inn": "7712345678", "kpp": "771201001", "name": "ООО Тест"}}
    docs = [
        {"kind": "ДС", "filename": "ds.pdf", "content": b"pdf", "hash": "h1",
         "markup": {"document_type": "Приложение к договору", "document_kind": "приложение", "number": "17", "date": "2026-10-01", "amount": 100.0}},
        {"kind": "УПД", "filename": "upd.xml", "content": b"<xml/>", "hash": "h2",
         "markup": {"document_type": "УПД", "number": "240", "date": "2026-11-30"}},
    ]
    monkeypatch.setattr(P, "envelope", lambda db, m, require_reports=True: env)
    monkeypatch.setattr(P, "message_docs", lambda db, m, require_reports=True: docs)
    client = SimpleNamespace(recipient_box=lambda inn, kpp: "to-box", resolve_box=lambda: "from-box")
    body = P.message_payload(None, SimpleNamespace(code="M-0067"), client)
    assert body["FromBoxId"] == "from-box" and body["ToBoxId"] == "to-box" and body["IsDraft"] is True
    assert len(body["DocumentAttachments"]) == 2
    ds, upd = body["DocumentAttachments"]
    assert ds["TypeNamedId"] == "ContractAppendix" and ds["SignedContent"]["Content"] == "cGRm"
    assert upd["TypeNamedId"] == "UniversalTransferDocument" and upd["Function"] == "СЧФДОП"
    assert upd["Version"] == "utd970_05_03_01"
    assert ds["CustomDocumentId"] == "M-0067/ДС-1"


def test_payload_refuses_without_recipient_inn(monkeypatch):
    monkeypatch.setattr(P, "envelope", lambda db, m, require_reports=True: {"errors": [], "recipient": {"inn": None}})
    client = SimpleNamespace(recipient_box=lambda inn, kpp: "to-box", resolve_box=lambda: "from-box")
    try:
        P.message_payload(None, SimpleNamespace(code="M-1"), client)
    except EDO.EdoBuildError as e:
        assert "ИНН" in str(e)
    else:
        raise AssertionError("без ИНН должен быть отказ")
