# -*- coding: utf-8 -*-
"""Справочник «Банки и счета»: API, инварианты и права. Все записи теста снимаются."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import app.model_registry  # noqa: F401
from app.database import SessionLocal
from app.main import app
from app.routers.auth import get_current_user


class _Role:
    def __init__(self, key="admin"):
        self.key, self.id, self.label = key, None, key


class _User:
    id, name, email, consent_accepted_at = None, "test", "t@t", True

    def __init__(self, key="admin"):
        self.role, self.role_id = _Role(key), None


@pytest.fixture
def client():
    db = SessionLocal()
    try:
        b0 = db.execute(text("SELECT coalesce(max(id), 0) FROM banks")).scalar()
        a0 = db.execute(text("SELECT coalesce(max(id), 0) FROM bank_accounts")).scalar()
        l0 = db.execute(text("SELECT coalesce(max(id), 0) FROM audit_log")).scalar()
    finally:
        db.close()
    with TestClient(app) as c:
        app.dependency_overrides[get_current_user] = lambda: _User()
        yield c
    app.dependency_overrides.clear()
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM bank_accounts WHERE id > :a"), {"a": a0})
        db.execute(text("DELETE FROM banks WHERE id > :b"), {"b": b0})
        db.execute(text("DELETE FROM audit_log WHERE id > :l AND action LIKE 'bank_%'"), {"l": l0})
        db.commit()
    finally:
        db.close()


def _bank(client, name):
    r = client.post("/api/banks", json={"name": name, "kind": "bank", "color": "#4F6CE6"})
    assert r.status_code == 200, r.text
    return r.json()


def test_bank_and_account_crud(client):
    b = _bank(client, "Тест-Банк")
    assert b["name"] == "Тест-Банк" and b["color"] == "#4F6CE6"
    r = client.post(f"/api/banks/{b['id']}/accounts", json={
        "name": "Основной", "kind": "calc", "currency": "USD", "opening_balance": 100,
        "rs": "40702810000000000001", "bik": "000000000", "ks": "30101810000000000001",
        "bank_full_name": "АО «Тест-Банк»", "bank_city": "Москва", "comment": "валютный",
        "is_primary": True, "export_payments": True,
    })
    assert r.status_code == 200, r.text
    acc = r.json()["accounts"][0]
    assert acc["rs"] == "40702810000000000001" and acc["is_primary"] and acc["balance"] == 100
    assert (acc["currency"], acc["bank_full_name"], acc["bank_city"], acc["ks"], acc["comment"]) == (
        "USD", "АО «Тест-Банк»", "Москва", "30101810000000000001", "валютный")
    r2 = client.post(f"/api/banks/{b['id']}/accounts", json={
        "name": "Второй", "kind": "calc", "rs": "40702810000000000002", "bik": "000000000",
        "is_primary": True, "export_payments": True,
    })
    assert r2.status_code == 200
    accounts = r2.json()["accounts"]
    assert sum(1 for a in accounts if a["is_primary"]) == 1
    assert next(a for a in accounts if a["name"] == "Второй")["is_primary"]
    assert client.post("/api/banks", json={"name": " тест-банк "}).status_code == 409
    assert client.post(f"/api/banks/{b['id']}/accounts", json={
        "name": "Плохой", "kind": "calc", "rs": "123", "bik": "1",
    }).status_code == 400


def test_cash_bank_has_no_requisites(client):
    b = _bank(client, "Тест-Наличные")
    client.patch(f"/api/banks/{b['id']}", json={"kind": "cash"})
    r = client.post(f"/api/banks/{b['id']}/accounts", json={
        "name": "Касса", "kind": "cash", "rs": "40702810000000000003", "bik": "000000000",
    })
    assert r.status_code == 200, r.text
    a = r.json()["accounts"][0]
    assert a["kind"] == "cash" and a["rs"] is None and a["bik"] is None and a["export_payments"] is False


def test_operation_keeps_the_chosen_account(client):
    b = _bank(client, "Тест-Операции")
    acc = client.post(f"/api/banks/{b['id']}/accounts", json={
        "name": "Основной", "kind": "calc", "rs": "40702810000000000004", "bik": "000000000",
        "is_primary": True, "export_payments": True,
    }).json()["accounts"][0]
    db = SessionLocal()
    try:
        art = db.execute(text("SELECT id FROM articles ORDER BY id LIMIT 1")).scalar()
        cp = db.execute(text("SELECT id FROM counterparties ORDER BY id LIMIT 1")).scalar()
        r = client.post("/api/operations/", json={
            "date": "2026-12-01", "status": "ОПЛАЧЕНО", "expense": 10, "period": "12.2026",
            "bank_account_id": acc["id"], "article_id": art, "counterparty_id": cp,
        })
        assert r.status_code == 200, r.text
        oid = r.json()["id"]
        row = db.execute(text("SELECT bank, bank_account_id FROM operations WHERE id = :i"), {"i": oid}).one()
        assert row.bank == "Тест-Операции" and row.bank_account_id == acc["id"]
        db.execute(text("DELETE FROM operations WHERE id = :i"), {"i": oid})
        db.commit()
    finally:
        db.close()
