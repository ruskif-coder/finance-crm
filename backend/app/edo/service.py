# -*- coding: utf-8 -*-
"""Сборка конверта ЭДО из пакета (этап 1): что именно уйдёт, готово ли и кому.

Пока без Диадока: `envelope()` — предпросмотр и проверки, `manifest()` — те же данные для тестов и экрана. Отправка
появится на шаге 2–4; здесь ни одного сетевого вызова.
"""
import hashlib
import json
import os
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.edo.state import DOC_DS, DOC_INVOICE, DOC_UPD, KIND_PACKAGE, KIND_START, MESSAGE_DELETED
from app.master_deal import status as ST
from app.master_deal import to_annex as TA

MAX_LABEL = 200
MAX_MESSAGE_BYTES = int(os.getenv("EDO_MESSAGE_MAX_BYTES", str(20 * 1024 * 1024)))


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _external(db: Session, annex) -> bool:
    from app.sales import annex_external as X
    return X.is_external(annex)


def _file(db: Session, kind: str, annex_id: Optional[int] = None, upd_no: Optional[int] = None):
    from app.master_deal.models import MasterDealFile
    q = db.query(MasterDealFile).filter(MasterDealFile.kind == kind)
    q = q.filter(MasterDealFile.annex_id == annex_id) if annex_id is not None else q.filter(MasterDealFile.upd_no == upd_no)
    return q.order_by(MasterDealFile.id.desc()).first()


def recipient(db: Session, m) -> dict:
    """Получатель — контрагент договора (сторона платёжного договора), не плательщик пакета."""
    row = db.execute(text("""
        SELECT c.counterparty_id, cp.name, cp.edo_id, cp.inn, cp.kpp, m.payer_counterparty_id, pay.name
          FROM master_deals m
          JOIN contracts c ON c.id = m.contract_id
          LEFT JOIN counterparties cp ON cp.id = c.counterparty_id
          LEFT JOIN counterparties pay ON pay.id = m.payer_counterparty_id
         WHERE m.id = :m"""), {"m": m.id}).first()
    if row is None or not row[0]:
        return {"id": None, "name": None, "warning": "у договора не задан контрагент"}
    out = {"id": row[0], "name": row[1], "inn": row[3], "kpp": row[4], "warning": None}
    if not (row[2] or "").strip():
        out["warning"] = "у контрагента не заполнен edo_id — пригласите его в Диадок"
    if row[5] and row[5] != row[0]:
        payer = f"плательщик «{row[6]}» ≠ сторона договора — проверить"
        out["warning"] = f"{out['warning']}; {payer}" if out["warning"] else payer
    return out


def kind_of(db: Session, m) -> str:
    """Стартовый ДС уходит один, до комплектов; закрывающий пакет — всё остальное."""
    kits = db.execute(text("SELECT count(*) FROM master_deal_upds WHERE master_deal_id = :m"), {"m": m.id}).scalar() or 0
    return KIND_START if getattr(m, "issued_at_start", False) and not kits else KIND_PACKAGE


def _iso(d):
    return d.isoformat() if d else None


def _ru(iso: str) -> str:
    from datetime import date
    try:
        return date.fromisoformat(iso).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return iso or ""


def _ds_markup(db: Session, annex) -> dict:
    """Разметка ДС: вид — из `doc_kind` (фиксируется при выпуске), иначе тумблер договора; номер/дата/сумма/
    договор — из самого ДС и договора. `type_named_id` заполнится после шага 0, когда узнаем коды Диадока."""
    from app.annex_tpl import doc_kind as DK
    from app.models import Contract
    contract = db.get(Contract, annex.contract_id) if annex.contract_id else None
    kind = DK.resolve(getattr(annex, "doc_kind", None), getattr(contract, "annex_word", None), is_master=True)
    return {"document_type": "Дополнительное соглашение" if kind == "дс" else "Приложение к договору",
            "document_kind": kind, "type_named_id": "SupplementaryAgreement" if kind == "дс" else "ContractAppendix",
            "number": str(annex.no) if annex.no is not None else None, "number_text": annex.number,
            "date": _iso(annex.date), "amount": annex.total_amount, "currency": annex.currency or "RUB",
            "contract_number": getattr(contract, "contract_number", None),
            "contract_date": _iso(getattr(contract, "contract_date", None)),
            "contract_type": None, "comment": None}


