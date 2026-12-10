# -*- coding: utf-8 -*-
"""1С TXT: предпроверка документов и выгрузка только готовых операций."""
import uuid
from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy import text

import app.model_registry  # noqa: F401
from app.banks.models import Bank, BankAccount
from app.database import SessionLocal
from app.diadoc_models import DiadocDocument, OperationDocument
from app.main import app
from app.models import Counterparty, CounterpartyBankAccount, Operation, User
from app.routers.auth import create_access_token, token_claims


def test_preview_and_1c_export():
    db = SessionLocal()
    suffix = uuid.uuid4().hex[:8]
    own = db.query(Counterparty).filter(Counterparty.is_own_company.is_(True)).first()
    bank = db.query(Bank).filter(Bank.name == "АльфаБанк").first()
    cp = Counterparty(name=f"ООО 1С Тест {suffix}", inn="77" + suffix[:8], kpp="770101001")
    db.add(cp); db.flush()
    db.add(CounterpartyBankAccount(counterparty_id=cp.id, bank_name="ТЕСТ-БАНК", bik="000000000", rs="40702810000000000001", ks="30101810000000000001"))
    acc = BankAccount(bank_id=bank.id, name=f"Тест {suffix}", currency="RUB", own_company_id=own.id,
                      rs=f"40702810{suffix[:10]:0<10}", bik="000000001", ks="30101810200000000593",
                      export_payments=True, is_active=True)
    db.add(acc); db.flush()
    op = Operation(date=date(2026, 12, 10), status="ПЛАН ОПЛАТ", expense=12345.67, income=0,
                   period="2026-09", counterparty_id=cp.id, invoice="TEST-1", invoice_date=date(2026, 9, 30),
                   description="Тестовая услуга", created_by=1)
    db.add(op); db.flush()
    doc = DiadocDocument(box_id="test", letter_id="test", document_id=f"test-{suffix}", doc_type="счёт",
                         direction="incoming", number="TEST-1", doc_date=date(2026, 9, 30), total=12345.67,
                         document_kind="счёт", parse_status="ok", review_status="связан")
    db.add(doc); db.flush()
    db.add(OperationDocument(operation_id=op.id, document_id=doc.id, match_rule="manual"))
    db.commit()
    op_id, acc_id, doc_id, cp_id = op.id, acc.id, doc.id, cp.id
    old_counter = db.execute(text("SELECT value FROM company_settings WHERE key='payment_number_last'")).scalar()
    db.close()

    u = SessionLocal()
    user = u.query(User).filter(User.is_active == 1, User.role.has(key="admin")).order_by(User.id).first()
    tok = create_access_token(token_claims(user))
    u.close()
    c = TestClient(app); c.headers.update({"Authorization": f"Bearer {tok}"})
    try:
        r = c.post("/api/operations/export/1c/preview", json={"ids": [op_id]})
        assert r.status_code == 200, r.text
        row = r.json()["items"][0]
        assert row["ready"] is True
        r = c.post("/api/operations/export/1c", json={"ids": [op_id], "bank_account_id": acc_id, "payment_date": "2026-12-10"})
        assert r.status_code == 200, r.text
        text_out = r.content.decode("cp1251")
        assert text_out.startswith("1CClientBankExchange")
        assert "ПлательщикСчет=" in text_out and "НазначениеПлатежа=" in text_out
    finally:
        d = SessionLocal()
        d.execute(text("DELETE FROM operation_documents WHERE operation_id=:o"), {"o": op_id})
        d.execute(text("DELETE FROM diadoc_documents WHERE id=:d"), {"d": doc_id})
        d.execute(text("DELETE FROM operations WHERE id=:o"), {"o": op_id})
        d.execute(text("DELETE FROM bank_accounts WHERE id=:a"), {"a": acc_id})
        d.execute(text("DELETE FROM counterparty_bank_accounts WHERE counterparty_id=:c"), {"c": cp_id})
        d.execute(text("DELETE FROM counterparties WHERE id=:c"), {"c": cp_id})
        d.execute(text("UPDATE company_settings SET value=:v WHERE key='payment_number_last'"), {"v": old_counter or "0"})
        d.commit(); d.close()
