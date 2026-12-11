# -*- coding: utf-8 -*-
"""Незавершённую заявку на аннулирование можно отменить и выбрать документы заново."""
import app.model_registry  # noqa: F401
from app.database import SessionLocal
from app.edo import annulment as AN
from app.edo.models import EdoAnnulment, EdoDocument, EdoMessage
from app.master_deal.models import MasterDeal


def test_pending_annulment_can_be_cancelled():
    db = SessionLocal()
    try:
        m = db.query(MasterDeal).filter(MasterDeal.code == "M-0063").first()
        if m is None:
            return
        msg_ids = [x[0] for x in db.query(EdoMessage.id)
                   .filter(EdoMessage.master_deal_id == m.id).all()]
        docs = (db.query(EdoDocument)
                .filter(EdoDocument.message_id.in_(msg_ids), EdoDocument.kind.in_(("ДС", "УПД")))
                .limit(2).all())
        if not docs:
            return
        row = EdoAnnulment(master_deal_id=m.id, message_id=docs[0].message_id,
                           document_ids=[d.id for d in docs], mode="only", state="ждёт подписи")
        db.add(row)
        for d in docs:
            d.annul_state = "аннулирование ждёт"
            d.annul_initiator = "мы"
        db.flush()
        out = AN.cancel(db, m, row.id)
        assert out["state"] == "отменено"
        assert all(d.annul_state is None for d in docs)
    finally:
        db.rollback()
        db.close()
