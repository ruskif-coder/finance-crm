"""Новогодний снегопад: общий выключатель для всех сотрудников.

Флаг лежит в `company_settings` (ключ `snow_enabled`), как выключатели трафика и техобслуживания:
таблица ключ-значение уже есть, миграция не нужна. Меняет его администратор кнопкой «нг вкл» на
«Статусе системы»; читает любой экран, в том числе экран входа, чтобы включённый снег видели все,
кому он не скрыт лично.
"""
from sqlalchemy import text
from sqlalchemy.orm import Session

KEY = "snow_enabled"


def is_on(db: Session) -> bool:
    v = db.execute(text("SELECT value FROM company_settings WHERE key = :k"), {"k": KEY}).scalar()
    return (v or "").strip() == "1"


def set_on(db: Session, on: bool) -> bool:
    db.execute(text("INSERT INTO company_settings (key, value) VALUES (:k, :v) "
                    "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"),
               {"k": KEY, "v": "1" if on else "0"})
    db.commit()
    return on
