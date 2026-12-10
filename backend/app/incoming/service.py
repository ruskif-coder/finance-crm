# -*- coding: utf-8 -*-
"""Операции входящего реестра: импорт файла, утверждение, отказ.

Правило: реестр только наполняется импортом; операция создаётся лишь при явном
утверждении владельцем. Ошибка/сомнение — статус, а не догадка.
"""
from __future__ import annotations

import os
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy import func, or_
from sqlalchemy.orm import Session, selectinload

from app.diadoc_models import DiadocDocument, OperationDocument
from app.final_recon.money import r2
from app.incoming.models import IncomingDocumentItem, IncomingPackage, IncomingSyncState
from app.incoming.parser import parse_document
from app.models import Counterparty, Operation

UPLOAD_DIR = Path(os.getenv("INCOMING_UPLOAD_DIR", "/app/uploads/incoming"))
PACKAGE_STATUSES = ("получен", "разбирается", "ждём счёт", "требует связки",
                    "на утверждении", "утверждён", "отклонён", "ошибка", "архив")


def ingest_link(db: Session, url: str, *, user_id: Optional[int] = None) -> IncomingPackage:
    """Забрать конкретный документ по ссылке Диадока (ручной вход в реестр)."""
    import httpx
    from urllib.parse import parse_qs, urlparse
    from app.edo.client import DiadokClient

    q = parse_qs(urlparse(url).query)
    letter = (q.get("letterId") or [""])[0]
    entity = (q.get("documentId") or [""])[0]
    if not letter or not entity:
        raise ValueError("В ссылке нет letterId/documentId")
    client = DiadokClient()
    msg = client.get_message(letter, entity)
    info = {}
    for e in msg.get("Entities") or []:
        if e.get("EntityId") == entity:
            info = e.get("DocumentInfo") or {}
            break
    token = client._headers()["Authorization"]
    box = client.resolve_box()
    with httpx.Client(timeout=60) as h:
        r = h.get(f"{client.url}/GetEntityContent",
                  params={"boxId": box, "messageId": letter, "entityId": entity},
                  headers={"Authorization": token})
        r.raise_for_status()
        data = r.content
    if len(data) > 20 * 1024 * 1024:
        raise ValueError("Документ больше 20 МБ")
    filename = info.get("FileName") or f"{entity}.pdf"
    existing = db.query(IncomingPackage).filter(IncomingPackage.message_id == letter).first()
    return ingest_file(db, filename, data, user_id=user_id, source="diadoc",
                       metadata={"EntityId": entity, "MessageId": letter, "DocumentInfo": info},
                       package_id=existing.id if existing else None, letter_id=letter,
                       box_id=box, link=url, document_id=entity)


def D(v):
    if v is None:
        return None
    return r2(float(v))


def norm_number(v: Optional[str]) -> str:
    s = re.sub(r"[№\s]", "", str(v or "")).lower()
    return s.lstrip("0") or s


def _save_file(filename: str, data: bytes) -> str:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    suffix = Path(filename or "document.pdf").suffix.lower()[:10] or ".bin"
    rel = f"incoming/{uuid.uuid4().hex}{suffix}"
    (UPLOAD_DIR.parent / rel).write_bytes(data)
    return rel


def _parse_items(db: Session, doc: DiadocDocument, parsed: dict) -> None:
    for x in parsed.get("items") or []:
        db.add(IncomingDocumentItem(
            document_id=doc.id,
            no=x.get("no"),
            description=(x.get("description") or "Без описания")[:5000],
            qty=x.get("qty"),
            unit=(x.get("unit") or None),
            price=x.get("price"),
            sum=x.get("sum"),
            vat=x.get("vat"),
            total=x.get("total") if x.get("total") is not None else x.get("sum"),
            vat_rate=x.get("vat_rate") or parsed.get("vat_rate") or None,
            confidence=parsed.get("confidence"),
            raw={"source": parsed.get("method"), "number": x.get("no")},
        ))


def _apply_package(pkg: IncomingPackage, parsed: dict) -> None:
    pkg.supplier_inn = parsed.get("seller_inn") or pkg.supplier_inn
    pkg.supplier_kpp = parsed.get("seller_kpp") or pkg.supplier_kpp
    pkg.supplier_name = (parsed.get("seller") or pkg.supplier_name or "")[:500] or None
    pkg.service_month = parsed.get("service_month") or pkg.service_month
    pkg.service_month_source = parsed.get("service_month_source") or pkg.service_month_source
    if parsed.get("total") is not None:
        pkg.total = parsed["total"]
    if parsed.get("vat") is not None:
        pkg.vat = parsed["vat"]
    pkg.updated_at = datetime.utcnow()


