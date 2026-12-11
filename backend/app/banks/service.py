# -*- coding: utf-8 -*-
"""Сервис справочника «Банки и счета»: проверки, CRUD, default-счёт, остатки.

`operations.bank` остаётся строкой для старых отчётов; при записи счёт главнее, строка банка выводится из него.
"""
import re
from datetime import datetime
from typing import Optional

from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.banks.models import Bank, BankAccount
from app.models import Counterparty

CURRENCIES = ("RUB", "USD", "EUR", "CNY")
KINDS = ("bank", "cash")
ACCOUNT_KINDS = ("calc", "cash")
COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
DIGITS_RE = re.compile(r"^\d+$")


class BankError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _s(v) -> str:
    return (v or "").strip()


def _num(v) -> Optional[str]:
    return _s(v) or None


def _check_color(color: str) -> str:
    c = _s(color)
    if not COLOR_RE.match(c):
        raise BankError(400, "Цвет банка — #RRGGBB")
    return c.upper()


def _check_bank_name(db: Session, name: str, exclude: Optional[int] = None) -> str:
    n = _s(name)
    if not n:
        raise BankError(400, "Название банка обязательно")
    if len(n) > 120:
        raise BankError(400, "Название банка — не длиннее 120 символов")
    q = db.query(Bank).filter(func.lower(Bank.name) == n.lower())
    if exclude:
        q = q.filter(Bank.id != exclude)
    if q.first():
        raise BankError(409, f"Банк «{n}» уже есть")
    return n


def _own_company(db: Session, cid: Optional[int]) -> Optional[Counterparty]:
    if cid in (None, ""):
        return None
    c = db.get(Counterparty, int(cid))
    if c is None or not c.is_own_company:
        raise BankError(400, "Юрлицо не найдено среди своих организаций")
    return c


def _validate_account(db: Session, data: dict, bank: Bank, current: Optional[BankAccount] = None) -> dict:
    out = dict(data)
    out["name"] = _s(out.get("name")) or ("Наличные" if bank.kind == "cash" else "Основной расчётный")
    if len(out["name"]) > 120:
        raise BankError(400, "Название счёта — не длиннее 120 символов")
    kind = _s(out.get("kind")) or ("cash" if bank.kind == "cash" else "calc")
    if kind not in ACCOUNT_KINDS:
        raise BankError(400, "Тип счёта — расчётный или наличный")
    if bank.kind == "cash":
        kind = "cash"
    out["kind"] = kind
    currency = _s(out.get("currency")).upper() or "RUB"
    if currency not in CURRENCIES:
        raise BankError(400, "Валюта — RUB, USD, EUR или CNY")
    out["currency"] = currency
    own = _own_company(db, out.get("own_company_id"))
    out["own_company_id"] = own.id if own else None
    try:
        out["opening_balance"] = float(out.get("opening_balance") or 0)
    except (TypeError, ValueError):
        raise BankError(400, "Стартовый остаток — число")
    rs, bik, ks = _num(out.get("rs")), _num(out.get("bik")), _num(out.get("ks"))
    if kind == "cash":
        rs = bik = ks = None
        out["export_payments"] = False
    else:
        if rs is not None and (len(rs) != 20 or not DIGITS_RE.match(rs)):
            raise BankError(400, "Расчётный счёт — ровно 20 цифр")
        if bik is not None and (len(bik) != 9 or not DIGITS_RE.match(bik)):
            raise BankError(400, "БИК — ровно 9 цифр")
        if ks is not None and (len(ks) != 20 or not DIGITS_RE.match(ks)):
            raise BankError(400, "Корреспондентский счёт — ровно 20 цифр")
        if out.get("is_active", True) and (current is None or current.rs):
            if not rs:
                raise BankError(400, "У расчётного счёта должен быть Р/С из 20 цифр")
            if not bik:
                raise BankError(400, "У расчётного счёта должен быть БИК из 9 цифр")
    if rs:
        q = db.query(BankAccount).filter(BankAccount.rs == rs)
        if current is not None:
            q = q.filter(BankAccount.id != current.id)
        if q.first():
            raise BankError(409, f"Счёт {rs} уже заведён")
    out["rs"], out["bik"], out["ks"] = rs, bik, ks
    out["bank_full_name"] = _num(out.get("bank_full_name"))
    out["bank_city"] = _num(out.get("bank_city"))
    out["comment"] = _num(out.get("comment"))
    out["export_payments"] = bool(out.get("export_payments")) and kind != "cash"
    out["is_active"] = bool(out.get("is_active", True))
    out["is_primary"] = bool(out.get("is_primary", False))
    out["sort_order"] = int(out.get("sort_order") or 100)
    return out


def _default_account(db: Session, bank: Bank) -> Optional[BankAccount]:
    return (db.query(BankAccount).filter(BankAccount.bank_id == bank.id, BankAccount.is_active)
            .order_by(BankAccount.is_primary.desc(), BankAccount.sort_order, BankAccount.id).first())


