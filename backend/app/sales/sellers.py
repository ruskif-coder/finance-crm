# -*- coding: utf-8 -*-
"""Кого показывать в списках ответственных-сейлзов.

Правило владельца (14.12.2026): активные сейлзы видны всегда, даже без сделок;
деактивированный сейлз остаётся в списке, только пока у него есть хотя бы одна
сделка в нетерминальной стадии. Терминальные стадии — `sales_stages.is_terminal`.
"""
from typing import List, Set

from sqlalchemy import or_

from app.models import Role, User
from app.sales.models import SalesDeal, SalesRep, SalesStage


def open_deal_rep_ids(db) -> Set[int]:
    """Профили сейлзов, у которых есть сделка вне терминальной стадии.

    Сделка без нашей стадии (`our_stage_id IS NULL`) считается живой: она ещё не
    прошла лестницу и не должна молча исчезать из списка ответственного.
    """
    rows = (db.query(SalesDeal.sales_rep_id)
            .outerjoin(SalesStage, SalesStage.id == SalesDeal.our_stage_id)
            .filter(SalesDeal.sales_rep_id.isnot(None),
                    or_(SalesDeal.our_stage_id.is_(None),
                        SalesStage.id.is_(None),
                        SalesStage.is_terminal.is_(False)))
            .distinct().all())
    return {r[0] for r in rows}


def _profile_is_active(rep: SalesRep, user_active) -> bool:
    # Профиль можно снять отдельно от учётки и наоборот — деактивированным считаем
    # любой из этих признаков; несвязанный с учёткой профиль живёт по своему флагу.
    if not rep.is_active:
        return False
    return True if user_active is None else bool(user_active)


def available_reps(db, group: str = "seller") -> List[SalesRep]:
    """Активные сейлзы + деактивированные с открытыми сделками.

    `group='seller'` отсекает профили аккаунтов/трафика/паблишеров: они лежат в
    той же таблице `sales_reps`, но в списке продавцов им не место. Профиль без
    привязанной учётки оставляем — это исторический ответственный из Битрикса.
    """
    open_ids = open_deal_rep_ids(db)
    rows = (db.query(SalesRep, User.is_active, Role.staff_group, User.id)
            .outerjoin(User, User.id == SalesRep.user_id)
            .outerjoin(Role, Role.id == User.role_id)
            .all())
    out = []
    for rep, user_active, role_group, user_id in rows:
        if group and user_id is not None and role_group != group:
            continue
        if _profile_is_active(rep, user_active) or rep.id in open_ids:
            out.append(rep)
    return sorted(out, key=lambda r: (r.name or "").lower())


def seller_user_ids(db) -> Set[int]:
    """Учётные записи группы seller для пикеров.

    Активная учётка видна всегда; отключённая — только если её профиль сейлза
    держит открытую сделку. Учётка без профиля и без открытых сделок скрыта.
    """
    open_ids = open_deal_rep_ids(db)
    rows = (db.query(User.id, User.is_active, SalesRep)
            .join(Role, Role.id == User.role_id)
            .outerjoin(SalesRep, SalesRep.user_id == User.id)
            .filter(Role.staff_group == "seller")
            .all())
    allowed = set()
    for uid, user_active, rep in rows:
        if not user_active:
            if rep is not None and rep.id in open_ids:
                allowed.add(uid)
            continue
        if rep is None or _profile_is_active(rep, user_active):
            allowed.add(uid)
    return allowed
