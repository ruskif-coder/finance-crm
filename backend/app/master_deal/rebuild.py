# -*- coding: utf-8 -*-
"""«Пересобрать пакет» — админская правка состава мастер-сделки с пересчётом ДС (03.12.2026, Д3 плана «пустые мастер-сделки»).

Зачем: в пакете уже есть выпущенный ДС, но состав сделок неверный (лишняя или недостающая сделка). Обычный путь «Вернуть
в раскладку» здесь отказывает — ДС выпущен, а удалять документ нельзя: номер в нём. Поэтому состав меняется на месте, а
ДС пересобираются с ТЕМИ ЖЕ номерами и датами (`annexes.rebuild_frozen`): текст документа обновляется под новый состав,
клиенту нужен новый экземпляр. Это осознанное исключение, поэтому только админ, только с причиной и только пока
документы не ушли в 1С и по ним нет заявок юристу.

Что делает по шагам: проверки → новый состав (сделки того же договора и месяца, не занятые другими пакетами) → раскладка
по новому составу → каждый ДС пакета перезаполняется строками раскладки, разнесение по сделкам и комплекты УПД пишутся
заново → подтверждённые ДС пересобираются и замораживаются с прежним номером."""
from datetime import datetime
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.annex_tpl import document as tpl_doc
from app.master_deal import deal_stages as DST
from app.master_deal import layout as LY
from app.master_deal import service as MS
from app.master_deal import status as ST
from app.master_deal import to_annex as TA
from app.master_deal.models import MasterDeal, MasterDealItem, MasterDealUpd


def _guard(db: Session, m: MasterDeal, reason: Optional[str]) -> None:
    if not (reason or "").strip():
        raise MS.MasterError(400, "Пересборка — с причиной: что не так в составе пакета")
    if m.status == ST.ARCHIVE:
        raise MS.MasterError(409, f"{m.code} в архиве — пересобирать нечего")
    if db.execute(text("SELECT 1 FROM master_deal_upds WHERE master_deal_id = :m AND onec_at IS NOT NULL LIMIT 1"),
                  {"m": m.id}).first():
        raise MS.MasterError(409, "Документы пакета уже в 1С — пересборка изменила бы отправленное")
    legal = db.execute(text("""SELECT count(*) FROM legal_requests l JOIN sales_annexes a ON a.id = l.annex_id
                                WHERE a.master_deal_id = :m"""), {"m": m.id}).scalar() or 0
    if legal:
        raise MS.MasterError(409, "По ДС пакета есть заявки юристу — пересборка изменила бы документ под заявкой")


def _deals(db: Session, deal_ids: list) -> list:
    from app.sales.models import SalesDeal
    out = []
    for i in deal_ids or []:
        d = db.get(SalesDeal, i)
        if d is None:
            raise MS.MasterError(404, f"Сделки {i} нет")
        out.append(d)
    if not out:
        raise MS.MasterError(400, "В пакете должна остаться хотя бы одна сделка")
    return out


def _set_composition(db: Session, m: MasterDeal, deals: list) -> None:
    """Новый состав пакета: сделки того же договора и месяца, не занятые другими пакетами."""
    for d in deals:
        if d.ord_final_contract_id != m.contract_id:
            raise MS.MasterError(409, f"{d.code}: другой доходный договор — в этот пакет нельзя")
        if MS.period_of(d) != m.period:
            raise MS.MasterError(409, f"{d.code}: другой месяц ({MS.period_of(d) or '—'}), пакет — {m.period}")
        other = db.execute(text("""SELECT m.code FROM master_deal_items i JOIN master_deals m ON m.id = i.master_deal_id
                                    WHERE i.deal_id = :d AND i.master_deal_id <> :me LIMIT 1"""),
                           {"d": d.id, "me": m.id}).scalar()
        if other:
            raise MS.MasterError(409, f"{d.code} уже в пакете {other} — сначала уберите её оттуда")
    db.query(MasterDealItem).filter(MasterDealItem.master_deal_id == m.id).delete(synchronize_session=False)
    for d in deals:
        db.add(MasterDealItem(master_deal_id=m.id, deal_id=d.id))
    m.updated_at = datetime.utcnow()
    db.flush()