def default_account(db: Session, bank) -> Optional[BankAccount]:
    if isinstance(bank, str):
        bank = db.query(Bank).filter(func.lower(Bank.name) == bank.strip().lower()).first()
    return _default_account(db, bank) if bank else None


def resolve_account(db: Session, account_id: Optional[int], bank_name: Optional[str],
                    *, require: bool = False) -> Optional[BankAccount]:
    """Счёт по id или default-счёт по имени банка; для новых оплаченных операций нужен счёт."""
    acc = db.get(BankAccount, int(account_id)) if account_id not in (None, "") else None
    if acc is None and _s(bank_name):
        acc = default_account(db, _s(bank_name))
    if require and acc is None:
        raise BankError(400, "Укажите банковский счёт: без него операция выпадет из остатков")
    return acc


def _set_primary(db: Session, bank: Bank, account: BankAccount) -> None:
    db.query(BankAccount).filter(BankAccount.bank_id == bank.id).update({BankAccount.is_primary: False})
    db.flush()
    account.is_primary = True


def _after_save(db: Session, bank: Bank, account: BankAccount) -> None:
    if not db.query(BankAccount).filter(BankAccount.bank_id == bank.id, BankAccount.is_primary).first():
        first = (db.query(BankAccount).filter(BankAccount.bank_id == bank.id, BankAccount.is_active)
                 .order_by(BankAccount.sort_order, BankAccount.id).first())
        if first is not None:
            first.is_primary = True
    if account.is_primary:
        _set_primary(db, bank, account)


def _account_out(db: Session, a: BankAccount, turnover: dict, own: dict, inns: dict) -> dict:
    inc, exp = turnover.get(a.id, (0.0, 0.0))
    return {
        "id": a.id, "bank_id": a.bank_id, "name": a.name, "kind": a.kind, "currency": a.currency,
        "own_company_id": a.own_company_id, "own_company_name": own.get(a.own_company_id),
        "own_company_inn": inns.get(a.own_company_id),
        "opening_balance": float(a.opening_balance or 0), "rs": a.rs, "bik": a.bik,
        "bank_full_name": a.bank_full_name, "bank_city": a.bank_city, "ks": a.ks, "comment": a.comment,
        "is_primary": bool(a.is_primary), "export_payments": bool(a.export_payments),
        "is_active": bool(a.is_active), "sort_order": a.sort_order,
        "income": float(inc or 0), "expense": float(exp or 0),
        "balance": float(a.opening_balance or 0) + float(inc or 0) - float(exp or 0),
    }


def bank_names(db: Session) -> list:
    """Имена банков в порядке справочника — для отчётов по банкам."""
    return [r[0] for r in db.query(Bank.name).order_by(Bank.sort_order, Bank.name).all()]


def opening_by_bank(db: Session) -> dict:
    """Стартовые остатки, сложенные по счетам банка: старый bank_balances больше не читаем."""
    return {r[0]: float(r[1] or 0) for r in db.execute(text("""
        SELECT b.name, coalesce(sum(a.opening_balance), 0)
          FROM banks b LEFT JOIN bank_accounts a ON a.bank_id = b.id
         GROUP BY b.name""")).all()}