def _upd_markup(k) -> dict:
    return {"document_type": "УПД", "type_named_id": None, "function": "СЧФДОП", "version": None,
            "number": k.onec_upd_no or str(k.upd_no), "date": _iso(k.onec_upd_date),
            "amount": k.onec_gross if k.onec_gross is not None else k.gross, "currency": "RUB",
            "contract_number": None, "contract_date": None, "comment": None}


def _invoice_markup(k) -> dict:
    return {"document_type": "Счёт", "type_named_id": None,
            "number": k.onec_invoice_no or str(k.upd_no), "date": _iso(k.onec_invoice_date),
            "amount": k.onec_gross if k.onec_gross is not None else k.gross, "currency": "RUB",
            "contract_number": None, "contract_date": None, "comment": None}


def _report_markup(rep, code: str) -> dict:
    return {"document_type": "Отчёт", "type_named_id": None, "number": None,
            "date": _iso(getattr(rep, "synced_at", None).date() if getattr(rep, "synced_at", None) else None),
            "amount": None, "currency": "RUB", "contract_number": None, "contract_date": None,
            "comment": f"сделка {code}"}


def markup_label(kind: str, markup: dict) -> str:
    """Строка для предпросмотра: «Приложение к договору № 17 от 01.10.2026»."""
    m = markup or {}
    name = m.get("document_type") or kind
    no = m.get("number")
    dt = _ru(m.get("date"))
    if no and dt:
        return f"{name} № {no} от {dt}"
    if no:
        return f"{name} № {no}"
    if dt:
        return f"{name} от {dt}"
    return name


