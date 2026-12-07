# -*- coding: utf-8 -*-
"""Сборка содержимого конверта ЭДО (шаг 3): байты ДС/УПД/счёта/отчёта, без сети."""
import pytest
from sqlalchemy import text

from app.database import SessionLocal
from app.edo import service as EDO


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
