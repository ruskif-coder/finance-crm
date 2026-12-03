# -*- coding: utf-8 -*-
"""«Пересобрать пакет» админом (03.12.2026, Д3 плана «пустые мастер-сделки»): состав меняется, ДС пересобираются.

Поломки, которые ловит набор: пересборка теряет номер выпущенного ДС; состав не меняется или меняется наполовину
(сделки пакета и строки ДС расходятся); пересборка проходит без причины, при документах в 1С или когда сделка чужая.
Пакет собирается здесь же, без «Отправить в ДО»: сверка сделок замораживается напрямую, поэтому тест не зависит от
того, какие РК и площадки есть на стенде. Транзакция откатывается."""
import pytest
from sqlalchemy import text

import app.model_registry  # noqa: F401
from app.final_recon import closing as CL
from app.master_deal import package as PK
from app.master_deal import rebuild as RB
from app.master_deal import service as MS
from app.master_deal import status as ST
from app.master_deal import to_annex as TA
from app.master_deal.models import MasterDeal, MasterDealItem
from app.models import Contract, User
from app.sales.models import SalesAnnex, SalesDeal


class _U:
    id = None
    name = "тест"


def _db():
    from app.database import SessionLocal
    return SessionLocal()


@pytest.fixture
def env(monkeypatch):
    """Две сделки одного договора и месяца с медиапланом и шаблоном ДС; сверка заморожена вручную."""
    from app.annex_tpl import document as tpl_doc
    from app.routers import annexes as AX
    real = AX.tpl_assemble
    monkeypatch.setattr(AX, "tpl_assemble", lambda *a, **k: {**real(*a, **k), "missing": []})   # подписант — не тема теста
    db = _db()
    ids = [r[0] for r in db.execute(text("""
        SELECT d.id FROM sales_deals d
          JOIN sales_media_plans mp ON mp.deal_id = d.id AND mp.status <> 'rejected'
          JOIN sales_media_plan_rows r ON r.plan_id = mp.id AND r.unit_price > 0 AND r.volume > 0
         WHERE d.period_from IS NOT NULL AND NOT EXISTS (SELECT 1 FROM master_deal_items i WHERE i.deal_id = d.id)
         GROUP BY d.id ORDER BY d.id DESC LIMIT 2""")).fetchall()]
    if len(ids) < 2:
        db.close()
        pytest.skip("на стенде нет двух сделок с медиапланом вне пакетов")
    c = next((x for x in db.query(Contract).order_by(Contract.id) if tpl_doc.resolve(db, x)[0] is not None), None)
    if c is None:
        db.close()
        pytest.skip("на стенде нет договора с шаблоном ДС")
    deals = [db.get(SalesDeal, i) for i in ids]
    for i, d in enumerate(deals):
        d.ord_final_contract_id, d.period_from = c.id, deals[0].period_from
        CL.set_mode(db, d, "plan", None, _U(), privileged=True)
        CL.confirm(db, d, True, _U())
        CL.freeze(db, d, _U())                       # «сверка завершена» без перехода стадии
    db.flush()
    u = db.query(User).filter(User.is_active == 1).first()
    try:
        yield db, deals, c, u
    finally:
        db.rollback()
        db.close()


def _pack_with_ds(db, contract, deals, *, confirm=False):
    from app.routers import annexes as AX
    m = MasterDeal(code="M-TEST-RBL", contract_id=contract.id, period=MS.period_of(deals[0]), status=ST.DRAFT)
    db.add(m)
    db.flush()
    for d in deals:
        db.add(MasterDealItem(master_deal_id=m.id, deal_id=d.id))
    db.flush()
    PK.save_settings(db, m, {"addons_mode": "together", "bonus_addons": "hide"}, None)
    # Номер задаём сами — от нумерации договора на снимке стенда тест не зависит
    m.start_no = max([getattr(contract, "annex_start_no", 0) or 0] + [x["no"] for x in PK.issued(db, contract.id)])
    db.flush()
    made = TA.create(db, m, None)
    db.flush()
    main = next(x for x in made if x["kind"] == "main")
    a = db.get(SalesAnnex, main["id"])
    if confirm:
        AX.confirm_one(db, a, AX.ConfirmIn(), None)
        db.flush()
    return m, a


def test_rebuild_changes_composition_and_keeps_the_number(env):
    db, deals, c, u = env
    m, a = _pack_with_ds(db, c, [deals[0]], confirm=True)
    no, amount = a.no, a.total_amount
    assert no is not None
    out = RB.rebuild(db, m, [deals[0].id, deals[1].id], "в пакет пришла вторая сделка", u)
    db.flush()
    assert out["mode"] == "rebuilt" and set(out["deals"]) == {deals[0].code, deals[1].code}
    assert a.no == no, "номер выпущенного ДС не меняется"
    assert a.total_amount != amount, "сумма ДС пересчитана под новый состав"
    assert [i.deal_id for i in db.query(MasterDealItem).filter_by(master_deal_id=m.id)] == [deals[0].id, deals[1].id]
    rows = {r["deal_id"] for r in (a.rows or [])}
    assert deals[1].id in rows, "строки ДС описывают новую сделку"
    alloc = {r[0] for r in db.execute(text("SELECT deal_id FROM sales_deal_annex_allocation WHERE annex_id = :a"),
                                      {"a": a.id}).fetchall()}
    assert alloc == {deals[0].id, deals[1].id}, "разнесение по сделкам переписано"


def test_rebuild_needs_a_reason(env):
    db, deals, c, u = env
    m, _ = _pack_with_ds(db, c, [deals[0]])
    with pytest.raises(MS.MasterError) as e:
        RB.rebuild(db, m, [deals[0].id], "   ", u)
    assert e.value.status == 400


def test_rebuild_refuses_when_documents_are_in_1c(env):
    db, deals, c, u = env
    m, _ = _pack_with_ds(db, c, [deals[0]])
    db.execute(text("UPDATE master_deal_upds SET onec_at = now() WHERE master_deal_id = :m"), {"m": m.id})
    db.flush()
    with pytest.raises(MS.MasterError) as e:
        RB.rebuild(db, m, [deals[0].id, deals[1].id], "вторая сделка", u)
    assert "1С" in e.value.message


def test_rebuild_refuses_a_foreign_deal(env):
    db, deals, c, u = env
    m, _ = _pack_with_ds(db, c, [deals[0]])
    other = db.execute(text("SELECT id FROM sales_deals WHERE ord_final_contract_id <> :c ORDER BY id LIMIT 1"),
                       {"c": c.id}).scalar()
    if other is None:
        pytest.skip("на стенде нет сделки другого договора")
    with pytest.raises(MS.MasterError):
        RB.rebuild(db, m, [deals[0].id, other], "чужая сделка", u)
