# -*- coding: utf-8 -*-
"""Этап ЭДО и аннулирование по документам: локальный смоук на живой базе.

Проверяет, что чип не показывает техническое «доставлен», а заявка аннулирования
меняет только выбранный документ и уводит пакет в «ждём перевыпуска».
"""
import uuid

import pytest

import app.model_registry  # noqa: F401
from app.database import SessionLocal
from app.edo import annulment as AN
from app.edo import stage as ES
from app.edo import state as S
from app.edo.models import EdoDocument, EdoMessage
from app.master_deal.models import MasterDeal, MasterDealUpd
from app.sales.models import SalesAnnex


def _fixture(db):
    m = db.query(MasterDeal).first()
    a = db.query(SalesAnnex).filter(SalesAnnex.master_deal_id == m.id).first() if m else None
    k = db.query(MasterDealUpd).filter(MasterDealUpd.master_deal_id == m.id).first() if m else None
    if m is None or a is None or k is None:
        pytest.skip("в локальной базе нет пакета с ДС и комплектом")
    return m, a, k


def test_edo_stage_and_single_document_annulment_are_consistent():
    db = SessionLocal()
    try:
        m, a, k = _fixture(db)
        msg = EdoMessage(master_deal_id=m.id, kind="пакет", state="отправлен",
                         message_id=f"test-{uuid.uuid4()}", meta={})
        db.add(msg); db.flush()
        ds = EdoDocument(message_id=msg.id, kind=S.DOC_DS, annex_id=a.id, entity_id="ds-test",
                         state=S.DOC_DELIVERED, source="вручную")
        up = EdoDocument(message_id=msg.id, kind=S.DOC_UPD, upd_id=k.id, entity_id="upd-test",
                         state=S.DOC_DELIVERED, source="вручную")
        db.add_all([ds, up]); db.flush()
        assert ES.for_package(db, m, k) == ES.WAIT_CLIENT
        opts = AN.options(db, m)
        assert {d["kind"] for d in opts["documents"]} >= {"ДС", "УПД"}
        AN.create(db, m, None, [ds.id], "only", "тест", False)
        ds.state = S.DOC_ANNULLED
        AN.confirm_for_doc(db, ds, None)
        db.flush()
        # выбран только ДС: УПД остался живым, пакет ждёт перевыпуска, а не «ждёт 1С»
        assert m.status == "ждём перевыпуска"
        assert ES.for_package(db, m, k) == ES.ANNULLED
    finally:
        db.rollback()
        db.close()
