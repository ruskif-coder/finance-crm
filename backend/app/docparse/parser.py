# -*- coding: utf-8 -*-
"""Детерминированный разбор входящего счёта/УПД: PDF-текст и XML.

Никакой модели: только правила и явные «не разобрано». Если текста нет — `manual`.
"""
from __future__ import annotations

import io
import re
from datetime import date
from typing import Optional

from app.docparse.xml_invoice import parse_invoice_xml
from app.final_recon.money import r2

MONEY_RE = re.compile(r"(?<![\d.,])(?:\d{1,3}(?:[ \u00a0]\d{3})+|\d+)[.,]\d{2}(?![\d.])")
DATE_RE = re.compile(r"\b(\d{2})[.](\d{2})[.](\d{4})\b")
INN_RE = re.compile(r"\bИНН\s*[:№]?\s*(\d{10,12})\b", re.I)
KPP_RE = re.compile(r"\bКПП\s*[:№]?\s*(\d{9})\b", re.I)
BIK_RE = re.compile(r"\bБИК\s*[:№]?\s*(\d{9})\b", re.I)
RS_RE = re.compile(r"\b(?:р/с|расч[её]тный сч[её]т|сч[её]т)\s*[:№]?\s*(\d{20})\b", re.I)
KS_RE = re.compile(r"\b(?:к/с|корр[.]?\s*сч[её]т)\s*[:№]?\s*(\d{20})\b", re.I)
# Название стороны в счетах 1С/Диадока: «ООО "Ромашка"», «ИП Иванов», «Акционерное общество …».
ORG_RE = re.compile(
    r"""\b(?:ПАО|НАО|ООО|ЗАО|ОАО|АО|Акционерное общество|Общество с ограниченной ответственностью|Индивидуальный предприниматель|ИП)\s+[^,\n]{2,120}""",
    re.I,
)
RU_DATE_RE = re.compile(r"(\d{1,2})\s+([а-яё]+)\s+(\d{4})", re.I)

