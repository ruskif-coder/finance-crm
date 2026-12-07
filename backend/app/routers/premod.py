# -*- coding: utf-8 -*-
"""«Трафики → Премодерация» (07.11.2026, экран по макету 08.11): очередь креативов SSP пакетами и наше согласование.

Права: `traffic_premod` — просмотр / правка (решение). Решения в SSP НЕ отправляются (владелец 07.11).
Очередь заполняет крон `app.premod.sync`; здесь только читаем её, пишем наши решения и — по кнопке админа —
один раз забираем очередь из SSP (`POST /sync`, владелец 01.12.2026).
"""
import logging
import threading
import time
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.audit import log_action
from app.database import get_db
from app.models import User
from app.permissions import get_permissions_for_user, require_permission
from app.premod import board as B
from app.premod import service, ssp
from app.premod.models import APPROVED, DECLINED

router = APIRouter()
log = logging.getLogger("premod")

VIEW = require_permission("traffic_premod", "view")
EDIT = require_permission("traffic_premod", "edit")
# Кнопка «Обновить» — ДОПОЛНИТЕЛЬНАЯ функция страницы (владелец 01.12.2026): отдельный ромб ◆ в строке
# «Трафики · Премодерация» конструктора ролей. Правка, а не просмотр: кнопка пишет строки очереди, и правило
# «ручка записи — не под просмотром» проверяется прибором `test_write_routes_need_more_than_view`.
SYNC = require_permission("traffic_premod", "sync")
VERDICT_IN = {"approved": APPROVED, "declined": DECLINED}

_REASONS_TTL = 3600
_reasons_cache = {"at": 0.0, "items": None}


def _reason_tree() -> List[dict]:
    """Дерево причин отказа SSP. Меняется редко — держим час в памяти процесса; сбой SSP — пустой список."""
    if _reasons_cache["items"] is None or time.time() - _reasons_cache["at"] > _REASONS_TTL:
        try:
            _reasons_cache.update(at=time.time(), items=ssp.fetch_reasons())
        except ssp.SspError as e:
            log.warning("премодерация: причины отказа не получены: %s", e)
            return _reasons_cache["items"] or []
    return _reasons_cache["items"]


@router.get("/count")
def count(db: Session = Depends(get_db), current_user: User = Depends(VIEW)):
    """Неразобранные пакеты — только число, для индикатора в меню."""
    return {"waiting": service.waiting_count(db)}


@router.get("/board")
def board(db: Session = Depends(get_db), current_user: User = Depends(VIEW)):
    """Весь экран одним ответом; контракт — `sampleData.js` макета."""
    perms = get_permissions_for_user(db, current_user)
    out = B.board(db, perms["traffic_premod"]["edit"], _reason_tree())
    # Кнопка «Обновить» — ромб ◆ в том же праве премодерации (`traffic_premod:sync`); экран не гадает по роли,
    # а берёт ответ сервера.
    out["can_sync"] = perms["traffic_premod"]["sync"]
    return out


# Кнопка «Обновить» (владелец 01.12.2026: «чтобы не дёргать вручную»): разовый сбор очереди SSP.
# В SSP НИЧЕГО не пишется — это тот же `app.premod.sync`, что запускает крон, только по кнопке.
# Замок на процесс: второй клик получает 409, а не второй обход кабинета SSP (там ~120 запросов разметки).
_SYNC_LOCK = threading.Lock()


@router.post("/sync")
def sync_now(db: Session = Depends(get_db), current_user: User = Depends(SYNC)):
    """Забрать очередь SSP сейчас — кнопка «Обновить».

    Доступ — ромб ◆ `sync` в праве «Трафики · Премодерация» (владелец 01.12.2026: «доп. функционал
    в рамках страницы, отдельным ромбом»). Права решать по креативам мало: кнопка не ставит вердикт,
    но дёргает внешний кабинет, и её выдают не всем, кто согласует. В SSP ничего не пишется.
    """
    from app.premod import sync as PS

    if not ssp.configured():
        raise HTTPException(409, "Кабинет SSP не настроен — синхронизация невозможна")
    if not _SYNC_LOCK.acquire(blocking=False):
        raise HTTPException(409, "Синхронизация уже идёт — подождите и обновите экран")
    try:
        stats = PS.sync(db)
    except ssp.SspError as e:
        log.warning("премодерация: ручная синхронизация не прошла: %s", e)
        raise HTTPException(502, f"Кабинет SSP не ответил: {e}")
    finally:
        _SYNC_LOCK.release()
    log_action(db, current_user, "premod_sync", "premod", None,
               f"вручную: забрано {stats.get('seen')}, новых {stats.get('new')}, ошибок {stats.get('failed')}")
    return {"stats": stats}


