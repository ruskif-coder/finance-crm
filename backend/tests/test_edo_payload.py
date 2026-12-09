# -*- coding: utf-8 -*-
"""Сборка содержимого конверта ЭДО (шаг 3): байты ДС/УПД/счёта/отчёта, без сети."""
import pytest
from sqlalchemy import text

from app.database import SessionLocal
from app.edo import service as EDO
from app.edo.payload import INVOICE_TYPE, _meta, _type_of
from app.edo.service import has_counterparty_signature, split_docs


def test_r3_signature_detection_is_explicit():
    class D:
        def __init__(self, state):
            self.state = state
    assert has_counterparty_signature([D("подписан")]) is True
    assert has_counterparty_signature([D("доставлен")]) is False
    assert has_counterparty_signature([]) is False


def test_split_keeps_upd_and_invoice_paired():
    def d(kind, content, upd=None):
        return {"kind": kind, "label": f"{kind}{upd or ''}", "content": content, "upd_id": upd}
    docs = [d("ДС", b"x" * 10), d("УПД", b"x" * 60, 1), d("счёт", b"x" * 60, 1), d("УПД", b"x" * 60, 2)]
    parts = split_docs(docs, max_bytes=150)
    assert len(parts) == 2
    assert {"УПД1", "счёт1"} <= {x["label"] for x in parts[0]}
    assert any(x["label"] == "УПД2" for x in parts[1])


def test_invoice_is_formalized_type():
    """Счёт — XmlProformaInvoice, а не Nonformalized: иначе Диадок показывает XML вложением."""
    assert _type_of({"kind": "счёт"}) == INVOICE_TYPE == "XmlProformaInvoice"
    assert _type_of({"kind": "УПД"}) == "UniversalTransferDocument"
    assert _type_of({"kind": "ДС", "markup": {"document_kind": "дс"}}) == "SupplementaryAgreement"


def test_ds_is_umbrella_and_both_entities_need_date():
    """«ДС» — общий термин; договор задаёт доп. соглашение или приложение. Дату требуют оба."""
    appendix = {"kind": "ДС", "filename": "p.pdf", "markup": {"number": "105", "date": "2026-11-01",
                "document_kind": "приложение", "amount": 1000, "contract_number": "РМ 30-11-2023", "contract_date": "2023-11-30"}}
    assert _type_of(appendix) == "ContractAppendix"
    meta = {x["Key"]: x["Value"] for x in _meta(appendix)}
    assert meta["DocumentDate"] == "2026-11-01"
    assert meta["TotalSum"] == "1000.00" and meta["CurrencyCode"] == "643"
    assert meta["ContractDocumentNumber"] == "РМ 30-11-2023" and meta["ContractDocumentDate"] == "2023-11-30"
    agreement = {"kind": "ДС", "filename": "s.pdf", "markup": {"number": "8", "date": "2026-11-01",
                 "document_kind": "дс", "amount": 1000, "contract_number": "РМ 30-11-2023",
                 "contract_date": "2023-11-30"}}
    assert _type_of(agreement) == "SupplementaryAgreement"
    agreement_meta = {x["Key"]: x["Value"] for x in _meta(agreement)}
    assert agreement_meta["ContractDocumentNumber"] == "РМ 30-11-2023" and agreement_meta["ContractDocumentDate"] == "2023-11-30"
    agreement = {"kind": "ДС", "filename": "s.pdf", "markup": {"number": "8", "date": "2026-11-01",
                 "document_kind": "дс", "amount": 1000, "contract_number": "РМ 30-11-2023",
                 "contract_date": "2023-11-30"}}
    assert _type_of(agreement) == "SupplementaryAgreement"
    assert {x["Key"] for x in _meta(agreement)} >= {"DocumentDate", "TotalSum", "CurrencyCode"}


def test_refuses_when_envelope_has_errors(monkeypatch):
    monkeypatch.setattr(EDO, "envelope", lambda db, m, require_reports=True: {"docs": [], "errors": ["нет XML УПД"]})
    with pytest.raises(EDO.EdoBuildError) as e:
        EDO.message_docs(None, object())
    assert "нет XML УПД" in str(e.value)


def test_message_docs_reports_missing_files_for_a_real_package():
    db = SessionLocal()
    try:
        code = db.execute(text("""
            SELECT m.code FROM master_deals m
             WHERE EXISTS (SELECT 1 FROM master_deal_upds k WHERE k.master_deal_id = m.id)
               AND EXISTS (SELECT 1 FROM sales_annexes a WHERE a.master_deal_id = m.id AND a.no IS NOT NULL)
             ORDER BY m.id DESC LIMIT 1""")).scalar()
        if not code:
            pytest.skip("на стенде нет пакета с ДС и комплектами")
        from app.master_deal.models import MasterDeal
        m = db.query(MasterDeal).filter_by(code=code).first()
        with pytest.raises(EDO.EdoBuildError) as e:
            EDO.message_docs(db, m)
        assert e.value.errors, "причины названы"
    finally:
        db.close()