def envelope(db: Session, m, require_reports: bool = False) -> dict:
    """Что уйдёт в ЭДО: ДС, комплекты (УПД + счёт), отчёты сделок. `ready` — можно собирать конверт.
    Отчёт пока не обязателен (решение 08.12.2026): при отсутствии — предупреждение и место в пакете; `require_reports=True` — будущая опция сборки."""
    from app.onec_desk import invoice_xml as IX
    from app.master_deal import doc_sign as DSG
    from app.sales.models import SalesAnnex

    kind = kind_of(db, m)
    docs, errors, warnings = [], [], []
    if ST.is_paper(db, m):
        errors.append("пакет бумажный — в ЭДО не выгружается")
    for a in TA.annexes_of(db, m):
        annex = db.get(SalesAnnex, a["id"])
        label = a.get("number") or f"ДС id {a['id']}"
        if annex is None:
            errors.append(f"{label}: документ не найден")
            continue
        if annex.no is None:
            errors.append(f"{label}: ДС не подтверждён — номера нет")
            continue
        if kind == KIND_PACKAGE and annex.sign_state in (DSG.SENT, DSG.SIGNED):
            continue                       # стартовый ДС уже ушёл отдельным конвертом — в закрывающий не дублируем
        if _external(db, annex):
            f = _file(db, "скан ДС", annex_id=annex.id)
            if f is None and annex.edo_link:
                errors.append(f"{label}: ДС подписан вне системы, но файла нет — только ссылка ЭДО")
            elif f is None:
                errors.append(f"{label}: нет файла внешнего ДС")
            docs.append({"kind": DOC_DS, "label": label, "annex_id": annex.id, "file": f.filename if f else None,
                         "ready": bool(f), "external": True, "markup": _ds_markup(db, annex)})
        else:
            # Хэш — по снимку раскладки, а не по байтам PDF: PDF-сборка может менять служебные поля, и черновик
            # пересобирался бы на каждом открытии (план §8.2: сравнение по снимку, не по байтам).
            snap = {"no": annex.no, "date": annex.date.isoformat() if annex.date else None,
                    "total": float(annex.total_amount or 0), "rows": annex.rows, "blocks": annex.blocks}
            docs.append({"kind": DOC_DS, "label": label, "annex_id": annex.id, "ready": True, "external": False,
                         "hash": _hash(json.dumps(snap, sort_keys=True, default=str).encode()),
                         "markup": _ds_markup(db, annex)})

    from app.master_deal.models import MasterDealUpd
    from app.master_deal.docs import _onec_files
    files = _onec_files(db, m)
    for k in db.query(MasterDealUpd).filter(MasterDealUpd.master_deal_id == m.id).order_by(MasterDealUpd.upd_no):
        have = files.get(k.upd_no) or {}
        label = f"комплект {k.upd_no}"
        if k.onec_upd_no is None or k.onec_invoice_no is None:
            errors.append(f"{label}: нет номера УПД или счёта из 1С")
        if "xml" not in have:
            errors.append(f"{label}: нет XML УПД из 1С")
        else:
            docs.append({"kind": DOC_UPD, "label": f"УПД № {k.onec_upd_no or k.upd_no}", "upd_id": k.id,
                         "file": have["xml"]["filename"], "ready": True, "markup": _upd_markup(k)})
        try:
            xname, xdata = IX.for_kit(db, m, k)
            docs.append({"kind": DOC_INVOICE, "label": f"счёт № {k.onec_invoice_no or k.upd_no}", "upd_id": k.id,
                         "file": xname, "ready": True, "hash": _hash(xdata), "markup": _invoice_markup(k)})
        except IX.InvoiceXmlError as e:
            errors.append(f"{label}: XML счёта не собран — {e.message}")

    from app.sales.models import SalesDealFile
    deals = db.execute(text("""SELECT i.deal_id, d.code FROM master_deal_items i
                                  JOIN sales_deals d ON d.id = i.deal_id
                                 WHERE i.master_deal_id = :m ORDER BY d.code"""), {"m": m.id}).all()
    if kind == KIND_START:
        deals = []                         # стартовый ДС уходит один; отчёты — в закрывающем конверте
    for deal_id, code in deals:
        rep = db.query(SalesDealFile).filter(SalesDealFile.deal_id == deal_id,
                                             SalesDealFile.kind == "report").first()
        if rep is None:
            msg = f"сделка {code}: отчёта нет — приложите его в карточке сделки"
            (errors if require_reports else warnings).append(msg)
            continue
        docs.append({"kind": "доп", "label": f"отчёт по РК · {code}", "deal_id": deal_id,
                     "file": rep.filename, "ready": True, "markup": _report_markup(rep, code)})

    if not docs:
        errors.append("в пакете нечего отправлять")
    rec = recipient(db, m)
    if rec["id"] is None:
        errors.append(rec["warning"] or "у договора не задан контрагент")
    elif rec["warning"]:
        warnings.append(rec["warning"])      # плательщик ≠ сторона договора: предупреждение, не запрет
    return {"package": m.code, "kind": kind, "status": m.status, "recipient": rec,
            "docs": docs, "errors": errors, "warnings": warnings, "ready": not errors, "channel": ST.channel_of(db, m)}


class EdoBuildError(Exception):
    """Конверт не собрался: причины для человека, ни одного байта наружу."""

    def __init__(self, errors):
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


def _read_upload(path: str) -> bytes:
    from app.files_safe import existing_upload_path
    with open(existing_upload_path(path), "rb") as fh:
        return fh.read()


def _kit_file(db: Session, m, upd_no: int, kind: str):
    from app.master_deal.models import MasterDealFile
    return (db.query(MasterDealFile)
            .filter(MasterDealFile.master_deal_id == m.id, MasterDealFile.upd_no == upd_no,
                    MasterDealFile.kind == kind)
            .order_by(MasterDealFile.id.desc()).first())


