# -*- coding: utf-8 -*-
"""Карточка мастер-сделки — одна сборка для экрана пакета, расхлопа реестра и ответа каждой ручки после действия.
`deals` — сделки пакета, уже проверенные на область видимости пользователя (их отбирает роутер)."""
from typing import Optional

from sqlalchemy.orm import Session

from app.master_deal import docs as MDOC
from app.master_deal import scope as SC
from app.master_deal import service as MS
from app.master_deal import start as SP
from app.master_deal import status as MST
from app.master_deal import to_annex as TA


def _who(db: Session, uid) -> Optional[str]:
    from app.models import User
    u = db.get(User, uid) if uid else None
    return (u.name or u.email) if u else None


def _at(v):
    return v.isoformat(timespec="seconds") if v else None


def _rejected_details(db: Session, m) -> list:
    """Отклонённые документы с причиной из журнала: бухгалтеру нужна не только фамилия документа."""
    from app.master_deal import doc_sign as DS
    from app.master_deal import issue as IS
    out = []
    for d in IS.docs(db, m):
        if getattr(d, "sign_state", None) != DS.REJECTED:
            continue
        rows = DS.history(db, d)
        last = next((r for r in reversed(rows) if r.get("state") == DS.REJECTED), None)
        out.append({"label": DS.label(d), "kind": "ДС" if DS.is_annex(d) else "УПД",
                    "annex_id": d.id if DS.is_annex(d) else None,
                    "reason": (last or {}).get("reason") or "причина не указана",
                    "at": (last or {}).get("at"), "signer": (last or {}).get("who")})
    return out


def issue(db: Session, m) -> dict:
    """Выставление: канал договора, бумага ли пакет, сводка подписи по документам, когда документы последний раз уходили
    клиенту и срок ожидания подписанных. Отметки — у документов (`docs`), не у пакета (02.11.2026)."""
    from app.master_deal import issue as IS
    return {"channel": MST.channel_of(db, m), "paper": MST.is_paper(db, m), "summary": IS.state(db, m),
            "rejected": IS.rejected(db, m), "rejected_details": _rejected_details(db, m),
            "last_sent_at": _at(IS.last_sent_at(db, m)), "due_days": IS.due_days(db),
            "start": {"issued_at_start": bool(m.issued_at_start), "phase": SP.in_start_phase(db, m)}}


def _deals(db: Session, deals: list, fin: bool, special: bool = False, plan_only: bool = False) -> tuple:
    from app.final_recon import closing as CL
    from app.master_deal import efficiency as EF
    from app.sales.catalog import Catalog
    from app.sales import annex as annex_mod
    from app.sales.models import SalesService
    cat = Catalog(db)
    ids = {d.service_id for d in deals if d.service_id}
    svc = {s.id: s.name for s in db.query(SalesService).filter(SalesService.id.in_(ids or [0]))}
    out, eff = [], []
    for d in deals:
        st = CL.compute(db, d, plan_only=plan_only)      # ДС на старте — суммы по МП, как раскладка (02.11.2026)
        if fin:
            eff.append(EF.row(d.code, st, EF.estimate(db, d.id)))
        stg = cat.by_id.get(d.our_stage_id)
        out.append({"id": d.id, "code": d.code, "title": d.title, "stage": stg.name if stg else None,
                    "brand": annex_mod.deal_brand(db, [d.id]), "service": svc.get(d.service_id),
                    "verdict": st["verdict"], "mode": st["mode"], "total_net": st["total_net"], "total_gross": st["total_gross"],
                    "price": MDOC.deal_price(db, d.id), **MS.deal_status(db, d)})
    if not fin:
        return out, None
    res = {"rows": eff, "total": EF.total(eff)}
    return out, (EF.with_full(db, deals, res) if special else res)


def _edo_draft(db: Session, m):
    """Локальный черновик конверта (шаг 4): id, вид, документы; отправленного не показываем."""
    from app.edo.models import EdoDocument, EdoMessage
    from app.edo.service import markup_label
    msg = (db.query(EdoMessage).filter(EdoMessage.master_deal_id == m.id, EdoMessage.state == "черновик")
           .order_by(EdoMessage.id.desc()).first())
    if msg is None:
        return None
    docs = db.query(EdoDocument).filter(EdoDocument.message_id == msg.id).order_by(EdoDocument.id).all()
    return {"id": msg.id, "kind": msg.kind, "documents": len(docs), "message_id": msg.message_id,
            "remote": bool(msg.message_id),
            "items": [{"kind": d.kind, "label": markup_label(d.kind, d.markup or {})} for d in docs]}


def _edo_sent(db: Session, m):
    """Последнее отправленное сообщение: после нашей подписи ждём подпись контрагента."""
    from app.edo.models import EdoDocument, EdoMessage
    from app.edo import locks
    # Полностью аннулированные/отклонённые сообщения — история: после перевыпуска
    # они не должны блокировать повторную выгрузку и показывать «ждём контрагента».
    msgs = (db.query(EdoMessage).filter(EdoMessage.master_deal_id == m.id, EdoMessage.state == "отправлен")
            .order_by(EdoMessage.id.desc()).all())
    msg = next((x for x in msgs if locks.message_has_live_docs(db, x)), None)
    if msg is None:
        return None
    docs = db.query(EdoDocument).filter(EdoDocument.message_id == msg.id).all()
    return {"id": msg.id, "message_id": msg.message_id, "sent_at": _at(msg.sent_at),
            "documents": len(docs)}


