# -*- coding: utf-8 -*-
"""Детерминированный разбор входящего счёта/УПД: PDF-текст и XML.

Никакой модели: только правила и явные «не разобрано». Если текста нет — `manual`.
"""
from __future__ import annotations

import io
import re
from datetime import date
from typing import Optional

from app.edo.xml_invoice import parse_invoice_xml
from app.final_recon.money import r2

MONEY_RE = re.compile(r"(?<![\d.,])(?:\d{1,3}(?:[ \u00a0]\d{3})+|\d+)[.,]\d{2}(?![\d.])")
DATE_RE = re.compile(r"\b(\d{2})[.](\d{2})[.](\d{4})\b")
INN_RE = re.compile(r"\bИНН\s*[:№]?\s*(\d{10,12})\b", re.I)
KPP_RE = re.compile(r"\bКПП\s*[:№]?\s*(\d{9})\b", re.I)
BIK_RE = re.compile(r"\bБИК\s*[:№]?\s*(\d{9})\b", re.I)
RS_RE = re.compile(r"\b(?:р/с|расч[её]тный сч[её]т|сч[её]т)\s*[:№]?\s*(\d{20})\b", re.I)
KS_RE = re.compile(r"\b(?:к/с|корр[.]?\s*сч[её]т)\s*[:№]?\s*(\d{20})\b", re.I)

MONTHS = {
    "январ": 1, "феврал": 2, "март": 3, "апрел": 4, "ма": 5, "июн": 6,
    "июл": 7, "август": 8, "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12,
}


def clean(s) -> str:
    return " ".join(str(s or "").replace("\u00a0", " ").replace("₽", "руб.").split())


def money(s) -> Optional[float]:
    if s is None:
        return None
    v = str(s).replace(" ", "").replace("\u00a0", "").replace(",", ".")
    try:
        return r2(float(v))
    except ValueError:
        return None


def parse_date(s) -> Optional[date]:
    m = DATE_RE.search(clean(s))
    if not m:
        return None
    try:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


def _month_from_text(text: str) -> tuple[Optional[str], Optional[str]]:
    """Месяц услуги — только по явному периоду, не по дате счёта."""
    t = clean(text).lower()
    m = re.search(r"(?:за|период)\s+([а-яё]+)\s+(\d{4})", t)
    if m:
        for stem, num in MONTHS.items():
            if m.group(1).startswith(stem):
                return f"{m.group(2)}-{num:02d}", "счёт"
    m = re.search(r"(\d{2})[.](\d{2})[.](\d{4})\s*[-–—]\s*(\d{2})[.](\d{2})[.](\d{4})", t)
    if m and m.group(2) == m.group(5):
        return f"{m.group(3)}-{int(m.group(2)):02d}", "счёт"
    return None, None


def classify(filename: str, metadata: Optional[dict] = None, text: str = "") -> str:
    name = (filename or "").lower()
    meta = metadata or {}
    blob = f"{name} {meta.get('DocumentType', '')} {meta.get('TypeNamedId', '')} {clean(text)[:500]}".lower()
    if "упд" in blob or "universaltransfer" in blob or "счфдоп" in blob or "utd" in blob:
        return "УПД"
    if "счёт" in blob or "счет" in blob or "invoice" in blob or "on_chetop" in blob:
        return "счёт"
    if "акт" in blob or "act" in blob:
        return "акт"
    if "договор" in blob or "contract" in blob or "соглашени" in blob:
        return "договор"
    return "прочее"


def _pdf_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader
        return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)
    except Exception:
        return ""


def _text_fields(text: str) -> dict:
    t = clean(text)
    out = {"number": None, "date": None, "seller": None, "buyer": None,
           "seller_inn": None, "seller_kpp": None, "buyer_inn": None, "buyer_kpp": None,
           "bank": None, "bik": None, "rs": None, "ks": None, "basis": None}
    m = re.search(r"(?:сч[её]т|упд)\s*(?:на оплату)?\s*№\s*([^\s,;]+)\s+от\s+([^\n,;]+)", t, re.I)
    if not m:
        m = re.search(r"№\s*([^\s,;]+)\s+от\s+(\d{2}[.]\d{2}[.]\d{4})", t)
    if m:
        out["number"], out["date"] = m.group(1).strip('"'), parse_date(m.group(2))
    seller = re.search(r"Поставщик\s*:?\s*(.+?)(?:\n|ИНН|$)", text, re.I)
    buyer = re.search(r"Покупатель\s*:?\s*(.+?)(?:\n|ИНН|$)", text, re.I)
    if seller:
        out["seller"] = clean(seller.group(1))[:300]
    if buyer:
        out["buyer"] = clean(buyer.group(1))[:300]
    # ИНН/КПП берём из блоков поставщика/покупателя, а не первый попавшийся.
    def party_block(label):
        m = re.search(label + r".{0,400}", text, re.I | re.S)
        return m.group(0) if m else ""
    sb, bb = party_block("Поставщик"), party_block("Покупатель")
    for block, prefix in ((sb, "seller"), (bb, "buyer")):
        mi = INN_RE.search(block); mk = KPP_RE.search(block)
        out[prefix + "_inn"] = mi.group(1) if mi else None
        out[prefix + "_kpp"] = mk.group(1) if mk else None
    # Банк/БИК/р/с — по блоку реквизитов; К/С может быть пустым.
    mb = BIK_RE.search(t); mr = RS_RE.search(t); mk = KS_RE.search(t)
    out.update({"bik": mb.group(1) if mb else None, "rs": mr.group(1) if mr else None,
                "ks": mk.group(1) if mk else None})
    bank = re.search(r"Банк получателя\s*:?\s*(.+?)(?:\n|БИК|$)", t, re.I)
    out["bank"] = clean(bank.group(1))[:200] if bank else None
    basis = re.search(r"Основание\s*:?\s*(.+?)(?:\n|$)", text, re.I)
    out["basis"] = clean(basis.group(1))[:500] if basis else None
    return out


