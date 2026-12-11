# -*- coding: utf-8 -*-
"""Селектор «смотреть чужого»: новый продавец без сделок тоже должен быть в списке.

До 11.12.2026 список брал только `SalesRep`, уже встречавшихся в сделках. Влад Дяченко
(Сейлз, 0 сделок) не появлялся, и первую сделку ему назначить было нельзя.
"""
import app.model_registry  # noqa: F401
from app.database import SessionLocal
from app.models import Role, User
from app.routers.sales_dashboard import list_reps
from app.sales.models import SalesDeal, SalesRep


def test_active_seller_without_deals_is_in_sales_reps():
    db = SessionLocal()
    try:
        admin = (db.query(User).filter(User.is_active == 1, User.role.has(key="admin"))
                 .order_by(User.id).first())
        if admin is None:
            return
        rep = (db.query(SalesRep)
               .join(User, User.id == SalesRep.user_id)
               .join(Role, Role.id == User.role_id)
               .filter(SalesRep.is_active.is_(True), User.is_active == 1,
                       Role.staff_group == "seller",
                       ~db.query(SalesDeal.id).filter(SalesDeal.sales_rep_id == SalesRep.id).exists())
               .first())
        if rep is None:
            return
        out = list_reps(role="sales", db=db, current_user=admin)
        assert rep.id in {x["id"] for x in out["items"]}
    finally:
        db.close()