class DecisionIn(BaseModel):
    verdict: str
    request_ids: List[int]
    reason_code: Optional[int] = None
    comment: Optional[str] = None


def _reason_label(code: Optional[int]) -> Optional[str]:
    if code is None:
        return None
    for group in B.reasons_out(_reason_tree()):
        for item in group["items"]:
            if item["code"] == code:
                return item["label"]
    raise HTTPException(status_code=400, detail="Такой причины отказа у SSP нет — обновите страницу")


def _decision_view(db: Session, made, package_id: int) -> dict:
    names = service.user_names(db, [d.decided_by for d in made])
    return B.decision_out(made, names, {made[0].image_hash: package_id})


@router.post("/packages/{package_id}/decision")
def decision(package_id: int, payload: DecisionIn, db: Session = Depends(get_db),
             current_user: User = Depends(EDIT)):
    verdict = VERDICT_IN.get(payload.verdict)
    if verdict is None:
        raise HTTPException(status_code=400, detail="Решение — approved или declined")
    label = _reason_label(payload.reason_code) if verdict == DECLINED else None
    try:
        made = service.decide(db, current_user, package_id, verdict, payload.request_ids,
                              payload.reason_code, label, payload.comment)
    except service.DecisionError as e:
        raise HTTPException(status_code=400, detail=str(e))
    log_action(db, current_user, "premod_decide", "premod_package", package_id,
               f"{verdict}: заявок {len(made)}" + (f", причина {label}" if label else ""))
    db.commit()
    send = service.send_to_ssp(db, made)
    db.commit()
    out = _decision_view(db, made, package_id)
    out["sent"] = send["sent"]
    out["send_errors"] = send["errors"]
    return out


class BulkIn(BaseModel):
    package_ids: List[int]


@router.post("/bulk-approve")
def bulk_approve(payload: BulkIn, db: Session = Depends(get_db), current_user: User = Depends(EDIT)):
    """«Одобрить чистые»: пакеты без нарушений разом. Хоть один с нарушением — 409, не пишется ничего."""
    try:
        made = service.bulk_approve(db, current_user, payload.package_ids)
    except service.NotClean as e:
        db.rollback()
        return JSONResponse(status_code=409, content={"detail": str(e), "missing": e.missing})
    except service.DecisionError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    for package_id, decisions in zip(payload.package_ids, made):
        log_action(db, current_user, "premod_decide", "premod_package", package_id,
                   f"{APPROVED} разом («Одобрить чистые»): заявок {len(decisions)}")
    db.commit()
    service.send_to_ssp(db, [d for decisions in made for d in decisions])
    db.commit()
    return [_decision_view(db, d, i) for i, d in zip(payload.package_ids, made)]


@router.post("/decisions/{decision_id}/send")
def send_decision(decision_id: int, db: Session = Depends(get_db), current_user: User = Depends(EDIT)):
    """Повторить отправку сохранённого решения в SSP (после ошибки сети/флага)."""
    from app.premod.models import PremodDecision
    d = db.get(PremodDecision, decision_id)
    if d is None:
        raise HTTPException(status_code=404, detail="Решение не найдено")
    if not ssp.writes_enabled():
        raise HTTPException(status_code=409, detail="Запись в SSP выключена (PREMODE_WRITE)")
    res = service.send_to_ssp(db, [d])
    db.commit()
    return {"ok": not res["errors"], "sent": res["sent"], "errors": res["errors"]}


class CategoryIn(BaseModel):
    category: Optional[str] = None


@router.patch("/advertisers/{inn}")
def set_category(inn: str, payload: CategoryIn, db: Session = Depends(get_db), current_user: User = Depends(EDIT)):
    """Категория заказчика премодерации; проверки его пакетов пересчитываются сразу."""
    try:
        service.set_category(db, inn, payload.category)
    except service.UnknownAdvertiser as e:
        raise HTTPException(status_code=404, detail=str(e))
    log_action(db, current_user, "premod_category", "premod_advertiser", None,
               f"ИНН {inn}: категория «{(payload.category or '').strip() or 'не задана'}»")
    db.commit()
    return {"ok": True}