def banks_out(db: Session, active_only: bool = False) -> list:
    q = db.query(Bank)
    if active_only:
        q = q.filter(Bank.is_active)
    banks = q.order_by(Bank.sort_order, Bank.name).all()
    ids = [b.id for b in banks]
    accounts = (db.query(BankAccount).filter(BankAccount.bank_id.in_(ids or [0]))
                .order_by(BankAccount.sort_order, BankAccount.id).all()) if ids else []
    agg = db.execute(text("""SELECT bank_account_id, coalesce(sum(income), 0), coalesce(sum(expense), 0)
                               FROM operations
                              WHERE status = 'ОПЛАЧЕНО' AND bank_account_id IS NOT NULL
                              GROUP BY bank_account_id""")).all()
    turnover = {r[0]: (float(r[1] or 0), float(r[2] or 0)) for r in agg}
    own_rows = db.query(Counterparty.id, Counterparty.name, Counterparty.inn).filter(
        Counterparty.id.in_([a.own_company_id for a in accounts if a.own_company_id] or [0])).all()
    own = {r[0]: r[1] for r in own_rows}
    inns = {r[0]: r[2] for r in own_rows}
    # Кредитные линии — отдельный контур: они не входят в остаток счёта (остаток =
    # стартовый + оплаченные поступления − оплаченные списания), но банк должен видеть
    # лимит и «выбрано» рядом со счетами. Иначе кредит выглядит потерянным.
    from app.models import CreditLine
    from app.credit_lines import used_of
    credits = (db.query(CreditLine).filter(CreditLine.bank_id.in_(ids or [0]),
                                           CreditLine.is_active.is_(True)).all())
    credit_used = used_of(db, credits) if credits else {}
    credit_by = {}
    for c in credits:
        used = float(credit_used.get(c.id, 0) or 0)
        credit_by.setdefault(c.bank_id, []).append({
            "id": c.id, "limit_amount": float(c.limit_amount or 0),
            "used_amount": used, "free": float(c.limit_amount or 0) - used,
            "as_of": c.as_of.isoformat() if c.as_of else None, "note": c.note,
        })
    by = {}
    for a in accounts:
        by.setdefault(a.bank_id, []).append(_account_out(db, a, turnover, own, inns))

    def by_currency(accs, field):
        out = {}
        for a in accs:
            cur = a["currency"] or "RUB"
            out[cur] = round(out.get(cur, 0) + (a[field] or 0), 2)
        return out

    out = []
    for b in banks:
        accs = by.get(b.id, [])
        totals = {k: by_currency(accs, k) for k in ("balance", "opening_balance", "income", "expense")}
        out.append({
            "id": b.id, "name": b.name, "kind": b.kind, "color": b.color,
            "sort_order": b.sort_order, "is_active": bool(b.is_active),
            "accounts": accs,
            "credit_lines": credit_by.get(b.id, []),
            # Старые поля — в рублях; валюты не складываем, полные суммы — в totals.
            "opening_balance": totals["opening_balance"].get("RUB", 0),
            "income": totals["income"].get("RUB", 0),
            "expense": totals["expense"].get("RUB", 0),
            "balance": totals["balance"].get("RUB", 0),
            "totals": totals,
        })
    return out


def create_bank(db: Session, data: dict, user) -> Bank:
    name = _check_bank_name(db, data.get("name"))
    kind = _s(data.get("kind")) or "bank"
    if kind not in KINDS:
        raise BankError(400, "Тип банка — банк или наличные")
    b = Bank(name=name, kind=kind, color=_check_color(data.get("color") or "#8B93A6"),
             sort_order=int(data.get("sort_order") or 100), is_active=bool(data.get("is_active", True)))
    db.add(b)
    db.flush()
    return b


def update_bank(db: Session, bank: Bank, data: dict, user) -> Bank:
    if "name" in data and _s(data.get("name")) and _s(data.get("name")) != bank.name:
        old = bank.name
        new = _check_bank_name(db, data.get("name"), bank.id)
        bank.name = new
        db.execute(text("UPDATE operations SET bank = :new WHERE bank = :old"), {"new": new, "old": old})
        db.execute(text("UPDATE credit_lines SET bank = :new WHERE bank = :old"), {"new": new, "old": old})
    if "color" in data:
        bank.color = _check_color(data.get("color"))
    if "kind" in data:
        kind = _s(data.get("kind"))
        if kind not in KINDS:
            raise BankError(400, "Тип банка — банк или наличные")
        if kind != bank.kind and db.query(BankAccount).filter(BankAccount.bank_id == bank.id).first():
            raise BankError(409, "У банка уже есть счета — тип не меняется")
        bank.kind = kind
    if "sort_order" in data:
        bank.sort_order = int(data.get("sort_order") or 100)
    if "is_active" in data:
        bank.is_active = bool(data.get("is_active"))
    bank.updated_at = datetime.utcnow()
    return bank


def create_account(db: Session, bank: Bank, data: dict, user) -> BankAccount:
    out = _validate_account(db, data, bank)
    a = BankAccount(bank_id=bank.id, created_at=datetime.utcnow())
    for k, v in out.items():
        setattr(a, k, v)
    if not db.query(BankAccount).filter(BankAccount.bank_id == bank.id).first():
        a.is_primary = True
    if a.is_primary:
        db.query(BankAccount).filter(BankAccount.bank_id == bank.id).update({BankAccount.is_primary: False})
        db.flush()
    db.add(a)
    db.flush()
    _after_save(db, bank, a)
    db.flush()
    return a


ACCOUNT_FIELDS = ("name", "kind", "currency", "own_company_id", "opening_balance", "rs", "bik",
                  "bank_full_name", "bank_city", "ks", "comment", "is_primary", "export_payments",
                  "is_active", "sort_order")


def update_account(db: Session, account: BankAccount, data: dict, user) -> BankAccount:
    bank = db.get(Bank, account.bank_id)
    merged = {k: getattr(account, k) for k in ACCOUNT_FIELDS}
    merged.update({k: v for k, v in data.items() if k in ACCOUNT_FIELDS})
    out = _validate_account(db, merged, bank, account)
    was_primary = account.is_primary
    for k, v in out.items():
        setattr(account, k, v)
    account.updated_at = datetime.utcnow()
    if was_primary and not account.is_active:
        account.is_primary = False
    db.flush()
    _after_save(db, bank, account)
    db.flush()
    return account
