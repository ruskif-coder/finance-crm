# -*- coding: utf-8 -*-
"""Разбор XML счетов/УПД из ЭДО.

Поддерживаются два семейства:
  · ON_CHETOP / ON_NSCHFDOPPR — товары в атрибутах `НаимТов`, `КолТов`, `ЦенаТов`;
  · CommerceML 2.x (1С) — товары в элементах `Товар/Наименование`, `Количество`, `Сумма`.

Модуль не зависит от БД и от конкретного поставщика.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any, Optional

from app.final_recon.money import r2


def _tag(el) -> str:
    return el.tag.split("}")[-1] if isinstance(el.tag, str) else ""


def _first(root, name: str):
    for el in root.iter():
        if _tag(el) == name:
            return el
    return None


def _children(el, name: str):
    return [x for x in list(el) if _tag(x) == name]


def _text(el) -> str:
    return " ".join((el.text or "").split()) if el is not None else ""


def _num(v) -> Optional[float]:
    if v is None:
        return None
    s = str(v).replace(" ", "").replace("\u00a0", "").replace(",", ".")
    try:
        return r2(float(s))
    except ValueError:
        return None


def _party(root, role: str) -> dict:
    """Сторона сделки: сначала СвПрод/СвПокуп, затем CommerceML Контрагент по роли."""
    legacy = _first(root, "СвПрод" if role == "seller" else "СвПокуп")
    if legacy is not None:
        out = {}
        ul = _first(legacy, "СвЮЛУч")
        if ul is None:
            ul = _first(legacy, "СвИП")
        if ul is None:
            ul = _first(legacy, "СвФЛ")
        if ul is not None:
            a = ul.attrib
            out["name"] = a.get("НаимОрг") or " ".join(x for x in (a.get("Фамилия"), a.get("Имя"), a.get("Отчество")) if x)
            out["inn"] = a.get("ИННЮЛ") or a.get("ИННФЛ") or a.get("ИНН")
            out["kpp"] = a.get("КПП")
        bank = _first(legacy, "БанкРекв")
        if bank is not None:
            a = bank.attrib
            out.update({"bank": a.get("НаимБанк") or "", "bik": a.get("БИК") or "",
                        "rs": a.get("НомерСчета") or "", "ks": a.get("КорСчет") or ""})
        return out

    for el in root.iter():
        if _tag(el) != "Контрагент":
            continue
        r = _text(_first(el, "Роль")).lower()
        if (role == "seller" and "продав" not in r) or (role == "buyer" and "покупа" not in r):
            continue
        out = {
            "name": _text(_first(el, "ОфициальноеНаименование")),
            "inn": _text(_first(el, "ИНН")),
            "kpp": _text(_first(el, "КПП")),
        }
        rs = _first(el, "РасчетныйСчет")
        if rs is not None:
            bank = _first(rs, "Банк")
            out.update({"rs": _text(_first(rs, "НомерСчета")), "bank": _text(_first(bank, "Наименование")),
                        "bik": _text(_first(bank, "БИК")), "ks": _text(_first(bank, "СчетКорреспондентский"))})
        return out
    return {}


def _vat_of(el) -> tuple[Optional[float], str]:
    """НДС и ставка; пропускаем нулевые СумНалБезСки."""
    vat, rate = None, ""
    for child in el.iter():
        t = _tag(child)
        if t == "НалСт" and _text(child):
            rate = _text(child)
        elif t == "Ставка" and _text(child):
            rate = _text(child) + "%" if not _text(child).endswith("%") else _text(child)
        elif t == "СумНал" and _text(child):
            v = _num(_text(child))
            if v and v > 0:
                vat = v
    return vat, rate


def _attr_item(el) -> Optional[dict]:
    a = el.attrib
    name = (a.get("НаимТов") or "").strip()
    if not name:
        return None
    gross, net = _num(a.get("СтТовУчНал")), _num(a.get("СтТовБезНДС"))
    vat, rate = _vat_of(el)
    return {
        "no": a.get("НомСтр"), "description": name, "qty": _num(a.get("КолТов")),
        "unit": a.get("НаимЕдИзм"), "price": _num(a.get("ЦенаТов")),
        "sum": net if net is not None else gross, "vat": vat,
        "total": gross if gross is not None else net, "vat_rate": rate,
    }


def _commerce_item(el) -> Optional[dict]:
    name = _text(_first(el, "Наименование")) or _text(_first(el, "Описание"))
    if not name:
        return None
    vat, rate = None, ""
    for tax in el.iter():
        if _tag(tax) == "Налог":
            v = _num(_text(_first(tax, "Сумма")))
            if v and v > 0:
                vat = v
            r = _text(_first(tax, "Ставка"))
            if r:
                rate = r + "%" if not r.endswith("%") else r
    total = _num(_text(_first(el, "Сумма")))
    qty = _num(_text(_first(el, "Количество")))
    price = _num(_text(_first(el, "ЦенаЗаЕдиницу")))
    return {"no": None, "description": name, "qty": qty,
            "unit": _text(_first(el, "БазоваяЕдиница")) or None, "price": price,
            "sum": total, "vat": vat, "total": total, "vat_rate": rate}


def parse_invoice_xml(data: bytes) -> dict:
    """Вернуть номер, дату, стороны, позиции и итоги из XML счёта/УПД."""
    root = ET.fromstring(data)
    out: dict[str, Any] = {"number": None, "date": None, "seller": {}, "buyer": {},
                           "items": [], "total": None, "vat": None, "net": None, "basis": None}

    doc = _first(root, "Документ")
    if doc is not None:
        out["number"] = _text(_first(doc, "Номер")) or out["number"]
        out["date"] = _text(_first(doc, "Дата")) or out["date"]
    for el in root.iter():
        a = el.attrib
        for nk, dk in (("НомерДок", "ДатаДок"), ("НомерСчФ", "ДатаСчФ"), ("Номер", "Дата")):
            if a.get(nk):
                out["number"] = out["number"] or a[nk]
                out["date"] = out["date"] or a.get(dk)
    out["seller"] = _party(root, "seller")
    out["buyer"] = _party(root, "buyer")

    seen = set()
    for el in root.iter():
        it = _attr_item(el) if any(k in el.attrib for k in ("НаимТов", "КолТов", "ЦенаТов")) else None
        if it is None and _tag(el) == "Товар":
            it = _commerce_item(el)
        if it and (it["description"], it.get("no")) not in seen:
            seen.add((it["description"], it.get("no")))
            out["items"].append(it)

    total = _first(root, "ВсегоОпл")
    if total is not None:
        out["total"] = _num(total.attrib.get("СтТовУчНалВсего"))
        out["net"] = _num(total.attrib.get("СтТовБезНДСВсего"))
        vat_el = _first(total, "СумНалВсего")
        if vat_el is not None:
            out["vat"] = _num(_text(_first(vat_el, "СумНал")))
    if out["total"] is None and doc is not None:
        out["total"] = _num(_text(_first(doc, "Сумма")))
        vat_el = _first(doc, "Налоги")
        if vat_el is not None:
            out["vat"] = _num(_text(_first(vat_el, "Сумма")))
    if out["total"] is None and out["items"]:
        out["total"] = round(sum(x.get("total") or 0 for x in out["items"]), 2)
    if out["net"] is None and out["total"] is not None and out["vat"] is not None:
        out["net"] = round(out["total"] - out["vat"], 2)
    return out
