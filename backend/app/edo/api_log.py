# -*- coding: utf-8 -*-
"""Запись сырого HTTP-обмена с Диадоком в `edo_api_log` (09.12.2026).

Пишем каждый вызов — и успешный, и 4xx/5xx, и сетевой сбой: вкладка «Лог Диадока» должна
показывать запрос/ответ, а не только бизнес-события. Содержимое подписи и токены вырезаем.
"""
import json
import time

MASK = "…"
SKIP = {"content", "signedcontent", "authorization", "token", "access_token", "refresh_token",
        "client_secret", "password"}
MAX = 4000


def _clean(v, depth=0):
    if depth > 6:
        return "…"
    if isinstance(v, dict):
        return {k: (MASK if k.lower() in SKIP else _clean(x, depth + 1)) for k, x in v.items()}
    if isinstance(v, list):
        return [_clean(x, depth + 1) for x in v[:50]]
    if isinstance(v, str):
        return v if len(v) <= MAX else v[:MAX] + " …"
    return v


def _text(v):
    try:
        s = json.dumps(v, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        s = str(v)
    return s[:MAX] if len(s) > MAX else s


def write(method: str, path: str, *, status=None, duration_ms=None, request=None,
          response=None, error=None, message_id=None, deal_code=None) -> None:
    """Запись не должна ломать основной вызов: любые сбои БД/сериализации глотаем."""
    from app.database import SessionLocal
    from app.edo.models import EdoApiLog
    db = SessionLocal()
    try:
        db.add(EdoApiLog(method=method[:8], path=path[:200], status=status, ok=status is not None and status < 400,
                         duration_ms=int(duration_ms) if duration_ms is not None else None,
                         message_id=(str(message_id)[:80] if message_id else None),
                         deal_code=(str(deal_code)[:40] if deal_code else None),
                         request=_text(_clean(request)) if request is not None else None,
                         response=_text(_clean(response)) if response is not None else None,
                         error=(str(error)[:MAX] if error else None)))
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
    finally:
        db.close()


class Timer:
    def __init__(self):
        self.t0 = time.monotonic()

    def ms(self) -> int:
        return int((time.monotonic() - self.t0) * 1000)
