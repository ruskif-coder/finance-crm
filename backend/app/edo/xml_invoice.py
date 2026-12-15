# -*- coding: utf-8 -*-
"""Совместимость: XML-разбор счетов переехал в `app.docparse.xml_invoice`.

Оставлено для старых импортов (`app.edo.xml_invoice`). Новый код:
`from app.docparse.xml_invoice import parse_invoice_xml`.
"""
from app.docparse.xml_invoice import *  # noqa: F401,F403
