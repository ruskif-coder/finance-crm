# -*- coding: utf-8 -*-
"""Источник документа: ссылка Диадока.

Ссылка вида `https://diadoc.kontur.ru/<box>/Document/Show?letterId=...&documentId=...`.
Забор один и тот же у входящих ЭДО (`ingest_link`) и у формы операции, поэтому он
живёт здесь, а не двумя копиями похода в Диадок. Разбор содержимого — `parse_document`
в `docparse/parser.py`; этот модуль только отдаёт байты и метаданные документа.
"""
from __future__ import annotations

import httpx
from urllib.parse import parse_qs, urlparse

from app.edo.client import DiadokClient

DIADOC_HOST = "diadoc.kontur.ru"
MAX_BYTES = 20 * 1024 * 1024


def _link_ids(url: str) -> tuple[str, str]:
    """Достать letterId/documentId из ссылки на документ Диадока."""
    raw = (url or "").strip()
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or (parsed.hostname or "").lower() != DIADOC_HOST:
        raise ValueError("Нужна ссылка Диадока вида https://diadoc.kontur.ru/…/Document/Show?letterId=…&documentId=…")
    q = parse_qs(parsed.query)
    letter = (q.get("letterId") or [""])[0].strip()
    entity = (q.get("documentId") or [""])[0].strip()
    if not letter or not entity:
        raise ValueError("В ссылке нет letterId/documentId — скопируй ссылку из карточки документа целиком")
    return letter, entity


def _fetch_content(client: DiadokClient, box: str, letter: str, entity: str) -> bytes:
    token = client._headers()["Authorization"]
    with httpx.Client(timeout=60) as h:
        r = h.get(f"{client.url}/GetEntityContent",
                  params={"boxId": box, "messageId": letter, "entityId": entity},
                  headers={"Authorization": token})
    if r.status_code in (401, 403):
        raise ValueError("Диадок не дал доступ к документу — проверь, что ссылка из нашего ящика")
    if r.status_code == 404:
        raise ValueError("Документ не найден в Диадоке — возможно, ссылка устарела или документ удалён")
    r.raise_for_status()
    return r.content


def _file_name(info: dict, entity: str, data: bytes) -> str:
    """Имя файла для парсера: расширение важнее метаданных (XML/PDF приходят с разными именами)."""
    name = info.get("FileName") or f"{entity}.pdf"
    if data.startswith(b"%PDF") and not name.lower().endswith(".pdf"):
        name = f"{entity}.pdf"
    if data.lstrip().startswith(b"<?xml") and not name.lower().endswith(".xml"):
        name = f"{entity}.xml"
    return name


def fetch_link(url: str) -> dict:
    """Забрать документ по ссылке Диадока. Возвращает содержимое и метаданные без записи в БД."""
    raw = (url or "").strip()
    letter, entity = _link_ids(raw)
    client = DiadokClient()
    msg = client.get_message(letter, entity)
    info = next((e.get("DocumentInfo") or {} for e in msg.get("Entities") or []
                 if e.get("EntityId") == entity), {})
    box = client.resolve_box()
    data = _fetch_content(client, box, letter, entity)
    if len(data) > MAX_BYTES:
        raise ValueError("Документ больше 20 МБ — разбор в форме не поддерживается")
    filename = _file_name(info, entity, data)
    metadata = {
        "EntityId": entity, "MessageId": letter, "DocumentInfo": info,
        "DocumentType": info.get("DocumentType") or "", "TypeNamedId": info.get("TypeNamedId") or "",
    }
    return {
        "url": raw, "filename": filename, "data": data, "message_id": letter,
        "box_id": box, "entity_id": entity, "metadata": metadata,
        "direction": info.get("DocumentDirection") or None,
    }
