# -*- coding: utf-8 -*-
"""Памятка чтения на время одного запроса (`db.info`).

Тяжёлые экраны — «Закрывающие документы» (`/onec-desk/board`) и «Мастер-сделки»
(`/master-deals/registry/list`) — зовут один и тот же расчёт для одной строки по нескольку
раз: канал/ЭДО/документы пакета, сверка сделки, ДС договора. Без памятки это давало тысячи
повторных запросов (замер 15.12.2026: 3 876 и 3 152 запроса на один экран).

Памятка включается ТОЛЬКО в читающих путях: `with read_memo.memo(db): ...`. Вне контекста
`once` просто вызывает функцию — пишущие пути не получают устаревших данных.

    with read_memo.memo(db):
        ...
    value = read_memo.once(db, "ключ", lambda: ...)
"""
from contextlib import contextmanager


@contextmanager
def memo(db, name: str = "read_memo"):
    """Включить памятку на время блока; вложенный вызов восстанавливает прежнюю."""
    info = getattr(db, "info", None)
    if info is None:       # поддельные базы в тестах — без памятки
        yield {}
        return
    had = name in info
    prev = info.get(name)
    info[name] = {}
    try:
        yield info[name]
    finally:
        if had:
            info[name] = prev
        else:
            info.pop(name, None)


def once(db, key, fn):
    """Один результат на ключ в пределах блока `memo`; вне блока — всегда свежий вызов."""
    info = getattr(db, "info", None)
    cache = info.get("read_memo") if info is not None else None
    if cache is None:
        return fn()
    if key not in cache:
        cache[key] = fn()
    return cache[key]
