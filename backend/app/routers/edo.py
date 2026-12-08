# -*- coding: utf-8 -*-
"""ЭДО, этап 1: заявки на подпись (04.12.2026, план `docs/ПЛАН_ЭДО_этап1.md`, версия 3).

Пока только чтение — список «Требует вашей подписи» и счётчик для бейджа. Создание заявок, черновики и поллер —
шаги 2–5; ручки появятся там же. Право `edo_requests`: владелец и бухгалтер.
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.permissions import require_permission
from app.routers.auth import get_current_user

router = APIRouter()

VIEW = require_permission("edo_requests", "view")
EDIT = require_permission("edo_requests", "edit")
SYNC = require_permission("master_deals_sign", "edit")


@router.post("/sync")
def sync_box(db: Session = Depends(get_db), user: User = Depends(get_current_user), _=Depends(SYNC)):
    """Один проход по ящику после курсора; кнопка/крон вызывают его, не трогая пакеты напрямую."""
    from app.edo import sync as SY
    try:
        out = SY.sync_box(db, user)
        db.commit()
        return out
    except Exception as e:  # noqa: BLE001 — ошибка уже записана в edo_sync_state.last_error
        db.rollback()
        raise HTTPException(502, f"Синхронизация ЭДО не прошла: {e}")

_SQL = text("""
    SELECT r.id, r.kind, r.state, r.reason, r.created_at,
           m.code AS package, m.status AS package_status,
           a.number AS annex_number, k.upd_no,
           coalesce(u.name, u.email) AS created_by
      FROM edo_requests r
      JOIN master_deals m ON m.id = r.master_deal_id
      LEFT JOIN edo_documents d ON d.id = r.document_id
      LEFT JOIN sales_annexes a ON a.id = d.annex_id
      LEFT JOIN master_deal_upds k ON k.id = d.upd_id
      LEFT JOIN users u ON u.id = r.created_by
     ORDER BY r.created_at DESC, r.id DESC""")


@router.get("/requests")
def requests_list(db: Session = Depends(get_db), user: User = Depends(get_current_user),
                  _=Depends(VIEW)):
    rows = [dict(x) for x in db.execute(_SQL).mappings().all()]
    return {"rows": rows, "count": len(rows)}


@router.post("/requests/{request_id}/cancel")
def request_cancel(request_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user),
                   _=Depends(EDIT)):
    """Передумали: заявка закрывается, документы не трогаем."""
    row = db.execute(text("SELECT id, state FROM edo_requests WHERE id = :i FOR UPDATE"), {"i": request_id}).mappings().first()
    if not row:
        raise HTTPException(404, "Заявка не найдена")
    if row["state"] not in ("ждёт подписи", "подписано, ждём подтверждения"):
        raise HTTPException(409, f"Заявка уже «{row['state']}»")
    db.execute(text("UPDATE edo_requests SET state='отклонена', closed_at=now(), closed_by=:u WHERE id=:i"),
               {"u": getattr(user, "id", None), "i": request_id})
    db.commit()
    return {"ok": True, "id": request_id}


@router.get("/requests/count")
def requests_count(db: Session = Depends(get_db), user: User = Depends(get_current_user),
                   _=Depends(VIEW)):
    n = db.execute(text("""
        SELECT count(*) FROM edo_requests
         WHERE state IN ('ждёт подписи', 'подписано, ждём подтверждения')""")).scalar() or 0
    return {"count": n}


@router.get("/config")
def edo_config(db: Session = Depends(get_db), user: User = Depends(get_current_user), _=Depends(VIEW)):
    """Настроен ли Диадок — без секретов: только флаг и имена недостающих переменных."""
    from app.edo import client as C
    return C.config()

