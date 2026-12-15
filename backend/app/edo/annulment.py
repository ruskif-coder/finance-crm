# -*- coding: utf-8 -*-
"""Единый жизненный цикл аннулирования ЭДО.

Правила живут ЗДЕСЬ, а не в роутерах, `service.py` и `sync.py` по кусочкам:

    заявка (ждёт аннулирования)
        → sync увидел «аннулирован» (подтверждено)
        → return_agree: ДС пересобрать, пакет в «согласование»
        → return_1c:    пакет в «ждём 1С»
        → only:         пакет в «ждём перевыпуска», если выбраны не все живые документы

Заявка `EdoRequest(kind='аннулировать')` создаётся на КАЖДЫЙ выбранный документ и связана
с `EdoAnnulment` через `annulment_id`. Одно действие — одна заявка на документ, один
аннуляционный пакет. Отмена заявки и отмена аннулирования — одна и та же операция.

Границы:
  · «живые» документы — только сообщения `черновик` и `отправлен`; удалённые сообщения
    остаются историей и не мешают завершению;
  · пока в живом контуре есть неаннулированный ДС/УПД (включая черновик), пакет НЕ
    возвращается в согласование — выставляется `ждём перевыпуска` с причиной;
  · пакет в согласование двигает только `reissue_annulled_ds` — существующая функция,
    а не новая копия правил.
"""
from datetime import datetime

from sqlalchemy.orm import Session

from app.edo import state as S
from app.edo.models import EdoAnnulment, EdoDocument, EdoEvent, EdoMessage, EdoRequest
from app.master_deal import status as ST

WAIT_SIGN = "ждёт подписи"          # старые заявки; новые сразу в WAIT_ACTION
WAIT_ACTION = "ждёт аннулирования"
CONFIRMED = "подтверждено"
CANCELLED = "отменено"
FAILED = "ошибка"

PENDING = (WAIT_SIGN, WAIT_ACTION)
MODES = ("return_agree", "return_1c", "only")
ACTIVE_REQUEST_STATES = (S.REQUEST_WAIT, S.REQUEST_SIGNED)


def _now():
    return datetime.utcnow()


def _event(db: Session, type_: str, *, master_deal_id: int, annulment_id=None,
           document_id=None, message_id=None, payload=None, user=None) -> None:
    """Журнал шага. event_id детерминированный: повторный sync не размножает запись."""
    key = f"annulment:{annulment_id or 0}:{type_}:{document_id or 0}:{message_id or 0}"
    if db.query(EdoEvent.id).filter(EdoEvent.event_id == key).first():
        return
    db.add(EdoEvent(event_id=key[:80], type=type_[:40],
                    message_id=str(message_id)[:80] if message_id else None,
                    document_id=document_id,
                    payload={"master_deal_id": master_deal_id,
                             "annulment_id": annulment_id,
                             "user_id": getattr(user, "id", None),
                             **(payload or {})}))


def _docs(db: Session, m, ids: list) -> list:
    if not ids:
        return []
    return (db.query(EdoDocument).join(EdoMessage, EdoMessage.id == EdoDocument.message_id)
            .filter(EdoDocument.id.in_(ids), EdoMessage.master_deal_id == m.id).all())


def live_documents(db: Session, m) -> list:
    """Документы живого контура: черновик и отправленные. Удалённые — история."""
    return (db.query(EdoDocument).join(EdoMessage, EdoMessage.id == EdoDocument.message_id)
            .filter(EdoMessage.master_deal_id == m.id,
                    EdoMessage.state.in_((S.MESSAGE_DRAFT, S.MESSAGE_SENT)),
                    EdoDocument.kind.in_((S.DOC_DS, S.DOC_UPD)))
            .order_by(EdoDocument.id).all())


def pending(db: Session, m):
    return (db.query(EdoAnnulment)
            .filter(EdoAnnulment.master_deal_id == m.id, EdoAnnulment.state.in_(PENDING))
            .order_by(EdoAnnulment.id.desc()).first())


def _requests(db: Session, row) -> list:
    return (db.query(EdoRequest)
            .filter(EdoRequest.annulment_id == row.id,
                    EdoRequest.kind == S.REQUEST_ANNUL).all())


def _pending_view(p):
    if p is None:
        return None
    return {"id": p.id, "state": p.state, "mode": p.mode,
            "documents": len(p.document_ids or []),
            "created_at": p.created_at.isoformat() if p.created_at else None}


