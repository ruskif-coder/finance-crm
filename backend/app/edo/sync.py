# -*- coding: utf-8 -*-
"""Синхронизация ЭДО: события ящика, курсор, факты документа, закрытие заявок (план, шаг 5).

Точка входа для кнопки «Проверить статусы» — `sync_message`; общий проход по ящику — `sync_box` (курсор
`edo_sync_state`, идемпотентность по `edo_events.event_id`). Наружу не бросаем «сырые» ответы Диадока: ошибка
пишется в `last_error`, локальные данные не меняются.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.edo import state as S
from app.edo.client import DiadokClient, EdoError
from app.edo.models import EdoDocument, EdoEvent, EdoMessage, EdoSyncState
from app.master_deal import doc_sign as DS
from app.master_deal import issue as IS
from app.master_deal import status as MST
from app.master_deal.models import MasterDeal


def state_for(text_status: str, is_draft: bool = False) -> str:
    """Текст `DocflowStatus.PrimaryStatus.StatusText` → наше состояние документа."""
    t = (text_status or "").lower()
    if is_draft or "требуется подписать и отправить" in t:
        return S.DOC_IN_MESSAGE
    if "ожидается аннулирование" in t or "запрошено аннулирование" in t:
        return S.DOC_ANNUL_WAIT
    if "аннулир" in t:
        return S.DOC_ANNULLED
    if "отказ" in t or "отклон" in t:
        return S.DOC_REJECTED
    if "подписан" in t or "завершен" in t:
        return S.DOC_SIGNED
    if "доставлен" in t or "отправлен" in t or "ожидается подпись" in t:
        return S.DOC_DELIVERED
    return S.DOC_IN_MESSAGE


def _event_id(event: dict) -> str:
    return str(event.get("EventId") or event.get("IndexKey") or "")


def _remember(db: Session, event: dict) -> bool:
    """True — событие новое; False — уже было (повтор не двигает статусы)."""
    eid = _event_id(event)
    if not eid:
        return False
    if db.query(EdoEvent.id).filter(EdoEvent.event_id == eid).first():
        return False
    doc = event.get("Document") or {}
    db.add(EdoEvent(event_id=eid, type=str(event.get("Type") or "docflow"),
                    message_id=(doc.get("DocumentId") or {}).get("MessageId"),
                    payload=event))
    db.flush()
    return True


def _find_doc(db: Session, doc: dict) -> EdoDocument | None:
    did = doc.get("DocumentId") or {}
    entity = did.get("EntityId")
    if entity:
        row = db.query(EdoDocument).filter(EdoDocument.entity_id == entity).first()
        if row:
            return row
    info = doc.get("DocumentInfo") or {}
    custom = info.get("CustomDocumentId")
    if custom:
        return db.query(EdoDocument).filter(EdoDocument.custom_id == custom).first()
    return None


def rejection_reason(info: dict) -> str:
    """Причина отказа из Диадока; пусто — честная пометка, а не выдуманная причина."""
    for key in ("SignatureRejectionInfo", "RejectionInfo"):
        x = info.get(key) or {}
        text = x.get("ErrorMessage") or x.get("Reason") or x.get("Comment")
        if text:
            return str(text)[:5000]
    return "причина не указана"


def _superseded(db: Session, row: EdoDocument) -> bool:
    """Документ уже перевыпущен более новым сообщением.

    У старого и нового конвертов один и тот же `annex_id`/`upd_id` (и `kind`):
    повторное событие старого сообщения не должно перетирать `sign_state`
    актуального ДС/УПД (M-0063, 15.12.2026: старое 169 перезаписало новый 187
    «отклонён»). Удалённые черновики (115/142) более новыми не считаем.
    """
    if row.message_id is None:
        return False
    if row.annex_id:
        cond = (EdoDocument.annex_id == row.annex_id)
    elif row.upd_id:
        cond = (EdoDocument.upd_id == row.upd_id)
    else:
        return False
    return (db.query(EdoDocument.id)
            .join(EdoMessage, EdoMessage.id == EdoDocument.message_id)
            .filter(cond, EdoDocument.kind == row.kind, EdoDocument.id > row.id,
                    EdoDocument.message_id != row.message_id,
                    EdoMessage.state != S.MESSAGE_DELETED)
            .first()) is not None


def _mark_doc(db: Session, row: EdoDocument, status_text: str, user=None, info: dict | None = None) -> bool:
    target = state_for(status_text)
    # Событие из старого конверта — только история: актуальный ДС/УПД уже в более
    # новом сообщении, его подпись ведёт новое событие.
    if _superseded(db, row):
        return False
    # Счёт не подписывается контрагентом и не определяет статус пакета: фиксируем только доставку/
    # аннулирование, а ДС и УПД ведут подпись как раньше.
    if row.kind == S.DOC_INVOICE:
        row.state = target if target in (S.DOC_ANNULLED, S.DOC_ANNUL_WAIT, S.DOC_REJECTED) else S.DOC_DELIVERED
        return True
    if target == S.DOC_IN_MESSAGE:
        row.state = target
        return False
    row.state = target
    if target == S.DOC_ANNUL_WAIT:
        row.annul_state = status_text
        return False
    if target == S.DOC_ANNULLED:
        row.annul_state = status_text
        row.annulled_at = datetime.utcnow()
        # Статус «Аннулирован» не говорит, кто инициировал отзыв. Раньше здесь
        # безусловно ставился «контрагент», и старые наши аннулирования попадали
        # в «Требует внимания» как отказ клиента. Инициатора оставляем пустым
        # (наш — уже проставлен заявкой), а «контрагент» ставит только реальный
        # отказ/аннулирование со стороны контрагента.
        # Подтверждение заявки делаем в конце apply_message/sync_box: иначе
        # последующие документы сообщения (например, счёт) ещё не обновлены,
        # и замок пакета видит их живыми в момент пересборки ДС.
        return False
    doc = None
    if row.annex_id:
        from app.sales.models import SalesAnnex
        doc = db.get(SalesAnnex, row.annex_id)
    elif row.upd_id:
        from app.master_deal.models import MasterDealUpd
        doc = db.get(MasterDealUpd, row.upd_id)
    if doc is None:
        return False
    sign_state = {S.DOC_SIGNED: DS.SIGNED, S.DOC_DELIVERED: DS.SENT,
                  S.DOC_REJECTED: DS.REJECTED}.get(target)
    if sign_state is None:
        return False
    why = rejection_reason(info or {}) if target == S.DOC_REJECTED else f"Диадок: {status_text}"
    # ДС после подтверждения стоит «выпущен»; ЭДО-отправка — первый выход наружу, поэтому
    # сначала фиксируем «согласован» (тот же шаг, что ручная отправка), затем «выставлен».
    if row.annex_id and sign_state == DS.SENT and getattr(doc, "sign_state", None) == DS.ISSUED:
        try:
            DS.mark(db, doc, DS.AGREED, user, reason=why, source="ЭДО")
        except DS.SignError:
            return False
    if target == S.DOC_REJECTED:
        row.reject_reason = why
        row.reject_at = datetime.utcnow()
        row.annul_initiator = "контрагент"
    try:
        DS.mark(db, doc, sign_state, user, reason=why, source="ЭДО")
        return True
    except DS.SignError:
        return False


def _close_send_requests(db: Session, msg: EdoMessage, user=None) -> int:
    from app.edo import annulment as AN
    return AN.close_send_requests(db, msg, user)


def apply_message(db: Session, data: dict, user=None) -> dict:
    """Разобрать `GetMessage`/событие: обновить документы, сообщение и заявки."""
    msg_id = data.get("MessageId")
    msg = db.query(EdoMessage).filter(EdoMessage.message_id == msg_id).first() if msg_id else None
    is_draft = bool(data.get("IsDraft"))
    if msg is not None and msg.state == S.MESSAGE_DELETED:
        # Удалённый локально черновик — история. Диадок может ещё отдавать его как draft;
        # воскрешать его нельзя: в пакете уже есть живой черновик с тем же master_deal_id.
        return {"message_id": msg_id, "is_draft": is_draft, "documents": 0, "marked": 0, "requests_closed": 0}
    if msg is not None:
        msg.state = S.MESSAGE_DRAFT if is_draft else S.MESSAGE_SENT
        if not is_draft and msg.sent_at is None:
            msg.sent_at = datetime.utcnow()
    rows = 0
    marked = 0
    touched = []
    for entity in data.get("Entities") or []:
        info = entity.get("DocumentInfo") or {}
        status = ((info.get("DocflowStatus") or {}).get("PrimaryStatus") or {}).get("StatusText") or ""
        row = _find_doc(db, {"DocumentId": {"EntityId": entity.get("EntityId")}, "DocumentInfo": info})
        # CustomDocumentId не уникален между сообщениями: у M-0063 такой же
        # идентификатор есть у старого ДС из сообщения 18. Не переносим EntityId
        # чужого/старого сообщения — ищем документ строго этого сообщения.
        if row is not None and msg is not None and row.message_id != msg.id:
            row = None
        if row is None and msg is not None:
            custom = info.get("CustomDocumentId")
            row = (db.query(EdoDocument).filter(EdoDocument.message_id == msg.id,
                                                EdoDocument.custom_id == custom).first())
        if row is None and msg is not None:
            # CustomDocumentId мог измениться при перевыпуске (M-0063: локально
            # «M-0063/ds-redraft-1», в Диадоке «M-0063/ДС-1»). Тогда ищем документ
            # этого же сообщения по номеру из разметки — иначе EntityId не
            # привязывается, статус «отклонён» не приходит, а пакет остаётся
            # заблокированным навсегда.
            number = str(info.get("DocumentNumber") or "").strip()
            if number:
                same = [d for d in db.query(EdoDocument).filter(EdoDocument.message_id == msg.id).all()
                        if str((d.markup or {}).get("number") or "").strip() == number]
                if len(same) == 1:
                    row = same[0]
        if row is None:
            continue
        rows += 1
        touched.append(row)
        if entity.get("EntityId") and not row.entity_id:
            row.entity_id = entity["EntityId"]
        if row.entity_id:
            from app.edo.links import web_link
            row.web_link = web_link(msg.message_id if msg is not None else msg_id, row.entity_id, db=db) or row.web_link
        if _mark_doc(db, row, status, user, info):
            marked += 1
    # Сначала обновляем ВСЕ документы сообщения, только потом подтверждаем
    # аннулирование: порядок сущностей в ответе Диадока не должен влиять на
    # результат (счёт может прийти после ДС/УПД).
    from app.edo import annulment as AN
    for row in touched:
        if row.state == S.DOC_ANNULLED:
            AN.confirm_for_doc(db, row, user)
    closed = 0
    if msg is not None and not is_draft:
        closed = _close_send_requests(db, msg, user)
        IS.sync(db, db.get(MasterDeal, msg.master_deal_id), user)
    return {"message_id": msg_id, "is_draft": is_draft, "documents": rows, "marked": marked, "requests_closed": closed}


def recover_deleted_draft(db: Session, msg: EdoMessage, user=None) -> dict:
    """Черновик удалили вручную в Диадоке: локальную тень убираем, документы остаются на прежнем шаге.

    Диадок на `GetMessage` отвечает 404; это не сеть и не «неизвестно». Заявка закрывается, событие
    `draft_deleted` остаётся в `edo_events`, пакет возвращается на «выставление» (если уже успел уйти дальше —
    не откатываем: удалить отправленное нельзя).
    """
    if msg.state != S.MESSAGE_DRAFT:
        raise EdoError(409, "Сообщение уже не черновик — удаление не откатываем")
    msg.state = S.MESSAGE_DELETED
    rows = db.query(EdoDocument).filter(EdoDocument.message_id == msg.id).all()
    for row in rows:
        row.state = S.DOC_IN_MESSAGE
        row.annul_state = "черновик удалён"
    closed = 0
    from app.edo import annulment as AN
    closed = AN.close_for_message(db, msg, user, "черновик удалён в Диадоке")
    event_id = f"draft-deleted:{msg.message_id}"
    if not db.query(EdoEvent.id).filter(EdoEvent.event_id == event_id).first():
        db.add(EdoEvent(event_id=event_id, type="draft_deleted", message_id=msg.message_id,
                        payload={"reason": "GetMessage 404: черновик удалён вручную"}))
    m = db.get(MasterDeal, msg.master_deal_id)
    if m is not None and m.status == MST.WAIT_CONTRACTOR:
        m.status = MST.ISSUE
        IS.sync(db, m, user)
    db.flush()
    return {"message_id": msg.message_id, "recovered": True, "state": msg.state,
            "documents": len(rows), "requests_closed": closed}


def _successor_message(db: Session, msg: EdoMessage, client: DiadokClient):
    """Диадок после подписи черновика создаёт НОВОЕ сообщение, а старое помечает IsDeleted.
    Ищем новое по EntityId, а если его у локального черновика нет — по префиксу
    CustomDocumentId (`M-0052/…`): пересобранные ДС не имеют удалённых EntityId."""
    entities = {r.entity_id for r in db.query(EdoDocument).filter(EdoDocument.message_id == msg.id)
                if r.entity_id}
    md = db.get(MasterDeal, msg.master_deal_id)
    prefix = f"{md.code}/" if md is not None else ""
    if not entities and not prefix:
        return None
    frm = datetime.now(timezone.utc) - timedelta(hours=24)
    ticks = int((frm - datetime(1, 1, 1, tzinfo=timezone.utc)).total_seconds() * 10_000_000)
    raw = client._call("POST", "/V5/GetDocflowEvents",
                       params={"boxId": client.resolve_box().split("@", 1)[0]},
                       json={"PopulateDocuments": True, "InjectEntityContent": False, "Limit": 500,
                             "Filter": {"FromTimestamp": {"Ticks": ticks}}})
    candidates = []
    linked = {x.message_id for x in db.query(EdoMessage).filter(EdoMessage.master_deal_id == msg.master_deal_id)
              if x.message_id}
    for ev in raw.get("Events") or []:
        doc = ev.get("Document") or {}
        did = doc.get("DocumentId") or {}
        mid, eid = did.get("MessageId"), did.get("EntityId")
        info = doc.get("DocumentInfo") or {}
        custom = info.get("CustomDocumentId") or ""
        if not mid or mid == msg.message_id or mid in linked:
            continue
        if eid not in entities and not (prefix and custom.startswith(prefix)):
            continue
        t = (ev.get("Timestamp") or {}).get("Ticks") or 0
        candidates.append((t, mid))
    for _t, mid in sorted(candidates, reverse=True):
        try:
            data = client.get_message(mid)
        except EdoError:
            continue
        if not data.get("IsDraft") and not data.get("IsDeleted"):
            return data
    return None


def sync_message(db: Session, msg: EdoMessage, user=None) -> dict:
    client = DiadokClient()
    try:
        got = client.get_message(msg.message_id)
    except EdoError as e:
        if e.status not in (404, 410):
            raise
        got = None
    if got is None or got.get("IsDeleted") or (got.get("IsDraft") and msg.state == S.MESSAGE_SENT):
        # Удалённый или уже не черновик на стороне Диадока: после подписи создаётся новое сообщение.
        successor = _successor_message(db, msg, client)
        if successor is not None:
            msg.message_id = successor.get("MessageId") or msg.message_id
            msg.state = S.MESSAGE_SENT
            return apply_message(db, successor, user)
        if got is None:
            return recover_deleted_draft(db, msg, user)
        if got.get("IsDeleted") and msg.state == S.MESSAGE_DRAFT:
            return recover_deleted_draft(db, msg, user)
        if got.get("IsDraft") and msg.state == S.MESSAGE_SENT:
            # Старый remote-черновик, successor не найден — не выдаём его за отправленное.
            return {"message_id": msg.message_id, "is_draft": True, "documents": 0, "marked": 0, "requests_closed": 0}
    stamp = None
    for e in got.get("Entities") or []:
        info = e.get("DocumentInfo") or {}
        stamp = info.get("LastModificationTimestampTicks") or stamp
    event_id = f"message:{msg.message_id}:{stamp or ''}"
    if not db.query(EdoEvent.id).filter(EdoEvent.event_id == event_id).first():
        db.add(EdoEvent(event_id=event_id, type="message", message_id=msg.message_id, payload={"MessageId": msg.message_id}))
        db.flush()
    return apply_message(db, got, user)


def sync_box(db: Session, user=None, *, page_size: int = 500, max_pages: int = 20,
             since_days: int = 30) -> dict:
    """Один проход по ящику: события после курсора, без повторов, только вперёд."""
    client = DiadokClient()
    box = client.resolve_box()
    state = db.query(EdoSyncState).filter(EdoSyncState.box_id == box).first()
    if state is None:
        state = EdoSyncState(box_id=box, pages=0)
        db.add(state)
        db.flush()
    request = {"PopulateDocuments": True, "InjectEntityContent": False, "Limit": page_size}
    if state.after_index_key:
        request["AfterIndexKey"] = state.after_index_key
    else:
        frm = datetime.now(timezone.utc) - timedelta(days=since_days)
        request["Filter"] = {"FromTimestamp": {"Ticks": int((frm - datetime(1, 1, 1, tzinfo=timezone.utc)).total_seconds() * 10_000_000)}}
    new = pages = 0
    touched = set()
    try:
        while pages < max_pages:
            raw = client._call("POST", "/V5/GetDocflowEvents",
                               params={"boxId": box.split("@", 1)[0]}, json=request)
            events = raw.get("Events") or []
            pages += 1
            for event in events:
                if not _remember(db, event):
                    continue
                new += 1
                doc = event.get("Document") or {}
                row = _find_doc(db, doc)
                if row is None:
                    continue
                status = ((doc.get("Docflow") or {}).get("DocflowStatus") or {}).get("PrimaryStatus") or {}
                _mark_doc(db, row, status.get("StatusText") or "", user, doc.get("DocumentInfo") or {})
                if row.state == S.DOC_ANNULLED:
                    from app.edo import annulment as AN
                    AN.confirm_for_doc(db, row, user)
                touched.add(row.id)
                msg = db.get(EdoMessage, row.message_id) if row.message_id else None
                if msg is not None:
                    if msg.message_id and (doc.get("DocumentId") or {}).get("MessageId"):
                        msg.state = S.MESSAGE_SENT
                        _close_send_requests(db, msg, user)
                    # Отзыв/аннулирование старого документа тоже должен пересобрать статус пакета,
                    # а не только строку edo_documents.
                    IS.sync(db, db.get(MasterDeal, msg.master_deal_id), user)
            if not events:
                break
            state.after_index_key = events[-1].get("IndexKey")
            request["AfterIndexKey"] = state.after_index_key
            if len(events) < page_size:
                break
        state.last_run_at = datetime.utcnow()
        state.last_error = None
        state.pages = pages
        for mid in {db.get(EdoDocument, i).message_id for i in touched if db.get(EdoDocument, i)}:
            msg = db.get(EdoMessage, mid)
            if msg:
                IS.sync(db, db.get(MasterDeal, msg.master_deal_id), user)
        return {"events": new, "pages": pages, "cursor": state.after_index_key, "documents": len(touched)}
    except Exception as e:  # noqa: BLE001
        state.last_error = str(e)[:1000]
        db.flush()
        raise
