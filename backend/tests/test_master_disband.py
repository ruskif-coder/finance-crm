# -*- coding: utf-8 -*-
"""Расформирование пустой мастер-сделки и осиротевший ДС (03.12.2026, Д1/Д2 плана «пустые мастер-сделки»).

Владелец: «если мы расформировали мастер-сделку, номер ДС остаётся к ней привязан» — поэтому пустой пакет убирается, а
выпущенный ДС остаётся документом договора с пометкой «расформирован»; номер НЕ освобождается (он в документе), но
новая мастер-сделка этого договора может взять этот ДС: документом, если состав совпал, или его номером, если ДС не
подписан. Транзакция откатывается."""
from datetime import datetime

import pytest
from sqlalchemy import text

import app.model_registry  # noqa: F401
from app.master_deal import package as PK
from app.master_deal import service as MS
from app.master_deal import status as ST
from app.master_deal.models import MasterDeal, MasterDealItem
from app.models import Contract
from app.sales.models import SalesAnnex, SalesDeal


@pytest.fixture
def db():
    from app.database import SessionLocal
    s = SessionLocal()
    yield s
    s.rollback()
    s.close()


def _contract(db):
    return db.query(Contract).filter(Contract.counterparty_id.isnot(None)).order_by(Contract.id).first()


def _deal(db, n=0):
    return db.get(SalesDeal, db.execute(text("SELECT id FROM sales_deals ORDER BY id LIMIT 1 OFFSET :n"),
                                       {"n": n}).scalar())


def _next_no(db, c, base):
    return base + (db.execute(text("SELECT count(*) FROM sales_annexes WHERE contract_id = :c"), {"c": c.id}).scalar() or 0)


def _pack(db, *, with_ds=False, with_deal=False):
    """Пакет в черновике: пустой или с одной сделкой, с выпущенным ДС или без. Всё — в транзакции теста."""
    c = _contract(db)
    m = MasterDeal(code="M-TEST-DSB", contract_id=c.id, period="2026-11", status=ST.DRAFT)
    db.add(m)
    db.flush()
    if with_deal:
        db.add(MasterDealItem(master_deal_id=m.id, deal_id=_deal(db).id))
        db.flush()
    annex_id = None
    if with_ds:
        a = SalesAnnex(contract_id=c.id, master_deal_id=m.id, no=_next_no(db, c, 9000), number="ДС № 9000", kind="main",
                       status="подтверждён", confirmed_at=datetime.utcnow(), total_amount=1000.0, rows={"rows": []})
        db.add(a)
        db.flush()
        a.number = f"ДС № {a.no}"
        annex_id = a.id
    db.flush()
    return m, annex_id


def _orphan(db, *, deal, signed=False):
    """Расформированный пакет с одним ДС: осиротевший документ для проверки «взять» (03.12.2026, Д2)."""
    c = _contract(db)
    m = MasterDeal(code="M-TEST-ORP", contract_id=c.id, period="2026-11", status=ST.DRAFT)
    db.add(m)
    db.flush()
    db.add(MasterDealItem(master_deal_id=m.id, deal_id=deal.id))
    db.flush()
    no = _next_no(db, c, 9100)
    a = SalesAnnex(contract_id=c.id, master_deal_id=m.id, no=no, number=f"ДС № {no}", kind="main",
                   status="подтверждён", confirmed_at=datetime.utcnow(), total_amount=1000.0, rows={"rows": []},
                   sign_state="подписан" if signed else None)
    db.add(a)
    db.flush()
    db.execute(text("INSERT INTO sales_deal_annex_allocation (deal_id, annex_id, amount) VALUES (:d, :a, 1000)"),
               {"d": deal.id, "a": a.id})
    db.execute(text("DELETE FROM master_deal_items WHERE master_deal_id = :m"), {"m": m.id})
    db.flush()
    PK.disband(db, m)
    db.flush()
    return a.id, no


def _empty_new(db, deals=()):
    c = _contract(db)
    m = MasterDeal(code="M-TEST-NEW", contract_id=c.id, period="2026-11", status=ST.DRAFT)
    db.add(m)
    db.flush()
    for d in deals:
        db.add(MasterDealItem(master_deal_id=m.id, deal_id=d.id))
    db.flush()
    return m