def message_docs(db: Session, m, require_reports: bool = False) -> list:
    """Документы конверта с содержимым: [{kind,label,filename,content,hash}]. Только чтение, без Диадока.

    Содержимое нужно, когда клиент Диадока подключён: ДС — PDF печатной формы (внешний — файл клиента), комплект —
    XML УПД из 1С и XML счёта ФНС, отчёт — файл из карточки сделки. Несобранное — `EdoBuildError` со списком причин.
    """
    from app.onec_desk import invoice_xml as IX
    from app.sales import annex_external as X
    from app.sales.models import SalesAnnex, SalesDealFile

    env = envelope(db, m, require_reports=require_reports)
    errors = list(env["errors"])
    docs = []
    for d in env["docs"]:
        try:
            if d["kind"] == DOC_DS:
                annex = db.get(SalesAnnex, d["annex_id"])
                if annex is None:
                    raise ValueError("ДС не найден")
                if X.is_external(annex):
                    f = _file(db, "скан ДС", annex_id=annex.id)
                    if f is None:
                        raise ValueError("нет файла внешнего ДС")
                    data, name = _read_upload(f.path), f.filename
                else:
                    from app.sales import annex_print
                    name, data = annex_print.printable_pdf(db, annex.id)
            elif d["kind"] == DOC_UPD:
                from app.master_deal.models import MasterDealUpd
                k = db.get(MasterDealUpd, d["upd_id"])
                f = _kit_file(db, m, k.upd_no, "УПД 1С xml") if k is not None else None
                if f is None:
                    raise ValueError("нет XML УПД из 1С")
                data, name = _read_upload(f.path), f.filename
            elif d["kind"] == DOC_INVOICE:
                from app.master_deal.models import MasterDealUpd
                k = db.get(MasterDealUpd, d["upd_id"])
                name, data = IX.for_kit(db, m, k)
            elif d["kind"] == "доп":
                rep = db.query(SalesDealFile).filter(SalesDealFile.deal_id == d["deal_id"],
                                                     SalesDealFile.kind == "report").first()
                if rep is None:
                    raise ValueError("нет отчёта")
                data, name = _read_upload(rep.path), rep.filename
            else:
                raise ValueError("неизвестный вид документа")
        except Exception as e:  # noqa: BLE001 — причина уходит человеку, конверт не собирается
            errors.append(f"{d.get('label') or d['kind']}: {e}")
            continue
        docs.append({"kind": d["kind"], "label": d.get("label"), "filename": name, "content": data,
                     "annex_id": d.get("annex_id"), "upd_id": d.get("upd_id"), "deal_id": d.get("deal_id"),
                     "markup": d.get("markup") or {}, "hash": d.get("hash") or _hash(data)})
    if errors:
        raise EdoBuildError(errors)
    return docs


def split_docs(docs: list, max_bytes: int = MAX_MESSAGE_BYTES) -> list:
    """Разложить конверт по лимиту сообщения: ДС — отдельными единицами, комплект
    (УПД + счёт) — неразрывной парой, отчёт — своей единицей. Возвращает части по порядку."""
    units, ds_units, kit_units, report_units = [], [], {}, []
    for d in docs:
        size = len(d.get("content") or b"")
        if d["kind"] == DOC_DS:
            ds_units.append([d])
        elif d["kind"] in (DOC_UPD, DOC_INVOICE):
            kit_units.setdefault(d.get("upd_id") or d.get("label"), []).append(d)
        else:
            report_units.append([d])
    units = ds_units + list(kit_units.values()) + report_units
    parts, cur, used = [], [], 0
    for unit in units:
        size = sum(len(d.get("content") or b"") for d in unit)
        if cur and used + size > max_bytes:
            parts.append(cur); cur, used = [], 0
        cur += unit
        used += size
    if cur:
        parts.append(cur)
    return parts


def parts_plan(db: Session, m, require_reports: bool = False) -> list:
    """План разбивки для экрана/ручки: части и их размеры. Ничего не отправляет."""
    docs = message_docs(db, m, require_reports=require_reports)
    return [{"documents": len(p), "bytes": sum(len(d.get("content") or b"") for d in p),
             "labels": [d.get("label") or d["kind"] for d in p]}
            for p in split_docs(docs)]


