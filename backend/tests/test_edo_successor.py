# -*- coding: utf-8 -*-
"""Цепочка подписи: новый sent-MessageId находится по префиксу M-кода, даже без EntityId."""
import app.model_registry  # noqa: F401
from app.database import SessionLocal
from app.edo import service as EDO
from app.edo import sync as SY
from app.edo.models import EdoDocument, EdoMessage


class FakeClient:
    def __init__(self, events, message):
        self.events = events
        self.message = message

    def resolve_box(self):
        return "box@diadok.ru"

    def _call(self, *args, **kwargs):
        return {"Events": self.events}

    def get_message(self, mid):
        return self.message


def _message(db, state="черновик", mid="old-draft-0052"):
    db.query(EdoDocument).filter(EdoDocument.message_id.in_(
        db.query(EdoMessage.id).filter(EdoMessage.master_deal_id == 52))).delete(synchronize_session=False)
    db.query(EdoMessage).filter(EdoMessage.master_deal_id == 52).delete(synchronize_session=False)
    msg = EdoMessage(master_deal_id=52, kind="пакет", state=state, message_id=mid)
    db.add(msg)
    db.flush()
    db.add(EdoDocument(message_id=msg.id, kind="ДС", annex_id=93, custom_id="M-0052/ds-redraft-1",
                       content_hash="x", markup={}, source="вручную"))
    db.flush()
    return msg


def test_successor_found_by_custom_prefix_without_entity_id(monkeypatch):
    db = SessionLocal()
    try:
        msg = _message(db)
        client = FakeClient(
            events=[{
                "Document": {
                    "DocumentId": {"MessageId": "new-sent-0052", "EntityId": "remote-entity"},
                    "DocumentInfo": {"CustomDocumentId": "M-0052/ДС-1"},
                },
                "Timestamp": {"Ticks": 20},
            }],
            message={"MessageId": "new-sent-0052", "IsDraft": False, "IsDeleted": False,
                     "Entities": [{"EntityId": "remote-entity",
                                   "DocumentInfo": {"CustomDocumentId": "M-0052/ДС-1"}}]},
        )
        got = SY._successor_message(db, msg, client)
        assert got is not None and got["MessageId"] == "new-sent-0052"
    finally:
        db.rollback(); db.close()


def test_successor_ignores_message_already_linked_to_another_local(monkeypatch):
    db = SessionLocal()
    try:
        msg = _message(db)
        other = EdoMessage(master_deal_id=52, kind="пакет", state="отправлен", message_id="old-sent-0052")
        db.add(other); db.flush()
        client = FakeClient(
            events=[{
                "Document": {
                    "DocumentId": {"MessageId": "old-sent-0052"},
                    "DocumentInfo": {"CustomDocumentId": "M-0052/ДС-1"},
                },
                "Timestamp": {"Ticks": 10},
            }],
            message={"MessageId": "old-sent-0052", "IsDraft": False, "IsDeleted": False},
        )
        assert SY._successor_message(db, msg, client) is None
    finally:
        db.rollback(); db.close()


def test_bind_remote_documents_sets_entity_and_custom():
    db = SessionLocal()
    try:
        msg = _message(db)
        got = {"Entities": [{"EntityId": "remote-entity",
                             "DocumentInfo": {"CustomDocumentId": "M-0052/ДС-1"}}]}
        EDO._bind_remote_documents(db, msg, got)
        row = db.query(EdoDocument).filter(EdoDocument.message_id == msg.id).one()
        assert row.entity_id == "remote-entity"
        assert row.custom_id == "M-0052/ДС-1"
    finally:
        db.rollback(); db.close()
