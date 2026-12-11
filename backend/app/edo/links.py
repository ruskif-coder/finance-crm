# -*- coding: utf-8 -*-
"""Прямая ссылка на документ в кабинете Диадока.

Формат кабинета: `https://diadoc.kontur.ru/<BoxId>/Document/Show?letterId=<MessageId>&documentId=<EntityId>`.
Ссылку храним в `edo_documents.web_link`, чтобы не собирать её на каждом экране и не терять
при смене ящика/организации.
"""
from typing import Optional

from app.edo.client import config


def box_id(db=None) -> Optional[str]:
    """Ящик для ссылки: из `edo_sync_state` (реальный boxId), затем из env."""
    if db is not None:
        try:
            from app.edo.models import EdoSyncState
            row = (db.query(EdoSyncState).filter(EdoSyncState.box_id.isnot(None))
                   .order_by(EdoSyncState.id.desc()).first())
            if row is not None and row.box_id:
                return row.box_id.split("@", 1)[0]
        except Exception:  # noqa: BLE001 — ссылка не должна ронять синк
            pass
    return (config().get("box_id") or "").strip().split("@", 1)[0] or None


def web_link(message_id: Optional[str], entity_id: Optional[str], box: Optional[str] = None,
             db=None) -> Optional[str]:
    mid = (message_id or "").strip()
    eid = (entity_id or "").strip()
    box = (box or box_id(db) or "").strip().split("@", 1)[0]
    if not (mid and eid and box):
        return None
    return f"https://diadoc.kontur.ru/{box}/Document/Show?letterId={mid}&documentId={eid}"