def create_draft(db: Session, m, user=None, require_reports: bool = False) -> dict:
    """Черновик конверта в нашей базе: документы и хэши, без Диадока и без отправки.

    Идемпотентно: у пакета один черновик. Выгрузка в Диадок — следующий шаг, когда настроены ключи; черновик переживает
    перезапуск и не даёт собрать второй конверт поверх первого.
    """
    from app.edo.models import EdoDocument, EdoMessage
    blocked = redraft_blocked(db, m)
    if blocked:
        raise EdoBuildError([blocked])
    kind = kind_of(db, m)
    allowed = m.status == ST.ISSUE or (kind == KIND_START and m.status in (ST.AGREE, ST.WAIT_CLOSE))
    if not allowed:
        raise EdoBuildError(["черновик конверта собирается с «выставления» (стартовый ДС — в фазе старта)"])
    docs = message_docs(db, m, require_reports=require_reports)  # причины — EdoBuildError, наружу их отдаёт роутер
    live = (db.query(EdoMessage).filter(EdoMessage.master_deal_id == m.id, EdoMessage.state == "черновик")
            .order_by(EdoMessage.id.desc()).first())
    rebuilt = False
    if live is not None:
        stored = sorted((d.kind, d.annex_id or 0, d.upd_id or 0, d.content_hash or "",
                         json.dumps(d.markup or {}, sort_keys=True, default=str))
                        for d in db.query(EdoDocument).filter(EdoDocument.message_id == live.id))
        now = sorted((d["kind"], d.get("annex_id") or 0, d.get("upd_id") or 0, d["hash"],
                      json.dumps(d.get("markup") or {}, sort_keys=True, default=str)) for d in docs)
        if stored == now:
            return {"id": live.id, "kind": live.kind, "state": live.state, "documents": len(stored),
                    "message_id": live.message_id, "rebuilt": False}
        db.delete(live)                 # документы изменились — старый черновик врёт про хэши
        db.flush()
        rebuilt = True
    msg = EdoMessage(master_deal_id=m.id, kind=kind, state="черновик",
                     created_by=getattr(user, "id", None))
    db.add(msg)
    db.flush()
    for idx, d in enumerate(docs, start=1):
        db.add(EdoDocument(message_id=msg.id, kind=d["kind"], annex_id=d.get("annex_id"), upd_id=d.get("upd_id"),
                           custom_id=f"{m.code}/{d['kind']}-{idx}",
                           content_hash=d["hash"], markup=d.get("markup") or {}, source="вручную"))
    db.flush()
    return {"id": msg.id, "kind": msg.kind, "state": msg.state, "documents": len(docs),
            "message_id": msg.message_id, "rebuilt": rebuilt}


def send_draft(db: Session, m, user=None, require_reports: bool = False) -> dict:
    """«Отправить в ЭДО»: с ключами — удалённый черновик + заявка; без ключей — локальный черновик + заявка
    (локальный стенд не должен требовать Диадока, но и молча «отправлять» не должен)."""
    from app.edo.client import config
    if config().get("configured"):
        return upload_draft(db, m, user, require_reports=require_reports)
    from app.edo.models import EdoMessage
    draft = create_draft(db, m, user, require_reports=require_reports)
    msg = db.get(EdoMessage, draft["id"])
    _ensure_request(db, m, msg, user)
    db.flush()
    return {**draft, "remote": False, "local_only": True}


def redraft_blocked(db: Session, m) -> str:
    """Нельзя выгружать новый конверт, пока старые документы не аннулированы."""
    from app.edo import annulment as AN
    pending = AN.pending(db, m)
    if pending is not None:
        return "Сначала дождитесь подтверждения аннулирования предыдущих документов"
    return ""


