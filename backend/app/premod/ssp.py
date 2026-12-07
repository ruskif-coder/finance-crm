# -*- coding: utf-8 -*-
"""Чтение и запись решений модерации SSP.

Чтение очереди — всегда (владелец 07.11.2026). Запись `approve`/`decline` — только при явном `PREMODE_WRITE=on`
и `EXTERNAL_WRITES` не off; список uuid можно ограничить `PREMODE_WRITE_UUIDS` (через запятую, `*` — все).
Запись необратима: креатив уходит площадкам.
"""
import os
from typing import List

import httpx

from app import external_writes as EW
from app.dsp import admin

PAGE = 1000
TIMEOUT = 30.0


class SspError(RuntimeError):
    """Сбой SSP; текст без адреса кабинета."""


def configured() -> bool:
    return admin.configured()


def writes_enabled() -> bool:
    return ((os.getenv("PREMODE_WRITE") or "").strip().lower() in ("on", "1", "true")) and EW.allowed()


def _uuid_allowed(uuid: str) -> bool:
    raw = (os.getenv("PREMODE_WRITE_UUIDS") or "").strip()
    if not raw:
        return False                 # список обязателен: без него запись не включается «на всех»
    if raw == "*":
        return True
    return uuid in {x.strip() for x in raw.split(",") if x.strip()}


def _client() -> httpx.Client:
    return httpx.Client(timeout=admin.TIMEOUT)


def fetch_list() -> List[dict]:
    """Все заявки модерации, постранично."""
    url = os.getenv("DSP_ADMIN_API_URL")
    out: List[dict] = []
    try:
        with _client() as c:
            admin._login(c, url)
            while True:
                res = admin._rpc(c, url, "creativeModeration.getList",
                                 {"filter": {"limit": PAGE, "offset": len(out)}}, 2) or {}
                items = res.get("items") or []
                out.extend(items)
                if not items or len(out) >= int(res.get("total") or 0):
                    return out
    except admin.AdminError as e:
        raise SspError(str(e)) from None


def fetch_reasons() -> List[dict]:
    """Дерево причин отказа: `{id, number, level, title, canSelected}`."""
    url = os.getenv("DSP_ADMIN_API_URL")
    try:
        with _client() as c:
            admin._login(c, url)
            return admin._rpc(c, url, "creativeModeration.getRefusalReasons", {}, 3) or []
    except admin.AdminError as e:
        raise SspError(str(e)) from None


def _write(method: str, params: dict, uuid: str):
    """Запись решения. Без флага — отказ ДО сети; без uuid в списке — тоже."""
    if not writes_enabled():
        raise SspError("запись в SSP выключена (PREMODE_WRITE/EXTERNAL_WRITES)")
    if not configured():
        raise SspError("SSP не настроен: нет DSP_ADMIN_API_URL/входа")
    if not _uuid_allowed(uuid):
        raise SspError("uuid нет в PREMODE_WRITE_UUIDS — запись не разрешена")
    url = os.getenv("DSP_ADMIN_API_URL")
    try:
        with _client() as c:
            admin._login(c, url)
            res = admin._rpc(c, url, method, params, 4)
    except admin.AdminError as e:
        raise SspError(str(e)) from None
    if res is not True:
        raise SspError(f"{method}: SSP ответил не true")
    return True


def approve(uuid: str) -> bool:
    return _write("creativeModeration.approve", {"uuid": uuid}, uuid)


def decline(uuid: str, reason: int, comment: str | None = None) -> bool:
    params = {"uuid": uuid, "reason": int(reason), "comment": comment or None}
    return _write("creativeModeration.decline", params, uuid)


def update(uuid: str, fields: dict) -> bool:
    return _write("creativeModeration.update", {"uuid": uuid, "fields": fields or {}}, uuid)


def fetch_markup(preview_url: str) -> str:
    """Разметка креатива по ссылке предпросмотра (без авторизации)."""
    try:
        with httpx.Client(timeout=TIMEOUT, follow_redirects=True) as c:
            r = c.get(preview_url)
            r.raise_for_status()
            return r.text
    except httpx.HTTPError as e:
        raise SspError(f"разметка не получена: {type(e).__name__}") from None
