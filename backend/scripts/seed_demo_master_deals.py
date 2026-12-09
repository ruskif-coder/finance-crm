# -*- coding: utf-8 -*-
"""Демо-пакеты для проверки экранов: по одному на каждый статус + варианты ЭДО.

Локальный стенд. Коды DEMO-xx, месяц 2026-12; исходные данные не меняются.
"""
from datetime import date

import app.model_registry  # noqa: F401
from app.database import SessionLocal
from app.edo import state as ES
from app.edo.models import EdoDocument, EdoMessage
from app.master_deal.models import MasterDeal, MasterDealUpd
from app.sales.models import SalesAnnex
from scripts._stand_guard import require_stand

PREFIX = "DEMO-"
PERIOD = "2026-12"
SOURCE = "M-0004"

# code, status, kind of docs/edo, note
CASES = [
    ("DEMO-01", "черновик", "draft", "пустой черновик пакета"),
    ("DEMO-02", "согласование", "agree", "ДС выпущен, ждём согласование"),
    ("DEMO-03", "ждём закрытия", "start", "стартовый пакет"),
    ("DEMO-04", "ждём 1С", "wait1c", "ДС согласован, комплект у бухгалтера"),
    ("DEMO-05", "выставление", "issue", "документы готовы к отправке"),
    ("DEMO-06", "ждём контрагента", "sent", "ЭДО: отправлено, ждём подпись"),
    ("DEMO-07", "ждём перевыпуска", "annulled", "часть документов аннулирована"),
    ("DEMO-08", "ждём сканы", "paper", "бумага, отправлено, ждём сканы"),
    ("DEMO-09", "ждём оплату", "signed", "всё подписано, ждём оплату"),
    ("DEMO-10", "архив", "archive", "закрытый пакет"),
    ("DEMO-11", "ждём контрагента", "edo_draft", "есть черновик ЭДО — ждёт нашей подписи"),
    ("DEMO-12", "ждём контрагента", "edo_sent", "отправлено в ЭДО — ждёт подписи клиента"),
    ("DEMO-13", "ждём контрагента", "edo_rejected", "клиент отклонил УПД"),
    ("DEMO-14", "ждём перевыпуска", "edo_revoked", "контрагент аннулировал ДС"),
]


def _copy_columns(obj, skip):
    return {c.name: getattr(obj, c.name) for c in obj.__table__.columns if c.name not in skip}


def cleanup(db):
    ids = [m.id for m in db.query(MasterDeal).filter(MasterDeal.code.like(PREFIX + "%")).all()]
    if not ids:
        return
    db.query(EdoDocument).filter(EdoDocument.message_id.in_(
        db.query(EdoMessage.id).filter(EdoMessage.master_deal_id.in_(ids)))).delete(synchronize_session=False)
    db.query(EdoMessage).filter(EdoMessage.master_deal_id.in_(ids)).delete(synchronize_session=False)
    db.query(MasterDealUpd).filter(MasterDealUpd.master_deal_id.in_(ids)).delete(synchronize_session=False)
    db.query(SalesAnnex).filter(SalesAnnex.master_deal_id.in_(ids)).delete(synchronize_session=False)
    db.query(MasterDeal).filter(MasterDeal.id.in_(ids)).delete(synchronize_session=False)
    db.flush()