def send_split(db: Session, m, user=None, require_reports: bool = False) -> dict:
    """Отправить пакет несколькими конвертами, если он больше лимита сообщения."""
    from app.edo.client import DiadokClient
    from app.edo.models import EdoDocument, EdoMessage
    from app.edo.payload import message_payload
    if db.query(EdoMessage.id).filter(EdoMessage.master_deal_id == m.id).first():
        raise EdoBuildError(["у пакета уже есть сообщения ЭДО — сначала удалите/аннулируйте их"])
    docs = message_docs(db, m, require_reports=require_reports)
    parts = split_docs(docs)
    if len(parts) <= 1:
        return send_draft(db, m, user, require_reports=require_reports)
    client = DiadokClient()
    out = []
    for n, part in enumerate(parts, start=1):
        msg = EdoMessage(master_deal_id=m.id, kind=kind_of(db, m), state="черновик",
                         meta={"part": n, "parts": len(parts)}, created_by=getattr(user, "id", None))
        db.add(msg); db.flush()
        for i, d in enumerate(part, start=1):
            db.add(EdoDocument(message_id=msg.id, kind=d["kind"], annex_id=d.get("annex_id"),
                               upd_id=d.get("upd_id"), custom_id=f"{m.code}/{d['kind']}-{n}-{i}",
                               content_hash=d["hash"], markup=d.get("markup") or {}, source="вручную"))
        db.flush()
        payload = message_payload(db, m, client, require_reports=require_reports, docs=part)
        res = client.post_message(payload, operation_id=f"edo-{m.id}-{msg.id}")
        mid = (res or {}).get("MessageId")
        if not mid:
            raise EdoBuildError([f"Диадок не вернул MessageId для части {n}"])
        msg.message_id = mid
        msg.meta = {"remote": True, "part": n, "parts": len(parts), "to_box": payload.get("ToBoxId")}
        try:
            _bind_remote_documents(db, msg, client.get_message(mid))
        except Exception:  # noqa: BLE001 — идентификаторы догоним при синхронизации
            pass
        _ensure_request(db, m, msg, user)
        out.append({"id": msg.id, "message_id": mid, "documents": len(part)})
    db.flush()
    return {"split": len(parts), "parts": out, "remote": True}


def _bind_remote_documents(db: Session, msg, got: dict) -> None:
    """Связать локальные документы с EntityId/CustomDocumentId из ответа Диадока.

    После пересборки ДС локальные custom_id (`M-0052/ds-redraft-1`) и удалённые
    (`M-0052/ДС-1`) могут не совпасть, поэтому кроме точного CustomDocumentId
    добираем оставшиеся документы по порядку — иначе следующий sync не найдёт successor.
    """
    from app.edo.models import EdoDocument
    rows = db.query(EdoDocument).filter(EdoDocument.message_id == msg.id).order_by(EdoDocument.id).all()
    by_custom = {d.custom_id: d for d in rows if d.custom_id}
    unmatched = list(rows)
    for entity in got.get("Entities") or []:
        info = entity.get("DocumentInfo") or {}
        custom = info.get("CustomDocumentId")
        row = by_custom.get(custom)
        if row is None and unmatched:
            row = unmatched[0]
        if row is None:
            continue
        row.entity_id = entity.get("EntityId") or info.get("EntityId") or row.entity_id
        if custom:
            row.custom_id = custom
        if row in unmatched:
            unmatched.remove(row)


def upload_draft(db: Session, m, user=None, require_reports: bool = False) -> dict:
    """Локальный черновик → черновик в Диадоке (`PostMessage` с `IsDraft=true`). Возвращает message_id."""
    from app.edo.client import DiadokClient
    from app.edo.payload import message_payload
    blocked = redraft_blocked(db, m)
    if blocked:
        raise EdoBuildError([blocked])
    docs = message_docs(db, m, require_reports=require_reports)
    parts = split_docs(docs)
    if len(parts) > 1:
        return send_split(db, m, user, require_reports=require_reports)
    draft = create_draft(db, m, user, require_reports=require_reports)
    if draft.get("message_id"):
        from app.edo.models import EdoMessage
        _ensure_request(db, m, db.get(EdoMessage, draft["id"]), user)
        db.flush()
        return {**draft, "remote": True}
    client = DiadokClient()
    payload = message_payload(db, m, client, require_reports=require_reports)
    res = client.post_message(payload, operation_id=f"edo-{m.id}-{draft['id']}")
    message_id = (res or {}).get("MessageId")
    if not message_id:
        raise EdoBuildError(["Диадок не вернул MessageId черновика"])
    from app.edo.models import EdoMessage
    msg = db.get(EdoMessage, draft["id"])
    msg.message_id = message_id
    msg.meta = {"remote": True, "to_box": payload.get("ToBoxId")}
    # Диадок возвращает EntityId и наш CustomDocumentId — сохраняем для последующей синхронизации.
    try:
        got = client.get_message(message_id)
        _bind_remote_documents(db, msg, got)
    except Exception:  # noqa: BLE001 — черновик уже создан; идентификаторы догоним при синхронизации
        pass
    _ensure_request(db, m, msg, user)
    db.flush()
    return {**draft, "message_id": message_id, "remote": True}


