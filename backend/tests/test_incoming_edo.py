# -*- coding: utf-8 -*-
"""Входящие ЭДО: загрузка XML, появление пакета и утверждение в операцию."""
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import text

import app.model_registry  # noqa: F401
from app.database import SessionLocal
from app.main import app
from app.models import Counterparty, Operation, User
from app.routers.auth import create_access_token, token_claims

XML = """<?xml version="1.0" encoding="windows-1251"?>
<Файл><Документ><СодСч ДатаДок="30.09.2026" НомерДок="TEST-INCOMING-{n}">
  <Основание><ОснРеквДок РеквНаимДок="Договор" РеквНомерДок="ТЕСТ-1"/></Основание>
  <СведТовЦенПок КолТов="1" НаимЕдИзм="усл." НаимТов="Тестовая услуга за сентябрь 2026"
     НомСтр="1" СтТовБезНДС="10120.00" СтТовУчНал="12345.67" ЦенаТов="12345.67">
    <НалСт>22%</НалСт><СумНал><СумНал>2225.67</СумНал></СумНал>
  </СведТовЦенПок>
  <ВсегоОпл СтТовБезНДСВсего="10120.00" СтТовУчНалВсего="12345.67"/>
  <СвПрод><ИдСв><СвЮЛУч НаимОрг="ООО Тестовый поставщик" ИННЮЛ="{inn}" КПП="770101001"/></ИдСв>
    <БанкРекв НаимБанк="ТЕСТ-БАНК" БИК="000000000" НомерСчета="40702810000000000001" КорСчет="30101810000000000001"/>
  </СвПрод>
  <СвПокуп><ИдСв><СвЮЛУч НаимОрг="ООО Тестовая компания" ИННЮЛ="7700000000" КПП="770101001"/></ИдСв></СвПокуп>
</СодСч></Документ></Файл>""".encode("cp1251")


def _client():
    db = SessionLocal()
    u = db.query(User).filter(User.is_active == 1, User.role.has(key="admin")).order_by(User.id).first()
    tok = create_access_token(token_claims(u))
    db.close()
    c = TestClient(app)
    c.headers.update({"Authorization": f"Bearer {tok}"})
    return c


def test_upload_xml_then_approve_creates_operation():
    db = SessionLocal()
    suffix = uuid.uuid4().hex[:8]
    inn = "99" + suffix[:8]
    cp = Counterparty(name=f"ООО Тестовый поставщик {suffix}", inn=inn, kpp="770101001", is_own_company=False)
    db.add(cp)
    db.commit()
    db.refresh(cp)
    c = _client()
    try:
        r = c.post("/api/incoming/upload",
                   files={"file": ("invoice.xml", XML.replace(b"{n}", str(suffix).encode()).replace(b"{inn}", inn.encode()), "application/xml")})
        assert r.status_code == 200, r.text
        pkg = r.json()
        assert pkg["status"] == "на утверждении"
        assert pkg["documents"][0]["kind"] == "счёт"
        assert pkg["documents"][0]["items"][0]["description"] == "Тестовая услуга за сентябрь 2026"

        r = c.post(f"/api/incoming/{pkg['id']}/approve",
                   json={"service_month": "2026-09", "pay_plan": True})
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["package"]["status"] == "утверждён"
        assert out["operation_id"]

        db2 = SessionLocal()
        op = db2.get(Operation, out["operation_id"])
        assert op is not None and op.status == "ПЛАН ОПЛАТ"
        assert op.period == "2026-09"
        db2.close()
    finally:
        # чистим тестовые строки, не трогая реальные данные
        db.rollback()
        db.execute(text("DELETE FROM operation_documents WHERE operation_id IN (SELECT id FROM operations WHERE counterparty_id=:c)"), {"c": cp.id})
        db.execute(text("DELETE FROM operations WHERE counterparty_id=:c"), {"c": cp.id})
        db.execute(text("DELETE FROM incoming_packages WHERE supplier_inn=:i"), {"i": inn})
        db.execute(text("DELETE FROM diadoc_documents WHERE counterparty_inn=:i"), {"i": inn})
        db.execute(text("DELETE FROM counterparties WHERE id=:c"), {"c": cp.id})
        db.commit()
        db.close()
