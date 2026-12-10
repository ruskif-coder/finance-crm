from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import text
from app.audit import log_action
from app.database import get_db
from app.models import Counterparty, CreditLine, User, Operation
from app.permissions import require_permission
from sqlalchemy import func
from pydantic import BaseModel
from typing import Optional
from datetime import date, datetime

router = APIRouter()

BANKS = ['АльфаБанк', 'ОПТ Банк', 'Совкомбанк', 'Наличные']

class BankBalanceUpdate(BaseModel):
    bank: str
    opening_balance: float

class CompanyRequisitesUpdate(BaseModel):
    bank: str
    company_name: Optional[str] = None
    inn: Optional[str] = None
    kpp: Optional[str] = None
    rs: Optional[str] = None
    bik: Optional[str] = None
    bank_full_name: Optional[str] = None
    bank_city: Optional[str] = None
    ks: Optional[str] = None

@router.get("/bank-balances")
def get_bank_balances(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("settings_balances", "view"))
):
    # Стартовые остатки + реквизиты компании + привязка к юрлицу
    rows = db.execute(text("""
        SELECT bb.bank, bb.opening_balance,
               bb.company_name, bb.inn, bb.kpp, bb.rs, bb.bik, bb.bank_full_name, bb.bank_city, bb.ks,
               bb.own_company_id,
               cp.name AS own_company_name
        FROM bank_balances bb
        LEFT JOIN counterparties cp ON cp.id = bb.own_company_id
        ORDER BY bb.bank
    """)).fetchall()
    opening = {r.bank: r.opening_balance for r in rows}

    # Обороты из операций
    ops = db.query(
        Operation.bank,
        func.sum(Operation.income).label("income"),
        func.sum(Operation.expense).label("expense"),
    ).filter(Operation.status == 'ОПЛАЧЕНО').group_by(Operation.bank).all()

    turnover = {r.bank: {'income': r.income or 0, 'expense': r.expense or 0} for r in ops}

    # Реквизиты компании по банкам
    req_map = {r.bank: r for r in rows}

    result = []
    total_balance = 0
    for bank in BANKS:
        ob = opening.get(bank, 0)
        inc = turnover.get(bank, {}).get('income', 0)
        exp = turnover.get(bank, {}).get('expense', 0)
        balance = ob + inc - exp
        total_balance += balance
        rq = req_map.get(bank)
        result.append({
            'bank': bank,
            'opening_balance': ob,
            'total_income': inc,
            'total_expense': exp,
            'balance': balance,
            # реквизиты нашей компании для этого банка (используются в экспорте платёжек)
            'company_name': rq.company_name if rq else None,
            'inn': rq.inn if rq else None,
            'kpp': rq.kpp if rq else None,
            'rs': rq.rs if rq else None,
            'bik': rq.bik if rq else None,
            'bank_full_name': rq.bank_full_name if rq else None,
            'bank_city': rq.bank_city if rq else None,
            'ks': rq.ks if rq else None,
            'own_company_id':   rq.own_company_id if rq else None,
            'own_company_name': rq.own_company_name if rq else None,
        })

    return {'banks': result, 'total_balance': total_balance}

@router.post("/bank-balances")
def update_bank_balance(
    data: BankBalanceUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("settings_balances", "edit"))
):
    # Неизвестный банк раньше отвечал «Остаток обновлён», не записав ничего; и смена
    # остатка, от которой зависят все балансы, не попадала в журнал (аудит 23.09.2026, 2.L7).
    # Экран предлагает банки из BANKS; строки `bank_balances` при этом может не быть
    # (таблица создаётся вне ORM) — тогда её заводим, а не молчим (ревью этапа 8).
    if data.bank not in BANKS:
        raise HTTPException(status_code=400, detail=f"Неизвестный банк: {data.bank}")
    old = db.execute(text("SELECT opening_balance FROM bank_balances WHERE bank = :bank"),
                     {'bank': data.bank}).scalar()
    res = db.execute(text(
        "UPDATE bank_balances SET opening_balance = :balance, updated_at = NOW() WHERE bank = :bank"
    ), {'balance': data.opening_balance, 'bank': data.bank})
    if not res.rowcount:
        db.execute(text("INSERT INTO bank_balances (bank, opening_balance, updated_at) "
                        "VALUES (:bank, :balance, NOW())"),
                   {'balance': data.opening_balance, 'bank': data.bank})
    db.commit()
    log_action(db, current_user, "update_bank_balance", "bank_balance", None,
               f"{data.bank}: {old if old is not None else '—'} → {data.opening_balance}")
    return {"message": "Остаток обновлён"}


