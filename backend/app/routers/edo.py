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
           r.master_deal_id, r.document_id, r.annulment_id,
           m.code AS package, m.status AS package_status,
           d.kind AS document_kind, d.entity_id, d.web_link,
           em.message_id AS remote_message_id,
           a.number AS annex_number, k.upd_no,
           coalesce(u.name, u.email) AS created_by
      FROM edo_requests r
      JOIN master_deals m ON m.id = r.master_deal_id
      JOIN edo_messages em ON em.id = r.message_id
      LEFT JOIN edo_documents d ON d.id = r.document_id
      LEFT JOIN sales_annexes a ON a.id = d.annex_id
      LEFT JOIN master_deal_upds k ON k.id = d.upd_id
      LEFT JOIN users u ON u.id = r.created_by
     WHERE r.state IN ('ждёт подписи', 'подписано, ждём подтверждения')
     ORDER BY r.created_at DESC, r.id DESC""")


@router.get("/requests")
def requests_list(db: Session = Depends(get_db), user: User = Depends(get_current_user),
                  _=Depends(VIEW)):
    """Только живые заявки; у каждой — документ, EntityId и прямая ссылка в кабинет."""
    rows = []
    from app.edo.links import web_link
    for x in db.execute(_SQL).mappings().all():
        row = dict(x)
        row["web_link"] = row.get("web_link") or web_link(row.get("remote_message_id"),
                                                          row.get("entity_id"), db=db)
        row["preflight_url"] = f"/master-deals/{row['package']}/edo/annul/preflight"
        rows.append(row)
    return {"rows": rows, "count": len(rows)}


@router.post("/requests/{request_id}/cancel")
def request_cancel(request_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user),
                   _=Depends(EDIT)):
    """Передумали: закрываем заявку и, если это аннулирование, снимаем документы/замок."""
    from app.edo import annulment as AN
    try:
        out = AN.cancel_request(db, request_id, user)
        db.commit()
    except ValueError as e:
        db.rollback()
        raise HTTPException(409, str(e))
    return {"ok": True, "id": request_id, **out}


@router.get("/requests/count")
def requests_count(db: Session = Depends(get_db), user: User = Depends(get_current_user),
                   _=Depends(VIEW)):
    n = db.execute(text("""
        SELECT count(*) FROM edo_requests r
          JOIN edo_messages em ON em.id = r.message_id
          LEFT JOIN edo_annulments an ON an.id = r.annulment_id
         WHERE r.state IN ('ждёт подписи', 'подписано, ждём подтверждения')
           AND (r.kind = 'аннулировать' AND an.state IN ('ждёт подписи', 'ждёт аннулирования')
                OR r.kind = 'отправить' AND em.state = 'черновик')""")).scalar() or 0
    return {"count": n}


@router.get("/config")
def edo_config(db: Session = Depends(get_db), user: User = Depends(get_current_user), _=Depends(VIEW)):
    """Настроен ли Диадок — без секретов: только флаг и имена недостающих переменных."""
    from app.edo import client as C
    return C.config()