def rebuild(db: Session, m: MasterDeal, deal_ids: list, reason: str, user=None) -> dict:
    from app.edo import locks
    if locks.package_locked(db, m):
        raise MS.MasterError(409, locks.package_reason(db, m))
    """Пересобрать пакет под новый состав. → {mode, deals, annexes, total}. `commit` — за вызывающим."""
    from app.models import Contract
    from app.sales.models import SalesAnnex
    _guard(db, m, reason)
    deals = _deals(db, deal_ids)
    _set_composition(db, m, deals)
    lay = LY.layout(db, m, with_src=True)
    codes = [d.code for d in deals]
    if not lay["ds"]:
        raise MS.MasterError(409, "Из этого состава ДС не собирается: нет позиций")
    annexes = db.query(SalesAnnex).filter(SalesAnnex.master_deal_id == m.id).order_by(SalesAnnex.id).all()
    if not annexes:                                  # пакет ещё без ДС — обычная сборка, номера возьмутся по договору
        made = TA.create(db, m, user)
        return {"mode": "created", "deals": codes, "annexes": made, "total": lay["total_gross"]}
    kinds_a = sorted(a.kind or "main" for a in annexes)
    kinds_l = sorted(ds["kind"] for ds in lay["ds"])
    if kinds_a != kinds_l:
        raise MS.MasterError(409, f"Состав ДС изменится: в пакете {len(annexes)} ДС ({', '.join(kinds_a)}), по новому "
                                  f"составу {len(lay['ds'])} ({', '.join(kinds_l)}). Такой пакет расформируйте и соберите заново")
    c = db.get(Contract, m.contract_id)
    version, why = tpl_doc.resolve(db, c)
    if version is None:
        raise MS.MasterError(409, why or "У договора не определён шаблон ДС")
    from app import operation_issues as OI
    OI.retire_package(db, m, user, "пакет пересобран под новый состав")   # комплекты уходят по правилу, не молча
    db.query(MasterDealUpd).filter(MasterDealUpd.master_deal_id == m.id).delete(synchronize_session=False)
    pf, pt = TA._bounds(m.period)
    by_kind = {(a.kind or "main"): a for a in annexes}
    out = []
    for ds in lay["ds"]:
        a = by_kind[ds["kind"]]
        a.rows = TA._snapshot(ds)
        a.kind, a.sub_no, a.master_deal_id = ds["kind"], (TA.SUB_ADDONS if ds["kind"] == "addons" else None), m.id
        a.period_from, a.period_to, a.vat_rate = pf, pt, lay["vat_rate"]
        db.flush()
        ids = TA.allocate(db, a, ds, lay["vat_rate"])
        if (a.issue_kind or "fact") != "primary":
            TA.write_kits(db, m, ds, a.id)
        model = tpl_doc.live(db, c, version, a, ids)
        a.total_amount = model["amount"]
        if a.confirmed_at:                           # номер и дата прежние, текст — по новому составу
            from app.routers.annexes import rebuild_frozen
            try:
                rebuild_frozen(db, a, c)
            except Exception as e:                   # HTTPException сборки — понятным отказом пакета
                raise MS.MasterError(getattr(e, "status_code", 409), f"ДС № {a.no} не пересобрался: {getattr(e, 'detail', e)}")
        out.append({"id": a.id, "kind": ds["kind"], "no": a.no, "number": a.number, "gross": a.total_amount})
    if m.status == ST.DRAFT:
        m.status, m.updated_at = ST.AGREE, datetime.utcnow()
    db.flush()
    DST.align(db, m, user)
    return {"mode": "rebuilt", "deals": codes, "annexes": out, "total": lay["total_gross"]}