@router.put("/company-requisites")
def update_company_requisites(
    data: CompanyRequisitesUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("settings_balances", "edit"))
):
    """Сохраняет реквизиты компании-плательщика для выбранного банка.
    Эти данные используются при экспорте платёжных поручений в Альфа-Банк."""
    if data.bank not in BANKS:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail=f"Неизвестный банк: {data.bank}")

    db.execute(text("""
        UPDATE bank_balances
        SET company_name  = :company_name,
            inn           = :inn,
            kpp           = :kpp,
            rs            = :rs,
            bik           = :bik,
            bank_full_name = :bank_full_name,
            bank_city     = :bank_city,
            ks            = :ks
        WHERE bank = :bank
    """), {
        'company_name':   (data.company_name  or '').strip() or None,
        'inn':            (data.inn           or '').strip() or None,
        'kpp':            (data.kpp           or '').strip() or None,
        'rs':             (data.rs            or '').strip() or None,
        'bik':            (data.bik           or '').strip() or None,
        'bank_full_name': (data.bank_full_name or '').strip() or None,
        'bank_city':      (data.bank_city     or '').strip() or None,
        'ks':             (data.ks            or '').strip() or None,
        'bank':           data.bank,
    })
    db.commit()
    return {"message": "Реквизиты компании сохранены"}


class BankOwnCompanyUpdate(BaseModel):
    bank: str
    own_company_id: Optional[int] = None

@router.patch("/bank-balances/own-company")
def update_bank_own_company(
    data: BankOwnCompanyUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("settings_balances", "edit"))
):
    """Привязывает банковский счёт к своему юрлицу (own_company_id).
    own_company_id = None → отвязать."""
    if data.bank not in BANKS:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail=f"Неизвестный банк: {data.bank}")
    if data.own_company_id is not None:
        cp = db.execute(text(
            "SELECT id, is_own_company FROM counterparties WHERE id = :id"
        ), {'id': data.own_company_id}).fetchone()
        if not cp or not cp.is_own_company:
            from fastapi import HTTPException
            raise HTTPException(status_code=400, detail="Указанный контрагент не является своей организацией")
    db.execute(text(
        "UPDATE bank_balances SET own_company_id = :own_company_id WHERE bank = :bank"
    ), {'own_company_id': data.own_company_id, 'bank': data.bank})
    db.commit()
    return {"message": "Юрлицо для банка обновлено"}


# ── кредитные линии (02.11.2026) ─────────────────────────────────────────────────────────────────────────────────────
# Для «Денег на сегодня» в сводке плана оплат: свободно = лимит − выбрано. С 10.11.2026 «выбрано» считается по оплаченным
# операциям тела кредита с банком-контрагентом линии (`app.credit_lines`); руками — только у линии без контрагента.
# Удаления нет: закрытую линию выключают, история остаётся. Право — то же, что у стартовых остатков.

class CreditLineIn(BaseModel):
    bank: str
    limit_amount: float
    used_amount: float = 0              # только у линии без контрагента; с контрагентом — из операций
    counterparty_id: Optional[int] = None
    as_of: Optional[date] = None
    note: Optional[str] = None
    is_active: bool = True


def _credit_line_out(c: CreditLine, used: float, cp_name: Optional[str] = None) -> dict:
    return {"id": c.id, "bank": c.bank, "limit_amount": c.limit_amount, "used_amount": used,
            "free": (c.limit_amount or 0) - used, "as_of": c.as_of, "note": c.note, "is_active": c.is_active,
            "updated_at": c.updated_at, "counterparty_id": c.counterparty_id, "counterparty_name": cp_name,
            "used_from_operations": bool(c.counterparty_id)}