def _edo_docs(db: Session, m):
    from app.edo.models import EdoDocument, EdoMessage
    from app.edo.service import markup_label
    msg = (db.query(EdoMessage).filter(EdoMessage.master_deal_id == m.id,
                                       EdoMessage.message_id.isnot(None),
                                       EdoMessage.state.in_(("черновик", "отправлен")))
           .order_by(EdoMessage.id.desc()).first())
    if msg is None:
        return []
    return [{"id": d.id, "kind": d.kind, "label": markup_label(d.kind, d.markup or {}) or d.kind,
             "state": d.state, "entity_id": d.entity_id}
            for d in db.query(EdoDocument).filter(EdoDocument.message_id == msg.id).order_by(EdoDocument.id).all()]


def _edo_configured() -> bool:
    try:
        from app.edo.client import config
        return bool(config()["configured"])
    except Exception:  # noqa: BLE001 — экран не должен падать из-за конфигурации ЭДО
        return False


def _revert_targets(db: Session, m) -> list:
    from app.master_deal import revert as RV
    return RV.targets(db, m)


def _may_refresh(m) -> bool:
    from app.master_deal import revert as RV
    return RV.may_refresh(m)


def _unconfirmed(db: Session, m) -> int:
    from app.master_deal import revert as RV
    return RV.unconfirmed(db, m)


def card(db: Session, m, user, deals: list) -> dict:
    from app.master_deal import layout as LY
    from app.master_deal import package as PK
    from app.master_deal import primary as PR
    from app.models import Contract, Counterparty
    c = db.get(Contract, m.contract_id)
    payer = db.get(Counterparty, m.payer_counterparty_id) if m.payer_counterparty_id else None
    start = SP.in_start_phase(db, m)
    out_deals, eff = _deals(db, deals, SC.can_finance(db, user), SC.can_special(db, user), plan_only=start)
    lay = LY.layout(db, m)
    issued_list = PK.issued(db, m.contract_id)
    return {
        "id": m.id, "code": m.code, "status": m.status, "period": m.period,
        # Вид документа по договору — панели сборки: выбирается при первой сборке со стартовым номером (31.10.2026).
        "contract": {"id": c.id, "number": c.contract_number, "date": c.contract_date,
                     "annex_word": getattr(c, "annex_word", None)} if c else None,
        "payer": {"id": payer.id, "name": payer.name, "inn": payer.inn} if payer else None,
        "deals": out_deals, "deals_total_net": round(sum((d["total_net"] or 0) for d in out_deals), 2),
        **({"efficiency": eff} if eff is not None else {}),
        # Пакет со стартовым ДС — одна сделка, без объединения (02.11.2026) — пока ДС на старте не выпущен: до этого
        # он обычный черновик и принимает сделки, становясь закрывающим (03.12.2026, M-0065). Пустой обычный пакет
        # принимает сделки всегда — это и есть «переиспользовать пустую мастер-сделку» (Д1 плана 03.12.2026).
        "candidates": PK.candidates(db, m) if PK.may_fill(db, m) else [], "settings": LY.settings_of(m),
        "issued_at_start": bool(m.issued_at_start),
        "start_open": SP.may_join(db, m),
        "may_fill": PK.may_fill(db, m),
        # Пустой пакет можно расформировать (03.12.2026): только админу и только когда в нём нет ничего, кроме ДС.
        "may_disband": PK.may_disband(db, m) and getattr(getattr(user, "role", None), "key", None) == "admin",
        # Осиротевшие ДС договора (пакет расформирован): «взять документ» или «взять номер» (03.12.2026, Д2).
        "orphans": PK.orphans(db, m) if m.status == MST.DRAFT else [],
        # Пересборка состава админом (Д3): ДС пересобираются с теми же номерами, причина обязательна.
        "may_rebuild": (m.status != MST.ARCHIVE and getattr(getattr(user, "role", None), "key", None) == "admin"),
        "saved": {"by": _who(db, m.saved_by), "at": m.updated_at} if m.saved_by else None,
        "start_no": m.start_no, "start_no_auto": PK.effective_start_no(db, m) if m.start_no is None else None,
        "issued": issued_list, "last_issued": max((x["no"] for x in issued_list), default=None),
        "issued_ds": PK.issued_ds(db, m), "prev": PK.prev(db, m), "layout": lay,
        # На старте сверку не ждут — ДС на план (02.11.2026); плашка «пока сверка не завершена» ему не про то.
        "gate": {"ok": True, "wait": []} if start else MS.gate(db, m),
        "annexes": TA.annexes_of(db, m), "upds": TA.upds_of(db, m), "primary": None if start else PR.info(db, m, lay["total_gross"]),
        "to_annex_why": TA.ready(db, m) if m.status == MST.DRAFT else [],
        # Журнал пакета — целиком (до 200 записей): в расхлопе реестра он листается
        # внутри высоты центрального блока, а не обрезается до трёх строк (15.12.2026).
        "issue": issue(db, m), "docs": MDOC.build(db, m), "events": MDOC.events(db, m, limit=200),
        "edo_draft": _edo_draft(db, m), "edo_sent": _edo_sent(db, m), "edo_docs": _edo_docs(db, m), "edo_configured": _edo_configured(),
        "sequence": list(MST.sequence(db, m)), "step": MST.row_step(db, m), "status_label": MST.label(db, m),
        "todo": MST.todo(db, m), "status_actions": MST.actions(db, m, user), "statuses": list(MST.STATUSES),
        "revert_targets": _revert_targets(db, m), "unconfirmed": _unconfirmed(db, m), "may_refresh": _may_refresh(m),
    }
