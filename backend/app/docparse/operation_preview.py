# -*- coding: utf-8 -*-
"""Предзаполнение операции по разобранному документу.

`build_preview` забирает документ по ссылке Диадока (`docparse.diadoc`), разбирает его
(`docparse.parser`) и отдаёт подсказки для формы операции; `build_preview_from_bytes`
делает то же для уже приложенного файла — без Диадока. Ничего не создаёт в базе:
ни операции, ни пакета, ни документа; форму заполняет человек после подтверждения.
"""
from __future__ import annotations

import re
from typing import Optional

from sqlalchemy import or_

from app import own_company
from app.docparse.diadoc import fetch_link
from app.docparse.parser import parse_document
from app.models import Article, Counterparty
from app.vat import FORM_PCTS

PLAN_STATUS = "ПЛАН ОПЛАТ"


def _rate_num(raw) -> Optional[float]:
    if raw is None:
        return None
    s = str(raw).strip().lower().replace("%", "").replace(",", ".")
    if not s:
        return None
    if "без" in s:
        return 0.0
    try:
        value = float(s)
    except ValueError:
        return None
    return value if 0 <= value <= 100 else None


def _vat_rate(parsed: dict) -> tuple[Optional[float], list]:
    """Ставка для поля операции: явная из позиций, иначе ближайшая допустимая из сумм."""
    rates = {r for r in (_rate_num(x.get("vat_rate")) for x in (parsed.get("items") or [])) if r is not None}
    if len(rates) > 1:
        return None, ["В счёте несколько ставок НДС — проверь ставку вручную"]
    if rates:
        rate = rates.pop()
        if rate in FORM_PCTS:
            return rate, []
        return None, [f"Ставка НДС {rate:g}% не входит в список формы — выбери вручную"]
    total, vat = parsed.get("total"), parsed.get("vat")
    if total is not None and vat is not None:
        if abs(float(vat)) < 0.005:
            return 0.0, []
        net = float(total) - float(vat)
        if net > 0:
            raw = float(vat) / net * 100
            nearest = min(FORM_PCTS, key=lambda r: abs(r - raw))
            if abs(nearest - raw) <= 0.5:
                return float(nearest), []
            return None, [f"Ставка НДС не распознана (по сумме выходит {raw:.2f}%) — выбери вручную"]
    if vat is not None and abs(float(vat)) < 0.005:
        return 0.0, []
    return None, ["Ставка НДС не распознана — выбери вручную"]


def _description(parsed: dict) -> Optional[str]:
    items = parsed.get("items") or []
    first = next((str(x.get("description") or "").strip() for x in items
                  if str(x.get("description") or "").strip()), "")
    text = first or str(parsed.get("basis") or "").strip()
    if not text:
        number = str(parsed.get("number") or "").strip()
        dt = parsed.get("date")
        if number and hasattr(dt, "strftime"):
            text = f"Оплата по счёту № {number} от {dt.strftime('%d.%m.%Y')}"
        elif number:
            text = f"Оплата по счёту № {number}"
    return text[:500] or None


def _period(parsed: dict) -> Optional[str]:
    value = str(parsed.get("service_month") or "").strip()
    return value if re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value) else None


def _items(parsed: dict) -> list:
    out = []
    for x in (parsed.get("items") or [])[:50]:
        out.append({"no": x.get("no"), "description": str(x.get("description") or "")[:500],
                    "qty": x.get("qty"), "unit": x.get("unit"), "price": x.get("price"),
                    "sum": x.get("sum"), "total": x.get("total"), "vat": x.get("vat")})
    return out


def _counterparty(db, inn: Optional[str]) -> Optional[Counterparty]:
    if not inn:
        return None
    return (db.query(Counterparty)
              .filter(Counterparty.inn == inn,
                      or_(Counterparty.is_own_company.is_(False), Counterparty.is_own_company.is_(None)))
              .order_by(Counterparty.id).first())


def _inn(raw) -> Optional[str]:
    """ИНН только цифрами и допустимой длины; «98030c28e6» — не ИНН, а мусор."""
    digits = re.sub(r"\D", "", str(raw or ""))
    return digits if len(digits) in (10, 12) else None


