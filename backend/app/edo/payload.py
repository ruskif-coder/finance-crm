# -*- coding: utf-8 -*-
"""Сборка MessageToPost для Диадока: конверт пакета → DocumentAttachments.

Черновик (`IsDraft=true`): содержимое без подписи, `SignedContent.Content` в base64. Подписывает человек в Диадоке.
Тип `Nonformalized` для ДС/отчёта, `UniversalTransferDocument` для УПД, `XmlProformaInvoice` для счёта.
Точные `TypeNamedId`/метаданные проверены по `GetDocumentTypes` рабочего ящика (08.12.2026).
"""
import base64
from typing import Optional

from sqlalchemy.orm import Session

from app.edo.service import EdoBuildError, message_docs, envelope

UPD_TYPE = "UniversalTransferDocument"
UPD_FUNCTION = "СЧФДОП"
UPD_VERSION = "utd970_05_03_01"
INVOICE_TYPE = "XmlProformaInvoice"
INVOICE_FUNCTION = "default"
INVOICE_VERSION = "proformainvoice29_05_01_01"


def _meta(d: dict) -> list:
    m = d.get("markup") or {}
    out = [{"Key": "FileName", "Value": d.get("filename") or f"{d['kind']}.bin"}]
    if d.get("kind") == "УПД":
        return out                      # формализованный XML не принимает дополнительные метаданные
    if d.get("kind") == "ДС":
        # Тип ДС требует договор; для «Доп. соглашения» ещё сумму/валюту (см. GetDocumentTypes).
        out.append({"Key": "DocumentNumber", "Value": str(m.get("number") or "")})
        if m.get("date"):
            out.append({"Key": "DocumentDate", "Value": m["date"]})
        if m.get("amount") is not None:
            out.append({"Key": "TotalSum", "Value": f"{float(m.get('amount') or 0):.2f}"})
        out.append({"Key": "CurrencyCode", "Value": "643"})
        if m.get("contract_number"):
            out.append({"Key": "ContractDocumentNumber", "Value": str(m["contract_number"])})
        if m.get("contract_date"):
            out.append({"Key": "ContractDocumentDate", "Value": m["contract_date"]})
        return out
    if m.get("number"):
        out.append({"Key": "DocumentNumber", "Value": str(m["number"])})
    if m.get("date"):
        out.append({"Key": "DocumentDate", "Value": m["date"]})
    return out


def _type_of(d: dict) -> str:
    if d.get("kind") == "УПД":
        return UPD_TYPE
    if d.get("kind") == "счёт":
        return INVOICE_TYPE
    if d.get("kind") == "ДС":
        return "SupplementaryAgreement" if (d.get("markup") or {}).get("document_kind") == "дс" else "ContractAppendix"
    return "Nonformalized"


def message_payload(db: Session, m, client, recipient: Optional[dict] = None,
                    require_reports: bool = False, docs: Optional[list] = None) -> dict:
    """Собрать тело PostMessage. `docs` — часть конверта при разбивке по лимиту."""
    env = envelope(db, m, require_reports=require_reports)
    if env["errors"]:
        raise EdoBuildError(env["errors"])
    rec = recipient or env["recipient"]
    if not rec.get("inn"):
        raise EdoBuildError(["у контрагента не заполнен ИНН — получатель в Диадоке не найден"])
    to_box = client.recipient_box(rec["inn"], rec.get("kpp"))
    if not to_box:
        raise EdoBuildError([f"контрагент ИНН {rec['inn']} не найден в Диадоке — пригласите его"])
    from_box = client.resolve_box()
    attachments = []
    for i, d in enumerate(docs if docs is not None else message_docs(db, m, require_reports=require_reports), start=1):
        kind = d["kind"]
        item = {
            "SignedContent": {"Content": base64.b64encode(d["content"]).decode("ascii")},
            "NeedRecipientSignature": kind in ("ДС", "УПД"),
            "CustomDocumentId": f"{m.code}/{kind}-{i}",
            "TypeNamedId": _type_of(d),
        }
        if kind not in ("УПД", "счёт"):
            item["Metadata"] = _meta(d)
        if kind == "УПД":
            item["Function"] = UPD_FUNCTION
            item["Version"] = UPD_VERSION
        if kind == "счёт":
            # Формализованный счёт: Диадок разбирает XML по схеме и показывает документ с разметкой,
            # а не вложением. Metadata не передаём — поля берутся из XML (Source=Xml).
            item["Function"] = INVOICE_FUNCTION
            item["Version"] = INVOICE_VERSION
        attachments.append(item)
    return {"FromBoxId": from_box, "ToBoxId": to_box, "IsDraft": True, "DocumentAttachments": attachments}