def test_disband_empty_package_without_ds(db):
    m, _ = _pack(db)
    mid = m.id
    out = PK.disband(db, m)
    db.flush()
    assert out["id"] == mid and not out["detached"] and out["drafts"] == 0
    assert db.get(MasterDeal, mid) is None, "пакет удалён из реестра"


def test_disband_keeps_the_issued_ds_and_marks_it(db):
    m, aid = _pack(db, with_ds=True)
    mid = m.id
    out = PK.disband(db, m)
    db.flush()
    assert [x["id"] for x in out["detached"]] == [aid]
    row = db.execute(text("SELECT master_deal_id, dissolved_master, no FROM sales_annexes WHERE id = :i"),
                     {"i": aid}).mappings().first()
    assert row["master_deal_id"] is None, "ДС отвязан от пакета"
    assert row["dissolved_master"] == "M-TEST-DSB", "в реестре видно, что пакет расформирован"
    assert row["no"] is not None, "номер остаётся за документом"
    assert db.get(MasterDeal, mid) is None


def test_take_the_orphan_document_when_composition_matches(db):
    """ДС вернулся в новый пакет документом: состав совпал, номер не меняется, пометка «расформирован» снята."""
    d = _deal(db)
    aid, no = _orphan(db, deal=d)
    m = _empty_new(db, [d])
    assert [o["id"] for o in PK.orphans(db, m)] == [aid]
    assert PK.orphans(db, m)[0]["attachable"] is True
    out = PK.take_ds(db, m, aid, None)
    db.flush()
    assert out == {"mode": "document", "no": no, "number": f"ДС № {no}"}
    row = db.execute(text("SELECT master_deal_id, dissolved_master, no FROM sales_annexes WHERE id = :i"),
                     {"i": aid}).mappings().first()
    assert row["master_deal_id"] == m.id and row["dissolved_master"] is None and row["no"] == no


def test_take_the_number_when_the_orphan_is_unsigned_and_foreign(db):
    """ДС не подписан, сделки чужие — берём номер: старый документ аннулируется, пакет получает тот же номер."""
    a, b = _deal(db, 0), _deal(db, 1)
    aid, no = _orphan(db, deal=a)
    m = _empty_new(db, [b])
    out = PK.take_ds(db, m, aid, None)
    db.flush()
    assert out["mode"] == "number" and out["no"] == no and m.start_no == no - 1
    row = db.execute(text("SELECT no, number, master_deal_id FROM sales_annexes WHERE id = :i"), {"i": aid}).mappings().first()
    assert row["no"] is None and "аннулирован" in row["number"] and row["master_deal_id"] is None


def test_signed_orphan_of_foreign_deals_cannot_be_taken(db):
    a, b = _deal(db, 0), _deal(db, 1)
    aid, _ = _orphan(db, deal=a, signed=True)
    m = _empty_new(db, [b])
    with pytest.raises(MS.MasterError) as e:
        PK.take_ds(db, m, aid, None)
    assert "подписан" in e.value.message


def test_disband_refuses_a_package_with_deals(db):
    m, _ = _pack(db, with_deal=True)
    with pytest.raises(MS.MasterError) as e:
        PK.disband(db, m)
    assert "сделк" in e.value.message and db.get(MasterDeal, m.id) is not None


def test_disband_refuses_not_draft(db):
    m, _ = _pack(db)
    m.status = ST.AGREE
    db.flush()
    with pytest.raises(MS.MasterError) as e:
        PK.disband(db, m)
    assert "черновик" in e.value.message


def test_empty_package_takes_a_deal(db):
    """Д1: пустой обычный пакет принимает сделку — это и есть «переиспользовать пустую мастер-сделку»."""
    m, _ = _pack(db)
    d = _deal(db)
    assert PK.may_fill(db, m)
    MS.attach(db, d, m, None)
    db.flush()
    assert db.query(MasterDealItem).filter_by(master_deal_id=m.id).count() == 1