def make(db, src, no, status, mode):
    m = MasterDeal(**{**_copy_columns(src, {"id", "code", "status", "created_at", "updated_at"}),
                      "code": f"{PREFIX}{no:02d}", "status": status, "period": PERIOD,
                      "start_no": 9000 + no, "issued_at_start": mode == "start"})
    db.add(m); db.flush()
    a = SalesAnnex(**{**_copy_columns(db.query(SalesAnnex).filter_by(master_deal_id=src.id).first(),
                                      {"id", "master_deal_id", "no", "number", "sub_no"}),
                      "master_deal_id": m.id, "no": 9000 + no, "sub_no": None,
                      "number": f"ДС № {9000 + no}", "date": date(2026, 12, 1),
                      "period_from": date(2026, 12, 1), "period_to": date(2026, 12, 31),
                      "status": "подтверждён", "doc_kind": "дс", "kind": "main"})
    db.add(a); db.flush()
    k = MasterDealUpd(**{**_copy_columns(db.query(MasterDealUpd).filter_by(master_deal_id=src.id).first(),
                                         {"id", "master_deal_id", "annex_id", "upd_no"}),
                         "master_deal_id": m.id, "annex_id": a.id, "upd_no": 1,
                         "onec_upd_no": f"DEMO-{no}", "onec_invoice_no": f"DEMO-{no}",
                         "onec_upd_date": date(2026, 12, 1), "onec_invoice_date": date(2026, 12, 1)})
    db.add(k); db.flush()
    # Канал и подписи — по сценарию.
    paper = mode == "paper"
    a.sign_channel = k.sign_channel = "бумага" if paper else "ЭДО"
    if mode in ("sent", "paper", "signed", "archive", "edo_sent", "edo_rejected", "edo_revoked"):
        a.sign_state = k.sign_state = "выставлен"
    if mode in ("signed", "archive"):
        a.sign_state = k.sign_state = "подписан"
    if mode == "agree":
        a.sign_state = "выпущен"
    if mode == "wait1c":
        a.sign_state, k.sign_state = "согласован", "подписан у нас"
    if mode == "issue":
        a.sign_state, k.sign_state = "выпущен", "подписан у нас"
    if mode == "annulled":
        a.sign_state, k.sign_state = "выставлен", "подписан"
        a.annul_state, k.annul_state = "Аннулирован", "Аннулирован"
        a.annul_initiator = k.annul_initiator = "контрагент"
    db.flush()
    # ЭДО-сообщения для сценариев 11–14 (и для sent, чтобы чип был живым).
    if mode in ("sent", "edo_draft", "edo_sent", "edo_rejected", "edo_revoked"):
        draft = mode == "edo_draft"
        msg = EdoMessage(master_deal_id=m.id, kind="пакет", state="черновик" if draft else "отправлен",
                         message_id=f"demo-{m.code}", meta={"demo": True})
        db.add(msg); db.flush()
        ds_state = ES.DOC_IN_MESSAGE if draft else ES.DOC_DELIVERED
        up_state = ES.DOC_IN_MESSAGE if draft else ES.DOC_DELIVERED
        if mode == "edo_rejected":
            up_state = ES.DOC_REJECTED
        if mode == "edo_revoked":
            a.sign_state = "выставлен"
            ds_state = ES.DOC_ANNULLED
        db.add(EdoDocument(message_id=msg.id, kind=ES.DOC_DS, annex_id=a.id, entity_id=f"demo-ds-{no}",
                           state=ds_state, annul_state="Аннулирован" if ds_state == ES.DOC_ANNULLED else None,
                           annul_initiator="контрагент" if ds_state == ES.DOC_ANNULLED else None,
                           source="вручную", markup={"number": str(9000 + no), "date": "2026-12-01"}))
        db.add(EdoDocument(message_id=msg.id, kind=ES.DOC_UPD, upd_id=k.id, entity_id=f"demo-upd-{no}",
                           state=up_state, reject_reason="демо: не тот документ" if up_state == ES.DOC_REJECTED else None,
                           source="вручную", markup={"number": f"DEMO-{no}", "date": "2026-12-01"}))
        db.flush()
    return m, a, k


def main():
    require_stand("демо: пакеты закрытия")
    db = SessionLocal()
    try:
        cleanup(db)
        src = db.query(MasterDeal).filter_by(code=SOURCE).first()
        if src is None:
            raise RuntimeError(f"нет исходного пакета {SOURCE}")
        for i, (code, status, mode, note) in enumerate(CASES, start=1):
            m, a, k = make(db, src, i, status, mode)
            print(f"{code} · {status} · ДС {a.number} · УПД {k.upd_no} · {note}")
        db.commit()
    except Exception:
        db.rollback(); raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
