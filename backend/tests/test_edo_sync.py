# -*- coding: utf-8 -*-
"""Синхронизация ЭДО: перевод фактов Диадока в наши состояния (план, шаг 5)."""
import pytest

from app.edo import state as S
from app.edo.sync import rejection_reason, state_for


@pytest.mark.parametrize("text,expected", [
    ("Требуется подписать и отправить", S.DOC_IN_MESSAGE),
    ("Отправлен", S.DOC_DELIVERED),
    ("Доставлен", S.DOC_DELIVERED),
    ("Ожидается подпись контрагента", S.DOC_DELIVERED),
    ("Подписан контрагентом", S.DOC_SIGNED),
    ("Документооборот завершен", S.DOC_SIGNED),
    ("Контрагент отказал в подписи", S.DOC_REJECTED),
    ("Ожидается аннулирование", S.DOC_ANNUL_WAIT),
    ("Аннулирован", S.DOC_ANNULLED),
])
def test_state_for(text, expected):
    assert state_for(text) == expected


def test_unknown_fact_does_not_invent_signed():
    assert state_for("Неизвестный статус") == S.DOC_IN_MESSAGE


def test_rejection_reason_is_taken_from_diadoc_or_named_missing():
    assert rejection_reason({"SignatureRejectionInfo": {"ErrorMessage": "неверная дата"}}) == "неверная дата"
    assert rejection_reason({}) == "причина не указана"


def test_old_message_event_does_not_override_newer_document():
    """M-0063: повторное событие старого конверта не перетирает sign_state нового ДС.

    15.12.2026 событие старого сообщения 169 («Контрагент отказал в подписи») пришло
    после доставки нового 187 и записало отказ в общий sales_annex 118. Старый
    документ должен остаться историей, новый — применить свой статус.
    """
    import uuid
    from app.database import SessionLocal
    from app.edo import sync as SY
    from app.edo.models import EdoDocument, EdoMessage
    from app.master_deal import doc_sign as DS
    from app.master_deal.models import DocSignEvent
    from app.sales.models import SalesAnnex

    db = SessionLocal()
    try:
        annex = (db.query(SalesAnnex)
                 .outerjoin(EdoDocument, EdoDocument.annex_id == SalesAnnex.id)
                 .filter(SalesAnnex.no.isnot(None), SalesAnnex.master_deal_id.isnot(None),
                         EdoDocument.id.is_(None))
                 .order_by(SalesAnnex.id).first())
        if annex is None:
            pytest.skip("нет свободного ДС для синтетического сообщения")
        annex.sign_state, annex.sign_channel = DS.SENT, "ЭДО"
        old_msg = EdoMessage(master_deal_id=annex.master_deal_id, kind="пакет", state="отправлен",
                             message_id=f"test-old-{uuid.uuid4()}", meta={})
        db.add(old_msg)
        db.flush()
        old_doc = EdoDocument(message_id=old_msg.id, kind=S.DOC_DS, annex_id=annex.id,
                              state=S.DOC_REJECTED, markup={})
        db.add(old_doc)
        db.flush()
        new_msg = EdoMessage(master_deal_id=annex.master_deal_id, kind="пакет", state="отправлен",
                             message_id=f"test-new-{uuid.uuid4()}", meta={})
        db.add(new_msg)
        db.flush()
        new_doc = EdoDocument(message_id=new_msg.id, kind=S.DOC_DS, annex_id=annex.id,
                              state=S.DOC_DELIVERED, markup={})
        db.add(new_doc)
        db.flush()
        assert SY._superseded(db, old_doc) and not SY._superseded(db, new_doc)
        events_before = db.query(DocSignEvent).filter(DocSignEvent.annex_id == annex.id).count()

        assert SY._mark_doc(db, old_doc, "Контрагент отказал в подписи", info={}) is False
        db.flush()
        assert db.get(SalesAnnex, annex.id).sign_state == DS.SENT, "старое событие перетёрло новый ДС"
        assert db.query(DocSignEvent).filter(DocSignEvent.annex_id == annex.id).count() == events_before

        assert SY._mark_doc(db, new_doc, "Контрагент отказал в подписи", info={}) is True
        db.flush()
        assert db.get(SalesAnnex, annex.id).sign_state == DS.REJECTED, "новое событие не применилось"
        assert db.query(DocSignEvent).filter(DocSignEvent.annex_id == annex.id).count() == events_before + 1
    finally:
        db.rollback()
        db.close()
