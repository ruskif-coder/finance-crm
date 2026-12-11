# -*- coding: utf-8 -*-
"""Прямая ссылка на документ в кабинете Диадока.

Формат кабинета: `https://diadoc.kontur.ru/<BoxId>/Document/Show?letterId=<MessageId>&documentId=<EntityId>`.
Ссылку храним в `edo_documents.web_link`, чтобы не собирать её на каждом экране и не терять
при смене ящика/организации.
"""
from typing import Optional

from app.edo.client import config


def web_link(message_id: Optional[str], entity_id: Optional[str]) -> Optional[str]:
    mid = (message_id or "").strip()
    eid = (entity_id or "").strip()
    box = (config().get("box_id") or "").strip()
    if not (mid and eid and box):
        return None
    return f"https://diadoc.kontur.ru/{box}/Document/Show?letterId={mid}&documentId={eid}"