def options(db: Session, m) -> dict:
    """Что можно отозвать: ДС/УПД последнего живого сообщения, с причиной запрета."""
    from app.edo.service import markup_label
    msg = (db.query(EdoMessage).filter(EdoMessage.master_deal_id == m.id,
                                       EdoMessage.message_id.isnot(None),
                                       EdoMessage.state == S.MESSAGE_SENT)
           .order_by(EdoMessage.id.desc()).first())
    if msg is None:
        msg = (db.query(EdoMessage).filter(EdoMessage.master_deal_id == m.id,
                                           EdoMessage.state == S.MESSAGE_DRAFT)
               .order_by(EdoMessage.id.desc()).first())
    if msg is None:
        return {"documents": [], "pending": _pending_view(pending(db, m)),
                "message": None, "draft": False, "preflight": preflight(db, m)}
    docs = (db.query(EdoDocument).filter(EdoDocument.message_id == msg.id,
                                         EdoDocument.kind.in_((S.DOC_DS, S.DOC_UPD)))
            .order_by(EdoDocument.id).all())
    out, live = [], pending(db, m)
    from app.edo.links import web_link
    for d in docs:
        why = ""
        if msg.state == S.MESSAGE_DRAFT:
            why = "черновик — сначала удалите его"
        elif live is not None:
            why = "аннулирование уже идёт"
        elif d.state == S.DOC_ANNULLED:
            why = "уже аннулирован"
        elif d.state == S.DOC_ANNUL_WAIT:
            why = "аннулирование уже идёт"
        elif d.state == S.DOC_REJECTED:
            why = "отклонён — аннулировать нечего"
        elif not d.entity_id:
            why = "нет EntityId — сначала проверьте статусы"
        out.append({"id": d.id, "kind": d.kind,
                    "label": markup_label(d.kind, d.markup or {}) or d.kind,
                    "state": d.state, "signed": d.state == S.DOC_SIGNED,
                    "entity_id": d.entity_id,
                    "web_link": d.web_link or web_link(msg.message_id, d.entity_id, db=db),
                    "can_annul": not why, "why": why})
    return {"documents": out, "pending": _pending_view(live), "message": msg.message_id,
            "draft": msg.state == S.MESSAGE_DRAFT, "preflight": preflight(db, m)}


def preflight(db: Session, m) -> dict:
    """Почему возврат в согласование возможен/невозможен — одним объектом для UI."""
    from app.edo import locks
    live = live_documents(db, m)
    remaining = [d for d in live if d.state not in (S.DOC_ANNULLED, S.DOC_REJECTED)]
    drafts = [d for d in live if d.message_id and
              (db.get(EdoMessage, d.message_id).state == S.MESSAGE_DRAFT)]
    active = pending(db, m)
    if active is not None:
        reason = "аннулирование уже идёт — дождитесь подтверждения"
    elif any(db.get(EdoMessage, d.message_id).state == S.MESSAGE_DRAFT for d in drafts):
        reason = "в пакете есть черновик — удалите его перед возвратом"
    elif remaining:
        reason = "в ЭДО остаются живые документы: " + ", ".join(
            f"{d.kind} id {d.id}" for d in remaining)
    else:
        reason = ""
    return {"can_return": not remaining and active is None,
            "reason": reason or locks.package_reason(db, m) or "",
            "remaining": [{"id": d.id, "kind": d.kind, "state": d.state} for d in remaining],
            "drafts": len(drafts), "pending": _pending_view(active)}


def _ensure_requests(db: Session, m, user, row, docs: list) -> None:
    """Одна заявка на документ. Старые заявки этой же заявки не дублируем."""
    existing = {r.document_id for r in _requests(db, row)}
    for d in docs:
        if d.id in existing:
            continue
        db.add(EdoRequest(kind=S.REQUEST_ANNUL, master_deal_id=m.id,
                          message_id=d.message_id, document_id=d.id,
                          annulment_id=row.id, reason=row.reason,
                          state=S.REQUEST_WAIT,
                          created_by=getattr(user, "id", None)))
    db.flush()