def _package_status(db: Session, pkg: IncomingPackage) -> str:
    docs = pkg.documents
    if any(d.document_kind == "счёт" for d in docs):
        return "на утверждении"
    if any(d.document_kind == "УПД" for d in docs):
        return "ждём счёт"
    return "получен"


def ingest_file(db: Session, filename: str, data: bytes, *, user_id: Optional[int] = None,
                source: str = "manual", metadata: Optional[dict] = None,
                package_id: Optional[int] = None, letter_id: Optional[str] = None,
                box_id: Optional[str] = None, link: Optional[str] = None,
                document_id: Optional[str] = None) -> IncomingPackage:
    parsed = parse_document(filename, data, metadata)
    pkg = db.get(IncomingPackage, package_id) if package_id else None
    if pkg is None:
        pkg = IncomingPackage(
            message_id=(metadata or {}).get("MessageId") or None,
            letter_id=letter_id or (metadata or {}).get("LetterId"),
            box_id=box_id or (metadata or {}).get("BoxId") or "manual",
            source=source, status="разбирается",
        )
        db.add(pkg)
        db.flush()
    _apply_package(pkg, parsed)
    kind = parsed.get("kind") or "прочее"
    doc_id = document_id or (metadata or {}).get("EntityId") or f"manual-{uuid.uuid4().hex}"
    doc = (db.query(DiadocDocument)
           .filter(DiadocDocument.document_id == doc_id).first())
    if doc is None:
        doc = DiadocDocument(
            box_id=pkg.box_id or "manual", letter_id=pkg.letter_id or pkg.message_id or f"manual-{pkg.id}",
            document_id=doc_id, doc_type=kind, direction="incoming",
            file_name=filename, link=link, imported_by=user_id,
        )
        db.add(doc)
        db.flush()
    doc.package_id = pkg.id
    doc.entity_id = (metadata or {}).get("EntityId") or doc.entity_id
    doc.source = source
    doc.document_kind = kind
    doc.parse_status = parsed.get("parse_status") or "manual"
    doc.parse_confidence = parsed.get("confidence")
    doc.review_status = "ожидает"
    doc.file_path = _save_file(filename, data)
    doc.raw_text = (parsed.get("text") or "")[:2_000_000] or None
    doc.metadata_json = {"parser": parsed.get("method"), "kind": kind,
                         "vat_rate": parsed.get("vat_rate"), "service_month": parsed.get("service_month")}
    doc.number = parsed.get("number")
    doc.number_norm = norm_number(parsed.get("number"))
    doc.doc_date = parsed.get("date")
    doc.total = parsed.get("total")
    doc.vat = parsed.get("vat")
    doc.counterparty_inn = parsed.get("seller_inn")
    doc.counterparty_kpp = parsed.get("seller_kpp")
    doc.counterparty_name = parsed.get("seller")
    cp = None
    if doc.counterparty_inn:
        cp = db.query(Counterparty).filter(Counterparty.inn == doc.counterparty_inn).first()
        if cp is not None:
            doc.counterparty_id = cp.id
    # повторная загрузка того же документа заменяет позиции, а не плодит дубли
    db.query(IncomingDocumentItem).filter(IncomingDocumentItem.document_id == doc.id).delete()
    _parse_items(db, doc, parsed)
    db.flush()
    pkg.status = _package_status(db, pkg)
    db.flush()
    return pkg


def serialize(db: Session, pkg: IncomingPackage, with_items: bool = False) -> dict:
    docs = []
    for d in pkg.documents:
        row = {
            "id": d.id, "kind": d.document_kind or d.doc_type, "number": d.number, "date": d.doc_date,
            "file_name": d.file_name, "link": d.link, "parse_status": d.parse_status,
            "review_status": d.review_status, "confidence": float(d.parse_confidence) if d.parse_confidence else None,
            "total": D(d.total), "vat": D(d.vat), "entity_id": d.entity_id,
        }
        if with_items:
            row["items"] = [{"no": x.no, "description": x.description, "qty": D(x.qty), "unit": x.unit,
                             "price": D(x.price), "sum": D(x.sum), "vat": D(x.vat), "total": D(x.total)}
                            for x in d.items]
        docs.append(row)
    return {
        "id": pkg.id, "message_id": pkg.message_id, "letter_id": pkg.letter_id, "source": pkg.source,
        "supplier": {"inn": pkg.supplier_inn, "kpp": pkg.supplier_kpp, "name": pkg.supplier_name},
        "service_month": pkg.service_month, "service_month_source": pkg.service_month_source,
        "status": pkg.status, "total": D(pkg.total), "vat": D(pkg.vat), "currency": pkg.currency,
        "received_at": pkg.received_at.isoformat() if pkg.received_at else None,
        "approved_at": pkg.approved_at.isoformat() if pkg.approved_at else None,
        "comment": pkg.comment, "group_evidence": pkg.group_evidence or {}, "documents": docs,
    }