def _lines_out(db: Session, rows) -> list:
    from app.credit_lines import used_of
    used = used_of(db, rows)
    names = dict(db.query(Counterparty.id, Counterparty.name).filter(Counterparty.id.in_([c.counterparty_id for c in rows if c.counterparty_id] or [0])).all())
    return [_credit_line_out(c, used[c.id], names.get(c.counterparty_id)) for c in rows]


def _check_credit_line(data: CreditLineIn, db: Session):
    from app.banks.models import Bank
    b = db.query(Bank).filter(func.lower(Bank.name) == (data.bank or "").strip().lower()).first()
    if b is None or b.kind == "cash":
        raise HTTPException(status_code=400, detail=f"Кредитная линия — только у банка: {data.bank}")
    if data.limit_amount <= 0:
        raise HTTPException(status_code=400, detail="Лимит должен быть больше нуля")
    if data.counterparty_id is not None and db.get(Counterparty, data.counterparty_id) is None:
        raise HTTPException(status_code=400, detail="Банк-контрагент не найден в реестре")
    if data.counterparty_id is None and (data.used_amount < 0 or data.used_amount > data.limit_amount):
        raise HTTPException(status_code=400, detail="«Выбрано» — от нуля до лимита")
    return b


@router.get("/credit-lines")
def list_credit_lines(db: Session = Depends(get_db),
                      current_user: User = Depends(require_permission("settings_balances", "view"))):
    rows = db.query(CreditLine).order_by(CreditLine.is_active.desc(), CreditLine.id).all()
    return _lines_out(db, rows)


@router.get("/credit-lines/counterparties")
def credit_line_counterparties(db: Session = Depends(get_db),
                               current_user: User = Depends(require_permission("settings_balances", "view"))):
    """Кого можно выбрать банком линии — реестр контрагентов (имя и ИНН), под тем же правом, что сами линии."""
    rows = db.query(Counterparty.id, Counterparty.name, Counterparty.inn).order_by(Counterparty.name).all()
    return [{"id": r.id, "name": r.name, "inn": r.inn} for r in rows]


@router.post("/credit-lines")
def create_credit_line(data: CreditLineIn, db: Session = Depends(get_db),
                       current_user: User = Depends(require_permission("settings_balances", "edit"))):
    bank = _check_credit_line(data, db)
    body = {**data.model_dump(), **({"used_amount": 0} if data.counterparty_id else {})}   # с контрагентом ручное не пишем
    c = CreditLine(**body, bank_id=bank.id, updated_at=datetime.utcnow(), updated_by=current_user.id)
    db.add(c)
    db.commit()
    log_action(db, current_user, "credit_line_create", "credit_line", c.id,
               f"{c.bank}: лимит {c.limit_amount}" + (f", банк-контрагент #{c.counterparty_id}" if c.counterparty_id else f", выбрано {c.used_amount}"))
    return _lines_out(db, [c])[0]


@router.put("/credit-lines/{line_id}")
def update_credit_line(line_id: int, data: CreditLineIn, db: Session = Depends(get_db),
                       current_user: User = Depends(require_permission("settings_balances", "edit"))):
    bank = _check_credit_line(data, db)
    c = db.query(CreditLine).get(line_id)
    if not c:
        raise HTTPException(status_code=404, detail="Кредитная линия не найдена")
    was = f"лимит {c.limit_amount}, контрагент #{c.counterparty_id or '—'}, выбрано {c.used_amount}, {'вкл' if c.is_active else 'выкл'}"
    for k, v in data.model_dump().items():
        if k == "used_amount" and data.counterparty_id:      # заморожено: у линии с контрагентом «выбрано» — из операций
            continue
        setattr(c, k, v)
    c.bank_id = bank.id
    c.updated_at, c.updated_by = datetime.utcnow(), current_user.id
    db.commit()
    log_action(db, current_user, "credit_line_update", "credit_line", c.id,
               f"{c.bank}: {was} → лимит {c.limit_amount}, контрагент #{c.counterparty_id or '—'}, {'вкл' if c.is_active else 'выкл'}")
    return _lines_out(db, [c])[0]
