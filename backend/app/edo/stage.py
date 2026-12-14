# -*- coding: utf-8 -*-
"""Единый этап ЭДО для UI: не технический статус Диадока, а шаг нашего процесса.

Один источник для реестра мастер-сделок, карточки и «Закрывающих документов».
Технические `доставлен`/`в сообщении` наружу не выходят: бухгалтеру важно, чего ждём.
"""
from sqlalchemy.orm import Session

from app.edo import state as S

WAIT_ISSUE = "ждёт выставления"
WAIT_OURS = "ждёт нашей подписи"
WAIT_CLIENT = "ждёт подписи клиента"
SIGNED = "подписан клиентом"
REJECTED = "клиент отклонил"
ANNUL_WAIT = "ждёт аннулирования"
ANNULLED = "аннулирован · ждёт перевыпуска"
ERROR = "ошибка"

LABELS = {
    WAIT_ISSUE: "Ждёт выставления",
    WAIT_OURS: "Ждёт нашей подписи",
    WAIT_CLIENT: "Ждёт подписи клиента",
    SIGNED: "Подписан клиентом",
    REJECTED: "Клиент отклонил",
    ANNUL_WAIT: "Ждёт аннулирования",
    ANNULLED: "Аннулирован · ждёт перевыпуска",
    ERROR: "Ошибка ЭДО",
}
TONES = {
    WAIT_ISSUE: "info", WAIT_OURS: "warn", WAIT_CLIENT: "info", SIGNED: "ok",
    REJECTED: "bad", ANNUL_WAIT: "warn", ANNULLED: "bad", ERROR: "bad",
}


def _docs(db: Session, m, kit=None) -> list:
    from app.edo.models import EdoDocument, EdoMessage
    q = (db.query(EdoDocument).join(EdoMessage, EdoMessage.id == EdoDocument.message_id)
         .filter(EdoMessage.master_deal_id == m.id,
                 EdoMessage.state.in_(("черновик", "отправлен"))))
    if kit is not None:
        q = q.filter((EdoDocument.upd_id == kit.id) | (EdoDocument.annex_id == kit.annex_id))
    return q.order_by(EdoDocument.id).all()


def _historical_rejection(db: Session, d) -> bool:
    """Отказ старого ДС/УПД после перевыпуска: документ анкеты уже не отклонён."""
    if d is None or d.state != S.DOC_REJECTED:
        return False
    from app.master_deal import doc_sign as DSG
    if d.kind == S.DOC_DS and d.annex_id:
        from app.sales.models import SalesAnnex
        a = db.get(SalesAnnex, d.annex_id)
        return a is not None and a.sign_state != DSG.REJECTED
    if d.kind in (S.DOC_UPD, S.DOC_INVOICE) and d.upd_id:
        from app.master_deal.models import MasterDealUpd
        k = db.get(MasterDealUpd, d.upd_id)
        return k is not None and k.sign_state != DSG.REJECTED
    return False


def for_package(db: Session, m, kit=None) -> str:
    """Этап по живому ЭДО. Черновик важнее отправленного: пока не подписали новый, ждём нас."""
    from app.edo.models import EdoMessage
    msgs = (db.query(EdoMessage).filter(EdoMessage.master_deal_id == m.id,
                                        EdoMessage.state.in_(("черновик", "отправлен")))
            .order_by(EdoMessage.id.desc()).all())
    if not msgs:
        return WAIT_ISSUE
    if any(x.state == "черновик" for x in msgs):
        return WAIT_OURS
    docs = _docs(db, m, kit)
    # Для комплекта без своих строк (ДС) смотрим все документы пакета.
    if kit is not None and not docs:
        docs = _docs(db, m)
    if not docs:
        return WAIT_ISSUE
    docs = [d for d in docs if not _historical_rejection(db, d)]
    states = [d.state for d in docs if d.kind in (S.DOC_DS, S.DOC_UPD)]
    if not states:
        return WAIT_ISSUE
    if any(s == S.DOC_REJECTED for s in states):
        return REJECTED
    if any(s == S.DOC_ANNUL_WAIT for s in states):
        return ANNUL_WAIT
    if any(s == S.DOC_ANNULLED for s in states):
        return ANNULLED
    if states and all(s == S.DOC_SIGNED for s in states):
        return SIGNED
    return WAIT_CLIENT


def payload(db: Session, m, kit=None) -> dict:
    stage = for_package(db, m, kit)
    return {"stage": stage, "label": LABELS[stage], "tone": TONES[stage]}
