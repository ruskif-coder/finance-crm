# -*- coding: utf-8 -*-
"""Замки ЭДО (план, раздел 8): пока по документу есть живой конверт, ручные отметки и возвраты запрещены.

Живой — черновик (его видит только отправитель) и отправленное сообщение. Аннулированное/удалённое не держит документ.
Проверки точечные, по документу: у пакета может быть несколько конвертов и часть документов уже ушла.
"""
from sqlalchemy.orm import Session

from app.edo import state as S
from app.edo.models import EdoDocument, EdoMessage


def live_message(db: Session, message_id: int):
    if db is None or not message_id:
        return None
    return (db.query(EdoMessage)
            .filter(EdoMessage.id == message_id, EdoMessage.state.in_((S.MESSAGE_DRAFT, S.MESSAGE_SENT)))
            .first())


def locked(db: Session, doc):
    """Живой конверт, в котором лежит этот ДС/УПД, или None. Аннулированный документ больше не держим."""
    if db is None or not hasattr(db, "query") or doc is None or getattr(doc, "id", None) is None:
        return None
    annex = getattr(doc, "id") if getattr(doc, "__tablename__", "") == "sales_annexes" else None
    upd = getattr(doc, "id") if getattr(doc, "__tablename__", "") == "master_deal_upds" else None
    q = db.query(EdoDocument).filter(EdoDocument.message_id.in_(
        db.query(EdoMessage.id).filter(EdoMessage.state.in_((S.MESSAGE_DRAFT, S.MESSAGE_SENT)))))
    if annex:
        q = q.filter(EdoDocument.annex_id == annex)
    elif upd:
        q = q.filter(EdoDocument.upd_id == upd)
    else:
        return None
    row = q.first()
    if row is None or row.state == S.DOC_ANNULLED:
        return None
    return row


def sent_locked(db: Session, m):
    """Пакет реально ушёл в ЭДО и там есть неаннулированные ДС/УПД — бухгалтеру редактировать нельзя."""
    if db is None or m is None or getattr(m, "id", None) is None:
        return None
    rows = (db.query(EdoDocument).join(EdoMessage, EdoMessage.id == EdoDocument.message_id)
            .filter(EdoMessage.master_deal_id == m.id, EdoMessage.state == S.MESSAGE_SENT)
            .all())
    return next((row for row in rows if row.state not in (S.DOC_ANNULLED, S.DOC_REJECTED)), None)


def message_has_live_docs(db: Session, msg) -> bool:
    """В сообщении ещё есть живой документ (не аннулирован и не отклонён).

    Полностью аннулированное/отклонённое сообщение — история: оно не должно
    держать UI в «ждём подписи» и запрещать повторную выгрузку после перевыпуска.
    """
    if db is None or msg is None or getattr(msg, "id", None) is None:
        return False
    # Удалённое сообщение — история, даже если его локальные строки документов
    # остались в состоянии «в сообщении»: после перевыпуска оно не должно мешать
    # новой выгрузке (M-0063: удалённые 115/142 держали split-отправку, 15.12.2026).
    if getattr(msg, "state", None) == S.MESSAGE_DELETED:
        return False
    rows = db.query(EdoDocument).filter(EdoDocument.message_id == msg.id).all()
    return any(row.state not in (S.DOC_ANNULLED, S.DOC_REJECTED) for row in rows)


def kit_annulled(db: Session, k) -> bool:
    """УПД этого комплекта уже аннулирован — его можно вернуть на переделку, не трогая соседние."""
    if db is None or k is None:
        return False
    return bool(db.query(EdoDocument).join(EdoMessage, EdoMessage.id == EdoDocument.message_id)
                .filter(EdoMessage.master_deal_id == k.master_deal_id, EdoDocument.upd_id == k.id,
                        EdoDocument.kind == S.DOC_UPD,
                        EdoDocument.state == S.DOC_ANNULLED).first())


def package_locked(db: Session, m):
    """Живой конверт пакета, в котором есть хотя бы один не аннулированный и не отклонённый документ.

    Отклонённый контрагентом документ — терминальный исход старого конверта; он не должен
    держать пакет после возврата на переделку (M-0063, 14.12.2026).
    """
    if db is None or m is None or getattr(m, "id", None) is None:
        return None
    rows = (db.query(EdoDocument)
            .join(EdoMessage, EdoMessage.id == EdoDocument.message_id)
            .filter(EdoMessage.master_deal_id == m.id,
                    EdoMessage.state.in_((S.MESSAGE_DRAFT, S.MESSAGE_SENT)))
            .all())
    for row in rows:
        if row.state not in (S.DOC_ANNULLED, S.DOC_REJECTED):
            return row
    return None


def package_reason(db: Session, m) -> str:
    row = package_locked(db, m)
    if row is None:
        return ""
    msg = live_message(db, row.message_id)
    when = f" с {msg.sent_at:%d.%m.%Y %H:%M}" if msg and msg.sent_at else ""
    return f"Пакет в ЭДО{when} — правки и возвраты только после удаления черновика или аннулирования"


def reason(db: Session, doc) -> str:
    row = locked(db, doc)
    if row is None:
        return ""
    msg = live_message(db, row.message_id)
    when = f" с {msg.sent_at:%d.%m.%Y %H:%M}" if msg and msg.sent_at else ""
    return f"Документ в ЭДО{when} — правки и отметки только после удаления черновика или аннулирования"
