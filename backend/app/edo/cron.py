# -*- coding: utf-8 -*-
"""Крон ЭДО (09.12.2026): ежечасный инкрементальный обход ящика и недельная перепроверка
подписанных документов за последние 3 месяца.

Ежечасный проход — `sync_box`: Диадок отдаёт новые события после курсора, поэтому это не
«весь объём», а только дельта. Отзыв подписи старого документа тоже приходит событием и
попадает сюда. Недельный `--recheck-signed 90` — страховка от пропущенных событий: точечно
перечитывает отправленные сообщения за последние 90 дней, не весь архив.

Запуск на сервере:
  docker exec finance_backend python -m app.edo.cron
  docker exec finance_backend python -m app.edo.cron --recheck-signed 90
"""
import sys
from datetime import datetime, timedelta

import app.model_registry  # noqa: F401 — собрать все таблицы метаданных для ORM
from sqlalchemy import func

from app.database import SessionLocal
from app.edo import state as S
from app.edo.models import EdoMessage
from app.edo.sync import sync_box, sync_message


def recheck_signed(db, days: int = 90, limit: int = 200) -> dict:
    """Точечно перечитать отправленные сообщения не старше `days` дней (страховка от
    потерянных событий). Старые подписи глубже горизонта не трогаем: отзыв — редкость,
    а полный обход истории дорог и не нужен."""
    since = datetime.utcnow() - timedelta(days=days)
    rows = (db.query(EdoMessage)
            .filter(EdoMessage.state == S.MESSAGE_SENT,
                    func.coalesce(EdoMessage.sent_at, EdoMessage.created_at) >= since)
            .order_by(EdoMessage.id.desc()).limit(limit).all())
    checked = failed = 0
    for msg in rows:
        try:
            sync_message(db, msg, None)
            db.commit()
            checked += 1
        except Exception as e:  # noqa: BLE001 — один сбой не должен ронять весь проход
            db.rollback()
            failed += 1
            print(f"EDO recheck {msg.message_id}: {e.__class__.__name__}: {e}", file=sys.stderr)
    return {"checked": checked, "failed": failed, "horizon_days": days, "limit": limit}


def main() -> int:
    recheck = None
    for arg in sys.argv[1:]:
        if arg.startswith("--recheck-signed="):
            recheck = int(arg.split("=", 1)[1])
    db = SessionLocal()
    try:
        if recheck is not None:
            out = recheck_signed(db, recheck)
            print("EDO recheck:", out)
        else:
            out = sync_box(db, None)
            db.commit()
            print("EDO sync:", out)
        return 0
    except Exception as e:  # noqa: BLE001 — итог виден в логе крона
        db.rollback()
        print(f"EDO cron failed: {e.__class__.__name__}: {e}", file=sys.stderr)
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