def list_packages(db: Session, *, status: Optional[str] = None, q: Optional[str] = None,
                  month: Optional[str] = None, skip: int = 0, limit: int = 100) -> list:
    query = db.query(IncomingPackage).options(selectinload(IncomingPackage.documents))
    if status:
        query = query.filter(IncomingPackage.status == status)
    if month:
        query = query.filter(IncomingPackage.service_month == month)
    if q:
        s = f"%{q.strip()}%"
        query = query.filter(or_(IncomingPackage.supplier_name.ilike(s), IncomingPackage.supplier_inn.ilike(s),
                                 IncomingPackage.message_id.ilike(s)))
    return query.order_by(IncomingPackage.received_at.desc(), IncomingPackage.id.desc()).offset(skip).limit(limit).all()


def _invoice(pkg: IncomingPackage) -> Optional[DiadocDocument]:
    return next((d for d in pkg.documents if d.document_kind == "счёт"), None)


def _existing_operation(db: Session, cp: Counterparty, invoice: DiadocDocument, total: float):
    return (db.query(Operation)
            .filter(Operation.counterparty_id == cp.id,
                    func.lower(func.coalesce(Operation.invoice, "")) == (invoice.number or "").lower(),
                    Operation.invoice_date == invoice.doc_date,
                    func.abs(func.coalesce(Operation.expense, 0) - total) <= 1)
            .first())


def approve(db: Session, pkg: IncomingPackage, user, *, service_month: str,
            pay_plan: bool = True, article_id: Optional[int] = None) -> dict:
    if pkg.status not in ("на утверждении", "требует связки"):
        raise ValueError("Пакет не на утверждении")
    inv = _invoice(pkg)
    if inv is None:
        raise ValueError("Нет счёта — утверждать нечего, ждём счёт")
    if not re.match(r"^\d{4}-\d{2}$", service_month or ""):
        raise ValueError("Не выбран месяц услуги")
    total = float(inv.total or pkg.total or 0)
    if total <= 0:
        raise ValueError("Не определена сумма счёта")
    cp = db.get(Counterparty, inv.counterparty_id) if inv.counterparty_id else None
    if cp is None and inv.counterparty_inn:
        cp = db.query(Counterparty).filter(Counterparty.inn == inv.counterparty_inn).first()
    if cp is None:
        raise ValueError("Контрагент не найден по ИНН — создайте/свяжите вручную")
    existing = _existing_operation(db, cp, inv, total)
    if existing is not None:
        op = existing
    else:
        own = db.query(Counterparty).filter(Counterparty.is_own_company.is_(True)).first()
        rate = 0.0
        net = float(inv.total or 0) - float(inv.vat or 0)
        if net > 0 and inv.vat:
            rate = r2(float(inv.vat) / net * 100)
        first = next((x for d in pkg.documents for x in d.items), None)
        desc = (first.description if first is not None else (pkg.supplier_name or "Оплата по счёту"))[:500]
        op = Operation(
            date=date.today(), status="ПЛАН ОПЛАТ", income=0, expense=total,
            bank=None, period=service_month, vat_rate=rate, vat_fact=float(inv.vat or 0),
            article_id=article_id, counterparty_id=cp.id, own_company_id=own.id if own else None,
            invoice=inv.number, invoice_date=inv.doc_date, description=desc,
            document_link=inv.link, created_by=getattr(user, "id", None),
        )
        db.add(op)
        db.flush()
    for d in pkg.documents:
        linked = db.query(OperationDocument).filter(
            OperationDocument.operation_id == op.id, OperationDocument.document_id == d.id).first()
        if linked is None:
            db.add(OperationDocument(operation_id=op.id, document_id=d.id,
                                     match_rule="incoming_approved", role=d.document_kind))
        d.review_status = "утверждён" if d.document_kind in ("счёт", "УПД") else "связан"
        d.approved_at, d.approved_by = datetime.utcnow(), getattr(user, "id", None)
    pkg.status = "утверждён"
    pkg.service_month = service_month
    pkg.service_month_source = pkg.service_month_source or "вручную"
    pkg.approved_at, pkg.approved_by = datetime.utcnow(), getattr(user, "id", None)
    if pay_plan:
        op.pay_plan_at = datetime.utcnow()
        op.pay_plan_by = getattr(user, "id", None)
    db.flush()
    return {"package": serialize(db, pkg), "operation_id": op.id, "existing": existing is not None,
            "pay_plan": bool(pay_plan)}