def sync_package(db: Session, m, user=None) -> dict:
    """Сверить сообщения пакета (в том числе несколько конвертов при разбивке)."""
    from app.edo import sync as SY
    from app.edo.models import EdoMessage
    msgs = (db.query(EdoMessage).filter(EdoMessage.master_deal_id == m.id, EdoMessage.message_id.isnot(None),
                                        EdoMessage.state != MESSAGE_DELETED)
            .order_by(EdoMessage.id).all())
    if not msgs:
        raise EdoBuildError(["у пакета нет выгруженного черновика"])
    out = []
    for msg in msgs:
        out.append(SY.sync_message(db, msg, user))
    last = out[-1]
    return {**last, "parts": len(out)}


def has_counterparty_signature(docs) -> bool:
    """R3: среди ДС/УПД есть подписанный контрагентом — односторонне аннулировать нельзя."""
    return any(getattr(d, "state", None) == "подписан" for d in (docs or []))


def request_annul(db: Session, m, user, reason: str, agreement: bool = False,
                  document_ids: Optional[list] = None, mode: str = "only") -> dict:
    """Заявка на аннулирование. R1 — черновик сначала удаляют; R2 — отправлено без подписи,
    можно односторонне; R3 — контрагент подписал, только по соглашению (agreement=True).
    `document_ids` — выбранные ДС/УПД; пусто — весь пакет."""
    from app.edo import annulment as AN
    from app.edo.models import EdoDocument, EdoMessage, EdoRequest
    reason = (reason or "").strip()
    if not reason:
        raise EdoBuildError(["Аннулирование — с причиной"])
    msg = (db.query(EdoMessage).filter(EdoMessage.master_deal_id == m.id, EdoMessage.message_id.isnot(None),
                                       EdoMessage.state == "отправлен")
           .order_by(EdoMessage.id.desc()).first())
    if msg is None:
        msg = (db.query(EdoMessage).filter(EdoMessage.master_deal_id == m.id, EdoMessage.state == "черновик")
               .order_by(EdoMessage.id.desc()).first())
    if msg is None:
        raise EdoBuildError(["у пакета нет выгруженного сообщения"])
    if msg.state == "черновик":
        raise EdoBuildError(["R1: черновик ещё не отправлен — удалите его, аннулирование не нужно"])
    docs = db.query(EdoDocument).filter(EdoDocument.message_id == msg.id,
                                        EdoDocument.kind.in_((DOC_DS, DOC_UPD))).all()
    ids = [int(x) for x in (document_ids or [])] or [d.id for d in docs]
    if not ids:
        raise EdoBuildError(["в пакете нет ДС/УПД для аннулирования"])
    try:
        ann = AN.create(db, m, user, ids, mode, reason, agreement)
    except ValueError as e:
        raise EdoBuildError([str(e)])
    if ann.get("existing"):
        return {"id": ann["id"], "state": ann["state"], "existing": True, "agreement": agreement,
                "mode": mode, "documents": len(ids)}
    live = (db.query(EdoRequest).filter(EdoRequest.message_id == msg.id, EdoRequest.kind == "аннулировать",
                                        EdoRequest.state.in_(("ждёт подписи", "подписано, ждём подтверждения")))
            .first())
    if live is None:
        db.add(EdoRequest(kind="аннулировать", master_deal_id=m.id, message_id=msg.id, reason=reason,
                          state="ждёт подписи", created_by=getattr(user, "id", None)))
    db.flush()
    return {"id": ann["id"], "state": ann["state"], "existing": False, "agreement": agreement,
            "agreement_required": any(d.state == "подписан" for d in docs), "mode": mode,
            "documents": len(ids)}