def _preview(db, doc: dict, parsed: dict) -> dict:
    warnings: list[str] = []
    parse_status = parsed.get("parse_status") or "manual"
    if parse_status == "manual":
        raise ValueError("Не удалось разобрать счёт: в PDF нет текстового слоя. Заполни поля вручную.")
    if parse_status == "partial":
        warnings.append("Счёт разобран частично — проверь реквизиты перед сохранением.")
    kind = parsed.get("kind") or "прочее"
    number = str(parsed.get("number") or "").strip() or None
    dt = parsed.get("date")
    date_iso = dt.isoformat() if hasattr(dt, "isoformat") else None
    total, vat = parsed.get("total"), parsed.get("vat")
    if not number and not date_iso and total is None:
        raise ValueError("Счёт не разобран: не найдены номер, дата и сумма. Заполни поля вручную или проверь документ.")
    if kind not in ("счёт", "счет"):
        warnings.append(f"Документ определён как «{kind}», а не «счёт» — проверь, тот ли это документ.")
    if not number:
        warnings.append("Номер счёта не распознан — заполни вручную.")
    if not date_iso:
        warnings.append("Дата счёта не распознана — заполни вручную.")
    if total is None:
        warnings.append("Сумма счёта не распознана — заполни вручную.")
    if str(doc.get("direction") or "").lower() == "outbound":
        warnings.append("Документ исходящий (наш счёт), а не входящий от поставщика — проверь документ.")

    seller_name = str(parsed.get("seller") or "").strip() or None
    seller_inn = _inn(parsed.get("seller_inn"))
    buyer_name = str(parsed.get("buyer") or "").strip() or None
    buyer_inn = _inn(parsed.get("buyer_inn"))
    own = own_company.sole(db)
    if own is not None and seller_inn and _inn(own.inn) == seller_inn:
        warnings.append("Поставщик в счёте — наше юрлицо: похоже, это исходящий счёт, а не обязательство.")

    cp = _counterparty(db, seller_inn)
    if cp is None:
        if seller_inn:
            warnings.append(f"Контрагент с ИНН {seller_inn} не найден в справочнике — выбери его вручную.")
        elif seller_name:
            warnings.append("ИНН поставщика не распознан — контрагента выбери вручную.")
        else:
            warnings.append("Поставщик не распознан — контрагента выбери вручную.")
    article = (db.get(Article, cp.default_article_expense_id)
               if cp is not None and cp.default_article_expense_id else None)
    if cp is not None and article is None:
        warnings.append("У контрагента не задана статья расхода по умолчанию — выбери статью вручную.")
    period = _period(parsed)
    if period is None:
        warnings.append("В счёте не указан месяц услуги — период выбери вручную.")
    vat_rate, vat_warnings = _vat_rate(parsed)
    warnings.extend(vat_warnings)

    items = parsed.get("items") or []
    return {
        "url": doc.get("url") or None,
        "document": {
            "kind": kind, "number": number, "date": date_iso,
            "total": total, "vat": vat, "net": parsed.get("net"),
            "parse_status": parse_status, "confidence": parsed.get("confidence"),
            "method": parsed.get("method"), "direction": doc.get("direction"),
            "file_name": doc.get("filename"), "items_count": len(items), "items": _items(parsed),
        },
        "supplier": {"name": seller_name, "inn": seller_inn, "kpp": parsed.get("seller_kpp")},
        "buyer": {"name": buyer_name, "inn": buyer_inn, "kpp": parsed.get("buyer_kpp")},
        "counterparty": {"id": cp.id, "name": cp.name} if cp is not None else None,
        "article": {"id": article.id, "name": article.name} if article is not None else None,
        "suggest": {
            "status": PLAN_STATUS,
            "income": 0,
            "expense": total,
            "vat_rate": vat_rate,
            "invoice": number,
            "invoice_date": date_iso,
            "counterparty_id": cp.id if cp is not None else None,
            "article_id": article.id if article is not None else None,
            "period": period,
            "description": _description(parsed),
            "document_link": doc.get("url") or None,
        },
        "warnings": warnings,
    }


def build_preview(db, url: str) -> dict:
    """Забрать документ по ссылке и вернуть поля для подтверждения в форме операции."""
    doc = fetch_link(url)
    parsed = parse_document(doc["filename"], doc["data"], doc["metadata"])
    return _preview(db, doc, parsed)


def build_preview_from_bytes(db, filename: str, data: bytes, *,
                             metadata: Optional[dict] = None,
                             url: str = "", direction: Optional[str] = None) -> dict:
    """То же для приложенного файла: разбираем байты, не ходя в Диадок и не записывая в БД."""
    doc = {"url": url or None, "filename": filename, "data": data,
           "metadata": metadata or {}, "direction": direction}
    parsed = parse_document(filename, data, metadata)
    return _preview(db, doc, parsed)
