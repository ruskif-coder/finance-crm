# -*- coding: utf-8 -*-
"""Двери справочника «Банки и счета» (владелец 09.12.2026).

Чтение — всем, кто видит деньги; запись — `settings_balances:edit`. Новый ключ права не заводим.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.audit import log_action
from app.banks import service as S
from app.banks.models import Bank, BankAccount
from app.database import get_db
from app.models import User
from app.permissions import require_any_permission, require_permission

router = APIRouter()
VIEW = require_any_permission(("settings_balances", "operations", "dashboard", "balance"), "view")
EDIT = require_permission("settings_balances", "edit")


class BankIn(BaseModel):
    name: str
    kind: str = "bank"
    color: str = "#8B93A6"
    sort_order: int = 100
    is_active: bool = True


class BankPatch(BaseModel):
    name: Optional[str] = None
    kind: Optional[str] = None
    color: Optional[str] = None
    sort_order: Optional[int] = None
    is_active: Optional[bool] = None


class AccountIn(BaseModel):
    name: str
    kind: str = "calc"
    currency: str = "RUB"
    own_company_id: Optional[int] = None
    opening_balance: float = 0
    rs: Optional[str] = None
    bik: Optional[str] = None
    bank_full_name: Optional[str] = None
    bank_city: Optional[str] = None
    ks: Optional[str] = None
    comment: Optional[str] = None
    is_primary: bool = False
    export_payments: bool = True
    is_active: bool = True
    sort_order: int = 100


class AccountPatch(BaseModel):
    name: Optional[str] = None
    kind: Optional[str] = None
    currency: Optional[str] = None
    own_company_id: Optional[int] = None
    opening_balance: Optional[float] = None
    rs: Optional[str] = None
    bik: Optional[str] = None
    bank_full_name: Optional[str] = None
    bank_city: Optional[str] = None
    ks: Optional[str] = None
    comment: Optional[str] = None
    is_primary: Optional[bool] = None
    export_payments: Optional[bool] = None
    is_active: Optional[bool] = None
    sort_order: Optional[int] = None


def _err(e: S.BankError):
    raise HTTPException(e.status, e.message)


def _one(db: Session, bank_id: int) -> dict:
    for b in S.banks_out(db):
        if b["id"] == bank_id:
            return b
    raise HTTPException(404, "Банк не найден")


@router.get("")
def list_banks(active: bool = False, db: Session = Depends(get_db), user: User = Depends(VIEW)):
    return {"banks": S.banks_out(db, active_only=active)}


@router.post("")
def create_bank(data: BankIn, db: Session = Depends(get_db), user: User = Depends(EDIT)):
    try:
        b = S.create_bank(db, data.model_dump(), user)
    except S.BankError as e:
        db.rollback(); _err(e)
    log_action(db, user, "bank_create", "bank", b.id, f"Банк «{b.name}» создан")
    db.commit()
    return _one(db, b.id)


@router.patch("/{bank_id}")
def update_bank(bank_id: int, data: BankPatch, db: Session = Depends(get_db), user: User = Depends(EDIT)):
    b = db.get(Bank, bank_id)
    if b is None:
        raise HTTPException(404, "Банк не найден")
    was = f"{b.name}, {b.kind}, {b.color}"
    try:
        S.update_bank(db, b, data.model_dump(exclude_unset=True), user)
    except S.BankError as e:
        db.rollback(); _err(e)
    log_action(db, user, "bank_update", "bank", b.id, f"Банк: {was} → {b.name}, {b.kind}, {b.color}")
    db.commit()
    return _one(db, b.id)


@router.post("/{bank_id}/accounts")
def create_account(bank_id: int, data: AccountIn, db: Session = Depends(get_db), user: User = Depends(EDIT)):
    b = db.get(Bank, bank_id)
    if b is None:
        raise HTTPException(404, "Банк не найден")
    try:
        a = S.create_account(db, b, data.model_dump(), user)
    except S.BankError as e:
        db.rollback(); _err(e)
    log_action(db, user, "bank_account_create", "bank_account", a.id,
               f"{b.name}: счёт «{a.name}», Р/С {a.rs or '—'}")
    db.commit()
    return _one(db, b.id)


@router.patch("/accounts/{account_id}")
def update_account(account_id: int, data: AccountPatch, db: Session = Depends(get_db), user: User = Depends(EDIT)):
    a = db.get(BankAccount, account_id)
    if a is None:
        raise HTTPException(404, "Счёт не найден")
    b = db.get(Bank, a.bank_id)
    was = f"{a.name}, активен={a.is_active}, основной={a.is_primary}"
    try:
        S.update_account(db, a, data.model_dump(exclude_unset=True), user)
    except S.BankError as e:
        db.rollback(); _err(e)
    log_action(db, user, "bank_account_update", "bank_account", a.id,
               f"{b.name}: {was} → {a.name}, активен={a.is_active}, основной={a.is_primary}")
    db.commit()
    return _one(db, b.id)