def send_revocation(db: Session, m, document_id: int, content_b64: str, signature_b64: str, user):
    """Отправить уже подписанный XML аннулирования (PostMessagePatch). Подпись приходит извне —
    сертификат в системе не хранится."""
    from app.edo.client import DiadokClient
    from app.edo.models import EdoDocument, EdoMessage
    if not (content_b64 or "").strip() or not (signature_b64 or "").strip():
        raise EdoBuildError(["нужны XML аннулирования и подпись"])
    row = db.get(EdoDocument, document_id)
    if row is None:
        raise EdoBuildError(["документ не найден"])
    msg = db.get(EdoMessage, row.message_id)
    if msg is None or msg.master_deal_id != m.id or not msg.message_id or not row.entity_id:
        raise EdoBuildError(["документ не из отправленного сообщения пакета"])
    res = DiadokClient().post_revocation(msg.message_id, row.entity_id, content_b64.strip(), signature_b64.strip())
    return {"message_id": msg.message_id, "document_id": row.entity_id, "patch": bool(res)}


def revocation_xml(db: Session, m, document_id: int, user) -> tuple:
    """Сгенерировать XML предложения об аннулировании для одного документа (V2)."""
    from app.edo.client import DiadokClient
    from app.edo.models import EdoDocument, EdoMessage, EdoRequest
    row = db.get(EdoDocument, document_id)
    if row is None:
        raise EdoBuildError(["документ не найден"])
    msg = db.get(EdoMessage, row.message_id)
    if msg is None or msg.master_deal_id != m.id or not msg.message_id:
        raise EdoBuildError(["документ не из сообщения пакета"])
    if not row.entity_id:
        raise EdoBuildError(["у документа нет EntityId — сначала проверьте статусы"])
    req = (db.query(EdoRequest).filter_by(message_id=msg.id, kind="аннулировать").first())
    xml = DiadokClient().generate_revocation_request_xml(msg.message_id, row.entity_id,
                                                         (req.reason if req else "") or "Аннулирование")
    if isinstance(xml, dict):
        xml = xml.get("Content") or ""
    return (f"revocation_{m.code}_{row.kind}.xml", xml.encode("utf-8") if isinstance(xml, str) else xml)


def _ensure_request(db: Session, m, msg, user=None) -> None:
    """Заявка «отправить» на подпись: одна активная на сообщение (unique-индекс в миграции)."""
    from app.edo.models import EdoRequest
    live = (db.query(EdoRequest).filter(EdoRequest.message_id == msg.id, EdoRequest.kind == "отправить",
                                        EdoRequest.state.in_(("ждёт подписи", "подписано, ждём подтверждения")))
            .first())
    if live is None:
        db.add(EdoRequest(kind="отправить", master_deal_id=m.id, message_id=msg.id, state="ждёт подписи",
                          created_by=getattr(user, "id", None)))
        db.flush()


def discard_draft(db: Session, m) -> bool:
    """Убрать черновик: сначала в Диадоке (если уже выгружен), потом локально; отправленное не трогаем."""
    from app.edo.models import EdoMessage
    live = (db.query(EdoMessage).filter(EdoMessage.master_deal_id == m.id, EdoMessage.state == "черновик")
            .order_by(EdoMessage.id.desc()).first())
    if live is None:
        return False
    if live.message_id:
        from app.edo.client import DiadokClient, EdoError
        try:
            DiadokClient().recycle_draft(live.message_id)
        except EdoError as e:
            if e.status in (403, 404):
                raise EdoBuildError([
                    "R1: Диадок не дал удалить черновик (403) — нужны права сервисной учётки. "
                    "Удалите его вручную в кабинете, затем нажмите «Проверить статусы»"
                ])
            raise
    db.delete(live)
    db.flush()
    return True


def manifest(db: Session, m) -> dict:
    """Короткая версия для тестов и логов: виды и подписи без байтов и без состояния БД."""
    env = envelope(db, m)
    return {"package": env["package"], "kind": env["kind"], "ready": env["ready"],
            "kinds": [d["kind"] for d in env["docs"]], "labels": [d["label"] for d in env["docs"]],
            "errors": env["errors"]}