def create(db: Session, m, user, document_ids: list, mode: str, reason: str,
           agreement: bool = False) -> dict:
    """Создать аннулирование и по заявке на каждый документ. Возвращает view."""
    if mode not in MODES:
        raise ValueError("неизвестный режим аннулирования")
    docs = _docs(db, m, list(document_ids or []))
    if not docs:
        raise ValueError("не выбраны документы пакета")
    if any(d.kind not in (S.DOC_DS, S.DOC_UPD) for d in docs):
        raise ValueError("аннулировать можно только ДС и УПД")
    if any(d.state not in (S.DOC_DELIVERED, S.DOC_SIGNED) for d in docs):
        raise ValueError("в выбранных документах есть черновик, отклонённый или уже аннулированный")
    if len({d.message_id for d in docs}) != 1:
        raise ValueError("документы должны быть из одного сообщения")
    if any(d.state == S.DOC_SIGNED for d in docs) and not agreement:
        raise ValueError("R3: контрагент уже подписал — аннулирование только по соглашению")
    live = pending(db, m)
    if live is not None:
        _ensure_requests(db, m, user, live, _docs(db, m, live.document_ids or []))
        return {"id": live.id, "state": live.state, "mode": live.mode,
                "existing": True, "requests": len(_requests(db, live))}
    row = EdoAnnulment(master_deal_id=m.id, message_id=docs[0].message_id,
                       document_ids=[d.id for d in docs], mode=mode,
                       state=WAIT_ACTION, reason=(reason or "").strip(),
                       agreement=bool(agreement), created_by=getattr(user, "id", None),
                       updated_at=_now())
    db.add(row)
    db.flush()
    for d in docs:
        d.annul_state = "аннулирование ждёт"
        d.annul_initiator = "мы"
    _ensure_requests(db, m, user, row, docs)
    _event(db, "annul_requested", master_deal_id=m.id, annulment_id=row.id,
           message_id=row.message_id, payload={"documents": len(docs), "mode": mode},
           user=user)
    db.flush()
    return {"id": row.id, "state": row.state, "mode": row.mode,
            "existing": False, "requests": len(docs)}


def active_for_document(db: Session, m, doc):
    """Активная заявка, в которую входит документ (или None)."""
    if doc is None or getattr(doc, "id", None) is None:
        return None
    for row in (db.query(EdoAnnulment)
                .filter(EdoAnnulment.master_deal_id == m.id,
                        EdoAnnulment.state.in_(PENDING)).all()):
        if doc.id in (row.document_ids or []):
            return row
    return None


def _full_live_annulled(db: Session, m) -> list:
    """Живые ДС/УПД, которые ещё не аннулированы и не отклонены. Пусто — можно возвращать."""
    return [d for d in live_documents(db, m)
            if d.state not in (S.DOC_ANNULLED, S.DOC_REJECTED)]


def _finish(db: Session, m, row, user=None) -> None:
    # autoflush=False: без этого reissue_annulled_ds не видит только что
    # проставленный «аннулирован» и падает с «нет аннулированного ДС».
    db.flush()
    remaining = _full_live_annulled(db, m)
    if remaining:
        m.status, m.updated_at = ST.WAIT_REDO, _now()
        row.error = ("аннулировано, но в живом контуре остались документы: "
                     + ", ".join(f"{d.kind} id {d.id}" for d in remaining))
        return
    try:
        if row.mode == "return_agree":
            from app.master_deal import revert as RV
            RV.reissue_annulled_ds(db, m, user, row.reason or "аннулирование в ЭДО")
        elif row.mode == "return_1c":
            from app.master_deal import revert as RV
            db.flush()
            RV.revert(db, m, ST.WAIT_1C, user, row.reason or "аннулирование в ЭДО")
            RV._reissue_ds(db, m, user, row.reason or "аннулирование в ЭДО")
        else:
            m.status, m.updated_at = ST.WAIT_REDO, _now()
            row.error = "аннулировано; режим only — пакет ждёт перевыпуска"
    except Exception as e:  # noqa: BLE001 — аннулирование уже состоялось, ошибку показываем
        m.status, m.updated_at = ST.WAIT_REDO, _now()
        row.error = f"аннулировано, но пакет не возвращён: {e}"


def confirm_for_doc(db: Session, doc, user=None) -> None:
    """Sync увидел аннулирование документа. Завершаем заявку, когда закрыты все её документы."""
    if doc is None or doc.state != S.DOC_ANNULLED:
        return
    from app.master_deal.models import MasterDeal
    msg = db.get(EdoMessage, doc.message_id)
    m = db.get(MasterDeal, msg.master_deal_id) if msg is not None else None
    if m is None:
        return
    rows = (db.query(EdoAnnulment)
            .filter(EdoAnnulment.master_deal_id == m.id,
                    EdoAnnulment.state.in_(PENDING)).all())
    for row in rows:
        docs = _docs(db, m, row.document_ids or [])
        if not docs or any(d.state != S.DOC_ANNULLED for d in docs):
            continue
        row.state, row.confirmed_at, row.confirmed_by = CONFIRMED, _now(), getattr(user, "id", None)
        row.updated_at = _now()
        row.error = None
        for req in _requests(db, row):
            if req.state in ACTIVE_REQUEST_STATES:
                req.state = S.REQUEST_CLOSED
                req.closed_at, req.closed_by = _now(), getattr(user, "id", None)
        _event(db, "annul_confirmed", master_deal_id=m.id, annulment_id=row.id,
               message_id=row.message_id, user=user)
        _finish(db, m, row, user)
        db.flush()