def reject(db: Session, pkg: IncomingPackage, user, reason: str) -> dict:
    if not (reason or "").strip():
        raise ValueError("Причина отказа обязательна")
    pkg.status = "отклонён"
    pkg.comment = reason.strip()[:1000]
    pkg.approved_at, pkg.approved_by = datetime.utcnow(), getattr(user, "id", None)
    for d in pkg.documents:
        d.review_status = "отклонён"
    db.flush()
    return serialize(db, pkg)


def sync_incoming(db: Session, *, user_id: Optional[int] = None,
                  since_days: int = 30, page_size: int = 100, max_pages: int = 20) -> dict:
    """Один проход по входящим событиям Диадока. Крон не вызывает — только кнопка.

    Курсор лежит в `incoming_sync_state`; повторный запуск продолжает с него.
    """
    import httpx
    from app.edo.client import DiadokClient

    client = DiadokClient()
    box = client.resolve_box()
    state = db.get(IncomingSyncState, box)
    if state is None:
        state = IncomingSyncState(box_id=box, pages=0)
        db.add(state)
        db.flush()
    request = {"PopulateDocuments": True, "InjectEntityContent": False, "Limit": page_size}
    if state.after_index_key:
        request["AfterIndexKey"] = state.after_index_key
    else:
        frm = datetime.now(timezone.utc) - timedelta(days=since_days)
        request["Filter"] = {"FromTimestamp": {"Ticks": int((frm - datetime(1, 1, 1, tzinfo=timezone.utc)).total_seconds() * 10_000_000)}}
    seen_docs, imported, skipped, pages, has_more = 0, 0, 0, 0, False
    try:
        while pages < max_pages:
            raw = client._call("POST", "/V5/GetDocflowEvents",
                               params={"boxId": box.split("@", 1)[0]}, json=request)
            events = raw.get("Events") or []
            pages += 1
            for event in events:
                doc = event.get("Document") or {}
                did = doc.get("DocumentId") or {}
                mid, entity = did.get("MessageId"), did.get("EntityId")
                if not mid or not entity:
                    continue
                seen_docs += 1
                try:
                    msg = client.get_message(mid, entity)
                    info = next((e.get("DocumentInfo") or {} for e in (msg.get("Entities") or [])
                                 if e.get("EntityId") == entity), {})
                except Exception:
                    skipped += 1
                    continue
                if (info.get("DocumentDirection") or "") != "Inbound":
                    continue
                if info.get("IsDeleted"):
                    skipped += 1
                    continue
                existing = db.query(DiadocDocument).filter(DiadocDocument.document_id == entity).first()
                if existing is not None and existing.parse_status not in ("manual", "ожидает"):
                    skipped += 1
                    continue
                token = client._headers()["Authorization"]
                try:
                    with httpx.Client(timeout=60) as h:
                        r = h.get(f"{client.url}/GetEntityContent",
                                  params={"boxId": box, "messageId": mid, "entityId": entity},
                                  headers={"Authorization": token})
                        r.raise_for_status()
                        data = r.content
                except Exception:
                    skipped += 1
                    continue
                if len(data) > 20 * 1024 * 1024:
                    skipped += 1
                    continue
                name = info.get("FileName") or f"{entity}.pdf"
                if data.startswith(b"%PDF") and not name.lower().endswith(".pdf"):
                    name = f"{entity}.pdf"
                if data.lstrip().startswith(b"<?xml") and not name.lower().endswith(".xml"):
                    name = f"{entity}.xml"
                pkg = db.query(IncomingPackage).filter(IncomingPackage.message_id == mid).first()
                ingest_file(db, name, data, user_id=user_id, source="diadoc",
                            metadata={"EntityId": entity, "MessageId": mid, "DocumentInfo": info},
                            package_id=pkg.id if pkg else None, letter_id=mid, box_id=box,
                            document_id=entity)
                imported += 1
            if events:
                state.after_index_key = events[-1].get("IndexKey")
                request["AfterIndexKey"] = state.after_index_key
            if not events or len(events) < page_size:
                break
            if pages >= max_pages:
                has_more = True
                break
        state.last_run_at = datetime.utcnow()
        state.last_error = None
        state.pages = pages
        db.flush()
        return {"events": seen_docs, "imported": imported, "skipped": skipped, "pages": pages,
                "has_more": has_more, "cursor": state.after_index_key}
    except Exception as e:
        state.last_error = str(e)[:1000]
        db.flush()
        raise
