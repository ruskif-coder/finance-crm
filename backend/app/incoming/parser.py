# -*- coding: utf-8 -*-
"""Совместимость: разбор документов переехал в `app.docparse`.

Оставлено для старых импортов (`app.incoming.parser`). Новый код:
`from app.docparse import parse_document` или `from app.docparse.parser import parse_document`.
"""
from app.docparse.parser import *  # noqa: F401,F403
