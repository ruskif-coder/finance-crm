# -*- coding: utf-8 -*-
"""Сборка MessageToPost для Диадока: конверт пакета → DocumentAttachments.

Черновик (`IsDraft=true`): содержимое без подписи, `SignedContent.Content` в base64. Подписывает человек в Диадоке.
Тип `Nonformalized` для ДС/отчёта, `UniversalTransferDocument` для УПД. Точные `TypeNamedId`/метаданные проверяются
на тестовом контуре; здесь — контракт из документации Диадока.
"""
import base64
from typing import Optional

from sqlalchemy.orm import Session

from app.edo.service import EdoBuildError, message_docs, envelope

UPD_TYPE = "UniversalTransferDocument"
UPD_FUNCTION = "СЧФДОП"
UPD_VERSION = "utd970_05_03_01"


def _meta(d: dict) -> list:
    m = d.get("markup") or {}
    out = [{"Key": "FileName", "Value": d.get("filename") or f"{d['kind']}.bin"}]
    if m.get("number"):
        out.append({"Key": "DocumentNumber", "Value": str(m["number"])})
    if m.get("date"):
        out.append({"Key": "DocumentDate", "Value": m["date"]})
    return out


def message_payload(db: Session, m, client, recipient: Optional[dict] = None) -> dict:
    """Собрать тело PostMessage. `client` — DiadokClient (нужен для ящиков); без ящика получателя — отказ."""
    env = envelope(db, m)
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
    for i, d in enumerate(message_docs(db, m), start=1):
        kind = d["kind"]
        item = {
            "SignedContent": {"Content": base64.b64encode(d["content"]).decode("ascii")},
            "NeedRecipientSignature": kind in ("ДС", "УПД"),
            "CustomDocumentId": f"{m.code}/{kind}-{i}",
            "Metadata": _meta(d),
            "TypeNamedId": UPD_TYPE if kind == "УПД" else "Nonformalized",
        }
        if kind == "УПД":
            item["Function"] = UPD_FUNCTION
            item["Version"] = UPD_VERSION
        attachments.append(item)
    return {"FromBoxId": from_box, "ToBoxId": to_box, "IsDraft": True, "DocumentAttachments": attachments}
