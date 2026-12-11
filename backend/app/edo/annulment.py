# -*- coding: utf-8 -*-
"""Заявки на аннулирование по выбранным документам (09.12.2026).

`only` — только отозвать; `return_1c` — после подтверждения вернуть в работу.
Пока Диадок не подтвердил аннулирование, повторная выгрузка запрещена.
"""
from datetime import datetime

from sqlalchemy.orm import Session

from app.edo import state as S
from app.edo.models import EdoAnnulment, EdoDocument, EdoMessage
from app.master_deal import status as ST

PENDING = ("ждёт подписи", "ждёт аннулирования")
CONFIRMED = "подтверждено"


def _docs(db: Session, m, ids: list) -> list:
    if not ids:
        return []
    return (db.query(EdoDocument).join(EdoMessage, EdoMessage.id == EdoDocument.message_id)
            .filter(EdoDocument.id.in_(ids), EdoMessage.master_deal_id == m.id).all())


def pending(db: Session, m):
    return (db.query(EdoAnnulment)
            .filter(EdoAnnulment.master_deal_id == m.id, EdoAnnulment.state.in_(PENDING))
            .order_by(EdoAnnulment.id.desc()).first())


def _pending_view(p):
    if p is None:
        return None
    return {"id": p.id, "state": p.state, "mode": p.mode, "documents": len(p.document_ids or []),
            "created_at": p.created_at.isoformat() if p.created_at else None}


def options(db: Session, m) -> dict:
    """Что можно отозвать: ДС и УПД последнего живого сообщения, с причиной запрета."""
    from app.edo.service import markup_label
    msg = (db.query(EdoMessage).filter(EdoMessage.master_deal_id == m.id,
                                       EdoMessage.message_id.isnot(None),
                                       EdoMessage.state == "отправлен")
           .order_by(EdoMessage.id.desc()).first())
    if msg is None:
        msg = (db.query(EdoMessage).filter(EdoMessage.master_deal_id == m.id,
                                           EdoMessage.state == "черновик")
               .order_by(EdoMessage.id.desc()).first())
    if msg is None:
        return {"documents": [], "pending": _pending_view(pending(db, m)), "message": None, "draft": False}
    docs = db.query(EdoDocument).filter(EdoDocument.message_id == msg.id,
                                        EdoDocument.kind.in_((S.DOC_DS, S.DOC_UPD))).order_by(EdoDocument.id).all()
    out = []
    live = pending(db, m)
    for d in docs:
        why = ""
        if msg.state == "черновик":
            why = "черновик — сначала удалите его"
        elif live is not None:
            why = "аннулирование уже идёт"
        elif d.state == S.DOC_ANNULLED:
            why = "уже аннулирован"
        elif d.state == S.DOC_ANNUL_WAIT:
            why = "аннулирование уже идёт"
        elif not d.entity_id:
            why = "нет EntityId — сначала проверьте статусы"
        out.append({"id": d.id, "kind": d.kind, "label": markup_label(d.kind, d.markup or {}) or d.kind,
                    "state": d.state, "signed": d.state == S.DOC_SIGNED, "entity_id": d.entity_id,
                    "can_annul": not why, "why": why})
    return {"documents": out, "pending": _pending_view(pending(db, m)), "message": msg.message_id,
            "draft": msg.state == "черновик"}



def cancel(db: Session, m, annulment_id: int) -> dict:
    """Отменить ещё не подписанную заявку и вернуть документы в выбор.

    Заявка «ждёт подписи» — это только намерение: XML ещё не ушёл в Диадок.
    После отправки подписи состояние станет «ждёт аннулирования», и отменять
    её здесь уже нельзя.
    """
    row = (db.query(EdoAnnulment)
           .filter(EdoAnnulment.id == annulment_id, EdoAnnulment.master_deal_id == m.id)
           .first())
    if row is None:
        raise ValueError("заявка не найдена")
    if row.state != PENDING[0]:
        raise ValueError("заявка уже отправлена в Диадок — отменить нельзя")
    for d in _docs(db, m, row.document_ids or []):
        if d.state == S.DOC_ANNUL_WAIT:
            d.annul_state = None
            d.annul_initiator = None
    row.state = "отменено"
    db.flush()
    return {"id": row.id, "state": row.state}


def create(db: Session, m, user, document_ids: list, mode: str, reason: str,
           agreement: bool = False) -> dict:
    docs = _docs(db, m, list(document_ids or []))
    if not docs:
        raise ValueError("не выбраны документы пакета")
    if any(d.kind not in (S.DOC_DS, S.DOC_UPD) for d in docs):
        raise ValueError("аннулировать можно только ДС и УПД")
    if any(d.state not in (S.DOC_DELIVERED, S.DOC_SIGNED, S.DOC_REJECTED) for d in docs):
        raise ValueError("в выбранных документах есть черновик или уже аннулированный")
    if any(d.state == S.DOC_SIGNED for d in docs) and not agreement:
        raise ValueError("R3: контрагент уже подписал — аннулирование только по соглашению")
    live = pending(db, m)
    if live is not None:
        return {"id": live.id, "state": live.state, "existing": True}
    msg_id = docs[0].message_id
    row = EdoAnnulment(master_deal_id=m.id, message_id=msg_id,
                       document_ids=[d.id for d in docs], mode=mode, state=PENDING[0],
                       reason=(reason or "").strip(), agreement=bool(agreement),
                       created_by=getattr(user, "id", None))
    db.add(row)
    for d in docs:
        d.annul_state = "аннулирование ждёт"
        d.annul_initiator = "мы"
    db.flush()
    return {"id": row.id, "state": row.state, "existing": False}


def confirm_for_doc(db: Session, doc, user=None) -> None:
    """Синхронизация увидела аннулирование: если вся заявка закрыта, пакет ждёт перевыпуска/1С."""
    if doc is None or doc.state != S.DOC_ANNULLED:
        return
    from app.master_deal.models import MasterDeal
    msg = db.get(EdoMessage, doc.message_id)
    m = db.get(MasterDeal, msg.master_deal_id) if msg is not None else None
    if m is None:
        return
    rows = (db.query(EdoAnnulment)
            .filter(EdoAnnulment.master_deal_id == m.id, EdoAnnulment.state.in_(PENDING)).all())
    for row in rows:
        docs = _docs(db, m, row.document_ids or [])
        if docs and all(d.state == S.DOC_ANNULLED for d in docs):
            row.state = CONFIRMED
            row.confirmed_at = datetime.utcnow()
            all_docs = (db.query(EdoDocument).join(EdoMessage, EdoMessage.id == EdoDocument.message_id)
                        .filter(EdoMessage.master_deal_id == m.id,
                                EdoDocument.kind.in_((S.DOC_DS, S.DOC_UPD))).all())
            full = bool(all_docs) and all(d.state == S.DOC_ANNULLED for d in all_docs)
            if full and row.mode == "return_1c":
                # Возврат делаем из СТАРОГО статуса: из «ждём 1С» назад уже нельзя.
                from app.master_deal import revert as RV
                try:
                    db.flush()
                    RV.revert(db, m, ST.WAIT_1C, user, row.reason or "аннулирование в ЭДО")
                    RV._reissue_ds(db, m, user, row.reason or "аннулирование в ЭДО")
                except Exception as e:  # noqa: BLE001 — аннулирование уже состоялось; ошибку покажем
                    m.status, m.updated_at = ST.WAIT_REDO, datetime.utcnow()
                    row.error = f"аннулировано, но возврат не выполнен: {e}"
            else:
                m.status = ST.WAIT_REDO
                m.updated_at = datetime.utcnow()
