# -*- coding: utf-8 -*-
"""HTTP-контур входящих ЭДО: реестр, загрузка, утверждение, отказ."""
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.incoming import service as svc
from app.incoming.models import IncomingPackage, IncomingSyncState
from app.models import User
from app.permissions import require_permission

router = APIRouter()
MAX_BYTES = 20 * 1024 * 1024


class ApproveIn(BaseModel):
    service_month: str = Field(pattern=r"^\d{4}-\d{2}$")
    pay_plan: bool = True
    article_id: Optional[int] = None


class RejectIn(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


class LinkIn(BaseModel):
    url: str = Field(min_length=10, max_length=4000)


def _package(db: Session, package_id: int) -> IncomingPackage:
    pkg = db.get(IncomingPackage, package_id)
    if pkg is None:
        raise HTTPException(404, "Пакет не найден")
    return pkg


@router.get("")
def list_incoming(status: Optional[str] = None, q: Optional[str] = None,
                  service_month: Optional[str] = None, skip: int = Query(0, ge=0),
                  limit: int = Query(100, ge=1, le=500), db: Session = Depends(get_db),
                  current_user: User = Depends(require_permission("edo_incoming", "view"))):
    rows = svc.list_packages(db, status=status, q=q, month=service_month, skip=skip, limit=limit)
    return {"items": [svc.serialize(db, p) for p in rows], "total": len(rows)}


@router.get("/count")
def incoming_count(db: Session = Depends(get_db),
                   current_user: User = Depends(require_permission("edo_incoming", "view"))):
    rows = db.query(IncomingPackage.status, func.count(IncomingPackage.id)).group_by(IncomingPackage.status).all()
    counts = {k: v for k, v in rows}
    return {"total": sum(counts.values()), "by_status": counts,
            "review": counts.get("на утверждении", 0), "wait_invoice": counts.get("ждём счёт", 0),
            "group": counts.get("требует связки", 0), "error": counts.get("ошибка", 0)}


@router.get("/sync-state")
def incoming_sync_state(db: Session = Depends(get_db),
                        current_user: User = Depends(require_permission("edo_incoming", "view"))):
    row = db.query(IncomingSyncState).order_by(IncomingSyncState.last_run_at.desc().nullslast()).first()
    if row is None:
        return {"last_run_at": None, "last_error": None, "pages": 0, "has_cursor": False}
    return {"last_run_at": row.last_run_at.isoformat() if row.last_run_at else None,
            "last_error": row.last_error, "pages": row.pages or 0,
            "has_cursor": bool(row.after_index_key)}


@router.post("/sync")
def sync_incoming(since_days: int = Query(30, ge=1, le=365),
                  db: Session = Depends(get_db),
                  current_user: User = Depends(require_permission("edo_incoming", "edit"))):
    """Ручной проход по входящим Диадока. Крон не вызывает — только эта кнопка/ручка."""
    try:
        out = svc.sync_incoming(db, user_id=current_user.id, since_days=since_days)
        db.commit()
        return out
    except Exception as e:  # noqa: BLE001
        db.rollback()
        raise HTTPException(400, f"Синхронизация не прошла: {e}")


@router.post("/upload")
async def upload_incoming(file: UploadFile = File(...), package_id: Optional[int] = Form(None),
                          letter_id: Optional[str] = Form(None), box_id: Optional[str] = Form(None),
                          link: Optional[str] = Form(None), entity_id: Optional[str] = Form(None),
                          db: Session = Depends(get_db),
                          current_user: User = Depends(require_permission("edo_incoming", "edit"))):
    data = await file.read()
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Файл больше 20 МБ")
    meta = {"EntityId": entity_id, "LetterId": letter_id, "BoxId": box_id}
    try:
        pkg = svc.ingest_file(db, file.filename or "document.pdf", data, user_id=current_user.id,
                              source="manual", metadata=meta, package_id=package_id,
                              letter_id=letter_id, box_id=box_id, link=link, document_id=entity_id)
        db.commit()
        db.refresh(pkg)
        return svc.serialize(db, pkg, with_items=True)
    except Exception as e:  # noqa: BLE001
        db.rollback()
        raise HTTPException(400, f"Не удалось разобрать документ: {e}")


@router.post("/from-link")
def incoming_from_link(payload: LinkIn, db: Session = Depends(get_db),
                       current_user: User = Depends(require_permission("edo_incoming", "edit"))):
    """Добавить конкретный счёт/УПД по ссылке Диадока (для старых ручных загрузок)."""
    try:
        pkg = svc.ingest_link(db, payload.url, user_id=current_user.id)
        db.commit()
        db.refresh(pkg)
        return svc.serialize(db, pkg, with_items=True)
    except Exception as e:  # noqa: BLE001
        db.rollback()
        raise HTTPException(400, f"Не удалось забрать документ: {e}")


@router.get("/{package_id}")
def get_incoming(package_id: int, db: Session = Depends(get_db),
                 current_user: User = Depends(require_permission("edo_incoming", "view"))):
    return svc.serialize(db, _package(db, package_id), with_items=True)


@router.post("/{package_id}/approve")
def approve_incoming(package_id: int, payload: ApproveIn, db: Session = Depends(get_db),
                     current_user: User = Depends(require_permission("edo_incoming", "approve"))):
    pkg = _package(db, package_id)
    try:
        out = svc.approve(db, pkg, current_user, service_month=payload.service_month,
                          pay_plan=payload.pay_plan, article_id=payload.article_id)
        db.commit()
        db.refresh(pkg)
        return out
    except ValueError as e:
        db.rollback()
        raise HTTPException(400, str(e))


@router.post("/{package_id}/reject")
def reject_incoming(package_id: int, payload: RejectIn, db: Session = Depends(get_db),
                    current_user: User = Depends(require_permission("edo_incoming", "edit"))):
    pkg = _package(db, package_id)
    try:
        out = svc.reject(db, pkg, current_user, payload.reason)
        db.commit()
        return out
    except ValueError as e:
        db.rollback()
        raise HTTPException(400, str(e))