def cancel(db: Session, m, annulment_id: int, user=None) -> dict:
    """Отменить заявку до подтверждения Диадоком; после ожидания аннулирования нельзя."""
    row = (db.query(EdoAnnulment)
           .filter(EdoAnnulment.id == annulment_id,
                   EdoAnnulment.master_deal_id == m.id).first())
    if row is None:
        raise ValueError("заявка не найдена")
    if row.state not in (WAIT_SIGN, WAIT_ACTION):
        raise ValueError(f"заявка уже «{row.state}»")
    docs = _docs(db, m, row.document_ids or [])
    # После sync «Ожидается аннулирование» отзыв уже ушёл в Диадок: отмена
    # оставила бы документы в DOC_ANNUL_WAIT и «Аннулирован» не закрыл бы пакет.
    if any(d.state == S.DOC_ANNUL_WAIT or
           (d.annul_state and d.annul_state != "аннулирование ждёт") for d in docs):
        raise ValueError("аннулирование уже подтверждается Диадоком — отмена невозможна")
    for d in docs:
        if d.annul_state == "аннулирование ждёт":
            d.annul_state, d.annul_initiator = None, None
    for req in _requests(db, row):
        if req.state in ACTIVE_REQUEST_STATES:
            req.state = S.REQUEST_CANCELLED
            req.closed_at, req.closed_by = _now(), getattr(user, "id", None)
    row.state, row.updated_at, row.closed_at = CANCELLED, _now(), _now()
    _event(db, "annul_cancelled", master_deal_id=m.id, annulment_id=row.id,
           message_id=row.message_id, user=user)
    db.flush()
    return {"id": row.id, "state": row.state}


def cancel_request(db: Session, request_id: int, user=None) -> dict:
    """Отмена из очереди. Аннулирование и его документы чистим в том же месте."""
    req = db.get(EdoRequest, request_id)
    if req is None:
        raise ValueError("заявка не найдена")
    if req.state not in ACTIVE_REQUEST_STATES:
        raise ValueError(f"заявка уже «{req.state}»")
    from app.master_deal.models import MasterDeal
    m = db.get(MasterDeal, req.master_deal_id)
    if m is None:
        raise ValueError("пакет не найден")
    if req.kind == S.REQUEST_ANNUL:
        from app.edo.models import EdoDocument
        doc = db.get(EdoDocument, req.document_id) if req.document_id else None
        row = active_for_document(db, m, doc)
        if req.annulment_id or row is not None:
            return cancel(db, m, req.annulment_id or row.id, user)
    req.state = S.REQUEST_CANCELLED
    req.closed_at, req.closed_by = _now(), getattr(user, "id", None)
    _event(db, "request_cancelled", master_deal_id=m.id, document_id=req.document_id,
           message_id=req.message_id, payload={"request_id": req.id}, user=user)
    db.flush()
    return {"id": req.id, "state": req.state}


def close_for_message(db: Session, msg, user=None, reason: str = "сообщение удалено") -> int:
    """Черновик удалён/пересобран: заявки этого конверта больше не существуют."""
    if msg is None or msg.id is None:
        return 0
    n = 0
    for req in (db.query(EdoRequest)
                .filter(EdoRequest.message_id == msg.id,
                        EdoRequest.state.in_(ACTIVE_REQUEST_STATES))):
        req.state = S.REQUEST_CANCELLED
        req.closed_at, req.closed_by = _now(), getattr(user, "id", None)
        req.reason = (req.reason or reason)[:500]
        n += 1
    if n:
        _event(db, "requests_closed", master_deal_id=msg.master_deal_id,
               message_id=msg.message_id, payload={"count": n, "reason": reason}, user=user)
    db.flush()
    return n


def close_send_requests(db: Session, msg, user=None) -> int:
    """Наша подпись/отправка состоялась — очередь «отправить» закрывается."""
    if msg is None:
        return 0
    n = 0
    for req in (db.query(EdoRequest)
                .filter(EdoRequest.message_id == msg.id,
                        EdoRequest.kind == S.REQUEST_SEND,
                        EdoRequest.state.in_(ACTIVE_REQUEST_STATES))):
        req.state = S.REQUEST_CLOSED
        req.closed_at, req.closed_by = _now(), getattr(user, "id", None)
        n += 1
    if n:
        _event(db, "send_requests_closed", master_deal_id=msg.master_deal_id,
               message_id=msg.message_id, payload={"count": n}, user=user)
    db.flush()
    return n
