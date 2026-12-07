# -*- coding: utf-8 -*-
"""Разметка документа ЭДО: вид из договора/ДС, номер, дата, сумма, договор — до выгрузки."""
from types import SimpleNamespace

import pytest

from app.database import SessionLocal
from app.edo import service as EDO
from app.master_deal.models import MasterDeal


def test_ds_markup_comes_from_the_annex_and_contract():
    db = SessionLocal()
    try:
        m = db.query(MasterDeal).filter_by(code="M-0067").first()
        if m is None:
            pytest.skip("на стенде нет M-0067")
        env = EDO.envelope(db, m)
        ds = [d for d in env["docs"] if d["kind"] == EDO.DOC_DS]
        if not ds:
            pytest.skip("у M-0067 нет ДС в конверте (уже отправлен)")
        mk = ds[0]["markup"]
        assert mk["document_type"] in ("Приложение к договору", "Дополнительное соглашение")
        assert mk["document_kind"] in ("приложение", "дс")
        assert mk["number"] and mk["date"] and mk["contract_number"]
        assert EDO.markup_label(EDO.DOC_DS, mk).startswith(mk["document_type"])
    finally:
        db.close()


def test_upd_and_invoice_markup_numbers_amounts():
    k = SimpleNamespace(upd_no=7, onec_upd_no="240", onec_upd_date=None, onec_gross=1698240.0, gross=100.0,
                        onec_invoice_no="287", onec_invoice_date=None)
    upd, inv = EDO._upd_markup(k), EDO._invoice_markup(k)
    assert upd["document_type"] == "УПД" and upd["number"] == "240" and upd["amount"] == 1698240.0
    assert inv["document_type"] == "Счёт" and inv["number"] == "287"
    assert EDO.markup_label("УПД", upd) == "УПД № 240"


def test_report_markup_has_type_and_deal():
    rep = SimpleNamespace(synced_at=None)
    mk = EDO._report_markup(rep, "QZ9VNS")
    assert mk["document_type"] == "Отчёт" and "QZ9VNS" in mk["comment"]