MONTHS = {
    # «ма» было слишком широким: «материалов 2026» давало май. У мая только свои формы.
    "январ": 1, "феврал": 2, "март": 3, "апрел": 4, "май": 5, "мая": 5, "маю": 5, "мае": 5, "июн": 6,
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
    c = clean(s)
    m = DATE_RE.search(c)
    if m:
        try:
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
    m = RU_DATE_RE.search(c)
    if m:
        month = _month_num(m.group(2))
        if month:
            try:
                return date(int(m.group(3)), month, int(m.group(1)))
            except ValueError:
                return None
    return None


def _month_num(word: str) -> Optional[int]:
    w = clean(word).lower().replace("ё", "е")
    for stem, num in MONTHS.items():
        if w.startswith(stem):
            return num
    return None


def _month_from_text(text: str) -> tuple[Optional[str], Optional[str]]:
    """Месяц услуги — только по явному периоду, не по дате счёта."""
    t = clean(text).lower()
    m = re.search(r"(?:за|период)\s+([а-яё]+)\s+(\d{4})", t)
    if m:
        num = _month_num(m.group(1))
        if num:
            return f"{m.group(2)}-{num:02d}", "счёт"
    m = re.search(r"(\d{2})[.](\d{2})[.](\d{4})\s*(?:[-–—]|по)\s*(\d{2})[.](\d{2})[.](\d{4})", t)
    if m and m.group(2) == m.group(5):
        return f"{m.group(3)}-{int(m.group(2)):02d}", "счёт"
    return None, None


def _party_block(text: str, labels: tuple) -> str:
    """Кусок текста после метки стороны. Метка — целым словом; роль в скобках пропускаем."""
    compact = clean(text)
    for label in labels:
        m = re.search(r"\b" + label + r"\b\s*:?\s*(?:\([^)]{0,60}\)\s*:?\s*)?(.{0,700})", compact, re.I)
        if m:
            return m.group(1)
    return ""


def _party_details(block: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Имя, ИНН, КПП из блока стороны. Название ищем по организационной форме, а не по всей строке."""
    if not block:
        return None, None, None
    inn_m = INN_RE.search(block)
    # В сплошном PDF-тексте после реквизитов поставщика сразу идут реквизиты покупателя:
    # КПП и название берём только до следующего ИНН, иначе ИП получит КПП покупателя.
    second_inn = INN_RE.search(block, inn_m.end()) if inn_m else None
    own = block[:second_inn.start()] if second_inn else block
    kpp_m = KPP_RE.search(own)
    org_m = ORG_RE.search(own) or ORG_RE.search(block)
    name = clean(org_m.group(0)) if org_m else None
    if name is None and inn_m:
        head = clean(block[:inn_m.start()]).strip(" ,;:")
        head = re.sub(r"^\([^)]*\)\s*:?\s*", "", head)
        if head and len(head) <= 300 and not re.match(r"^(?:ИНН|КПП|Сч\.|БИК|р/с|Банк)\b", head, re.I):
            name = head
    return (name[:300] if name else None), (inn_m.group(1) if inn_m else None), (kpp_m.group(1) if kpp_m else None)


def _org_near(text: str, start: int, end: int) -> Optional[str]:
    """Название рядом с ИНН: сначала перед ним (в той же фразе), иначе после."""
    left = text[max(0, start - 240):start]
    last = None
    for om in ORG_RE.finditer(left):
        last = om
    if last is not None:
        return clean(last.group(0))[:300]
    om = ORG_RE.search(text[end:end + 240])
    return clean(om.group(0))[:300] if om else None


def _vat_from_text(text: str) -> Optional[float]:
    """Сумма НДС из строки «В том числе НДС [ставка]: сумма», а не ставка «22»."""
    zero = False
    for line in text.splitlines():
        c = clean(line)
        low = c.lower()
        if "ндс" not in low:
            continue
        if re.search(r"без\s+(?:налога|ндс)|не\s+облагается", low):
            zero = True
            continue
        if "к оплате" in low or "наименований" in low:
            continue
        if re.search(r"\bс\s+ндс\b", low) and not re.search(r"в\s+том\s+числе\s+ндс", low):
            continue
        vals = [money(x) for x in MONEY_RE.findall(c)]
        vals = [v for v in vals if v is not None]
        if vals:
            return vals[-1]
    return 0.0 if zero else None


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
    # Стороны: в счетах 1С/Диадока подпись бывает «Поставщик (Исполнитель):» или
    # «Получатель платежа:» / «Плательщик:». ИНН и название — из блока своей стороны.
    sb = _party_block(text, ("Поставщик", "Продавец", "Исполнитель", "Получатель платежа"))
    bb = _party_block(text, ("Покупатель", "Плательщик", "Заказчик"))
    out["seller"], out["seller_inn"], out["seller_kpp"] = _party_details(sb)
    out["buyer"], out["buyer_inn"], out["buyer_kpp"] = _party_details(bb)
    # Если подпись не нашлась — первый ИНН в счёте (обычно банковский блок поставщика).
    if out["seller_inn"] is None:
        mi = INN_RE.search(t)
        if mi:
            out["seller_inn"] = mi.group(1)
            if out["seller"] is None:
                out["seller"] = _org_near(t, mi.start(), mi.end())
    # Второй ИНН — покупатель (если его блок не дал реквизитов, как в «Покупатель:» без строки).
    if out["buyer_inn"] is None and out["seller_inn"]:
        for mi in INN_RE.finditer(t):
            if mi.group(1) == out["seller_inn"]:
                continue
            out["buyer_inn"] = mi.group(1)
            if out["buyer"] is None:
                out["buyer"] = _org_near(t, mi.start(), mi.end())
            break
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
    hi = next((i for i, x in enumerate(lines)
               if ("Товары (работы, услуги)" in x or "Предмет счета" in x or "Наименование товара" in x)
               and any(("Цена" in y or "Сумма" in y) for y in lines[i:i + 5])), None)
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
        vat = _vat_from_text(text)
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
    # В позиции счёта месяц услуги часто без «за»: «Июль 2026 г.». По дате счёта не угадываем.
    if month is None and res.get("items"):
        item_text = clean(" ".join(str(x.get("description") or "") for x in res["items"]))
        m = re.search(r"([а-яё]+)\s+(\d{4})", item_text, re.I)
        if m:
            num = _month_num(m.group(1))
            if num:
                month, month_src = f"{m.group(2)}-{num:02d}", "счёт"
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
