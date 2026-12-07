# -*- coding: utf-8 -*-
"""ЭДО, этап 1: заявки на подпись (04.12.2026, план `docs/ПЛАН_ЭДО_этап1.md`, версия 3).

Пока только чтение — список «Требует вашей подписи» и счётчик для бейджа. Создание заявок, черновики и поллер —
шаги 2–5; ручки появятся там же. Право `edo_requests`: владелец и бухгалтер.
"""
from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.permissions import require_permission
from app.routers.auth import get_current_user

router = APIRouter()

VIEW = require_permission("edo_requests", "view")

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

