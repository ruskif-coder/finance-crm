# -*- coding: utf-8 -*-
"""Разбор документов (PDF/XML) — общий модуль для всех мест.

Публичный вход:

* `parse_document(filename, data, metadata=None)` — чистый разбор байтов: номер, дата,
  стороны, суммы, НДС, позиции, месяц услуги, `parse_status`. Без БД, FastAPI и Диадока.
* `fetch_link(url)` — источник «ссылка Диадока»: отдаёт содержимое и метаданные документа.
* `build_preview(db, url)` / `build_preview_from_bytes(db, filename, data, ...)` —
  подсказки для формы операции по разобранному документу (контрагент, статья по умолчанию,
  НДС, период, описание). Ничего не записывает в БД.

Потребители: входящие ЭДО (`app.incoming.service.ingest_link` / `ingest_file`),
форма операции (`app.routers.operations`), приложенные файлы операции.
Старые пути `app.incoming.parser`, `app.incoming.link`, `app.edo.xml_invoice` оставлены
тонкими реэкспортами для совместимости; новый код импортирует `app.docparse`.

Тяжёлые части (`fetch_link` → клиент Диадока; `build_preview*` → модели) подгружаются
лениво, чтобы импорт `parse_document` оставался чистым и без БД.
"""
from __future__ import annotations

from app.docparse.parser import parse_document

__all__ = ["parse_document", "fetch_link", "build_preview", "build_preview_from_bytes"]


def __getattr__(name):
    if name == "fetch_link":
        from app.docparse.diadoc import fetch_link
        return fetch_link
    if name in ("build_preview", "build_preview_from_bytes"):
        from app.docparse import operation_preview
        return getattr(operation_preview, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