def _items_from_text(text: str) -> list:
    """Простые строки таблицы: № + описание + суммы. Не выдаёт догадку за факт."""
    lines = [clean(x) for x in text.splitlines() if clean(x)]
    hi = next((i for i, x in enumerate(lines) if ("Товары (работы, услуги)" in x or "Предмет счета" in x) and ("Цена" in x or "Сумма" in x)), None)
    if hi is None:
        return []
    items, cur = [], None
    for line in lines[hi + 1:]:
        if re.match(r"^(Итого|Всего)\b", line, re.I):
            break
        m = re.match(r"^(\d{1,2})\s+(?!(?:\d[\d\s]*[.,]\d{2}))(.*)$", line)
        if m:
            if cur:
                items.append(cur)
            cur = {"no": int(m.group(1)), "description": clean(m.group(2)), "qty": None,
                   "unit": None, "price": None, "sum": None, "vat": None, "total": None, "vat_rate": ""}
            continue
        if cur is None:
            continue
        vals = [money(x) for x in MONEY_RE.findall(line)]
        if len(vals) >= 2:
            cur["price"], cur["total"] = vals[0], vals[-1]
            cur["sum"] = vals[-1]
            q = re.search(r"(\d+(?:[.,]\d+)?)\s*(шт|мес|усл|ед|кВт|м3|м³)?", line)
            if q:
                cur["qty"], cur["unit"] = money(q.group(1)), q.group(2)
            items.append(cur); cur = None
        else:
            cur["description"] = clean(cur["description"] + " " + line)
    if cur:
        items.append(cur)
    return [x for x in items if x["description"]]


def parse_document(filename: str, data: bytes, metadata: Optional[dict] = None) -> dict:
    """Единый результат для PDF и XML. `parse_status` = ok / partial / manual."""
    name = (filename or "").lower()
    text = ""
    res = None
    if name.endswith(".xml") or data.lstrip().startswith(b"<?xml"):
        try:
            xml = parse_invoice_xml(data)
            seller, buyer = xml.get("seller") or {}, xml.get("buyer") or {}
            res = {
                "number": xml.get("number"), "date": parse_date(xml.get("date")),
                "seller": seller.get("name"), "buyer": buyer.get("name"),
                "seller_inn": seller.get("inn"), "seller_kpp": seller.get("kpp"),
                "buyer_inn": buyer.get("inn"), "buyer_kpp": buyer.get("kpp"),
                "bank": seller.get("bank"), "bik": seller.get("bik"),
                "rs": seller.get("rs"), "ks": seller.get("ks"), "basis": None,
                "items": xml.get("items") or [], "total": xml.get("total"),
                "vat": xml.get("vat"), "net": xml.get("net"), "text": "", "method": "xml",
            }
        except Exception:
            res = None
    if res is None:
        text = _pdf_text(data)
        f = _text_fields(text)
        items = _items_from_text(text)
        total = None
        for label in ("Всего к оплате", "Итого"):
            m = re.search(label + r"\s*:?\s*([\d\s.,]+)", text, re.I)
            if m:
                total = money(m.group(1)); break
        vat = None
        m = re.search(r"(?:в том числе\s*)?НДС[^\n]*?([\d\s.,]+)", text, re.I)
        if m:
            vat = money(m.group(1))
        total = total or (sum(float(x.get("total") or x.get("sum") or 0) for x in items) or None)
        res = {**f, "items": items, "total": total, "vat": vat,
               "net": round(total - vat, 2) if total is not None and vat is not None else None,
               "text": text, "method": "pdf"}
    kind = classify(filename, metadata, res.get("text") or "")
    if kind == "прочее" and res.get("method") == "xml":
        blob = data.decode("cp1251", errors="ignore")
        if "СвСчФакт" in blob or "НаимДокОпр" in blob or "СЧФДОП" in blob:
            kind = "УПД"
        elif "СодСч" in blob or "СведТовЦенПок" in blob:
            kind = "счёт"
    month_text = res.get("text") or " ".join(str(x.get("description") or "") for x in (res.get("items") or []))
    month, month_src = _month_from_text(month_text)
    if kind == "УПД" and month is None:
        # В XML УПД период может быть в атрибутах; это делает xml_invoice, здесь не угадываем.
        month_src = None
    confidence = 0.9 if res.get("number") and res.get("seller_inn") and res.get("total") is not None else 0.5
    if not res.get("items"):
        confidence = min(confidence, 0.4)
    status = "manual" if (res.get("method") == "pdf" and not (res.get("text") or "").strip()) else (
        "ok" if confidence >= 0.8 else "partial")
    return {**res, "kind": kind, "service_month": month, "service_month_source": month_src,
            "parse_status": status, "confidence": confidence}
