# -*- coding: utf-8 -*-
"""Реестр мастер-сделок («Финансы → Мастер-сделки»): одной выборкой, без пересчёта сверки — суммы из комплектов УПД (есть после
раскладки) или пусто. Эффективность — только с правом и только у пакетов с раскладкой."""
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.master_deal import scope as SC
from app.master_deal import status as MST
from app.master_deal import to_annex as TA

_ROWS = text("""
    SELECT m.id, m.code, m.status, m.period, c.contract_number, c.contract_date, cp.name, pay.name,
           coalesce(u.name, u.email),
           (SELECT count(*) FROM master_deal_items i WHERE i.master_deal_id = m.id),
           (SELECT sum(net) FROM master_deal_upds x WHERE x.master_deal_id = m.id),
           (SELECT sum(gross) FROM master_deal_upds x WHERE x.master_deal_id = m.id),
           m.created_at,
           (SELECT array_agg(DISTINCT a.name ORDER BY a.name) FROM master_deal_items i JOIN sales_deals d ON d.id = i.deal_id
              JOIN sales_advertisers a ON a.id = d.advertiser_id WHERE i.master_deal_id = m.id),
           (SELECT array_agg(DISTINCT b.name ORDER BY b.name) FROM master_deal_items i JOIN sales_deals d ON d.id = i.deal_id
              JOIN sales_brands b ON b.id = d.brand_id WHERE i.master_deal_id = m.id),
           (SELECT array_agg(d.code ORDER BY d.code) FROM master_deal_items i JOIN sales_deals d ON d.id = i.deal_id
             WHERE i.master_deal_id = m.id AND d.code IS NOT NULL)
      FROM master_deals m
      LEFT JOIN contracts c ON c.id = m.contract_id
      LEFT JOIN counterparties cp ON cp.id = c.counterparty_id
      LEFT JOIN counterparties pay ON pay.id = m.payer_counterparty_id
      LEFT JOIN users u ON u.id = m.created_by
     ORDER BY m.period DESC, m.code DESC""")


_COUNT_IDS = text("SELECT id FROM master_deals WHERE status = :s")


def count_status(db: Session, user, status: str) -> int:
    """Сколько пакетов в статусе `status` видит пользователь — только число, для счётчика в меню (24.11.2026).

    Отбор — тот же, что у реестра (`all_in_scope`, строгое правило): число в меню обязано совпасть с числом
    на вкладке экрана. Один `SELECT id` вместо полной выдачи реестра: счётчик опрашивается с каждой страницы
    раз в минуту, а `rows()` тянет суммы, ДС и сверку."""
    ids = [r[0] for r in db.execute(_COUNT_IDS, {"s": status})]
    return len(SC.ids_all_in_scope(db, ids, SC.own_reps(db, user)))


def row_efficiency(db: Session, m) -> dict:
    from app.final_recon import closing as CL
    from app.master_deal import efficiency as EF
    from app.sales.models import SalesDeal
    ids = [r[0] for r in db.execute(text("SELECT deal_id FROM master_deal_items WHERE master_deal_id = :m"), {"m": m.id})]
    return EF.total([EF.row(d.code, CL.compute(db, d), EF.estimate(db, d.id)) for d in (db.get(SalesDeal, i) for i in ids)])


def _iso(v, **kw):
    return v.isoformat(**kw) if v else None


def _edo_stage(db: Session, m) -> str:
    """Стадия ЭДО для строки реестра и массовой выгрузки: new | draft | sent."""
    from app.edo import locks
    from app.edo.models import EdoMessage
    msgs = (db.query(EdoMessage).filter(EdoMessage.master_deal_id == m.id,
                                        EdoMessage.state.in_(("черновик", "отправлен")))
            .order_by(EdoMessage.id.desc()).all())
    for msg in msgs:
        if msg.state == "черновик":
            return "draft"
        if locks.message_has_live_docs(db, msg):
            return "sent"
    return "new"


def rows(db: Session, user) -> list:
    """Строки реестра. Сверка сделки — один раз за запрос (`CL.memo`, аудит 21.10.2026); пакетные
    расчёты (документы, канал, ДС, область «свои») — памятка чтения на запрос (владелец 15.12.2026)."""
    from app import read_memo as RM
    from app.final_recon import closing as CL
    with CL.memo(db), RM.memo(db):
        # сделки всех пакетов — для массовой предзагрузки плана/факта/РК/входов (15.12.2026)
        ids = [r[0] for r in db.execute(text("SELECT DISTINCT deal_id FROM master_deal_items")).all()]
        with CL.bulk(db, ids):
            return _rows(db, user)


def _rows(db: Session, user) -> list:
    from app.master_deal import issue as IS
    from app.master_deal.models import MasterDeal
    from app.edo.links import web_link as EDO_LINK
    own = SC.own_reps(db, user)
    fin = SC.can_finance(db, user)
    # Заявки на подпись — коротким блоком в строке: второй режим экрана «Требует подписи» фильтрует тот же массив.
    reqs = {}
    for mid, rid, kind, state, at, doc_id, annul_id, doc_kind, entity_id, web_link, remote_mid, number, upd_no in db.execute(text("""
            SELECT r.master_deal_id, r.id, r.kind, r.state, r.created_at,
                   r.document_id, r.annulment_id, d.kind, d.entity_id, d.web_link,
                   em.message_id, a.number, k.upd_no
              FROM edo_requests r
              JOIN edo_messages em ON em.id = r.message_id
              LEFT JOIN edo_annulments an ON an.id = r.annulment_id
              LEFT JOIN edo_documents d ON d.id = r.document_id
              LEFT JOIN sales_annexes a ON a.id = d.annex_id
              LEFT JOIN master_deal_upds k ON k.id = d.upd_id
             WHERE r.state IN ('ждёт подписи', 'подписано, ждём подтверждения')
               AND (r.kind = 'аннулировать' AND an.state IN ('ждёт подписи', 'ждёт аннулирования')
                    OR r.kind = 'отправить' AND em.state = 'черновик')
             ORDER BY r.created_at, r.id""")).all():
        reqs.setdefault(mid, []).append({
            "id": rid, "kind": kind, "state": state,
            "created_at": _iso(at, timespec="seconds"),
            "document_id": doc_id, "annulment_id": annul_id,
            "document_kind": doc_kind, "entity_id": entity_id,
            "web_link": web_link or EDO_LINK(remote_mid, entity_id, db=db),
            "number": number or upd_no,
        })
    # Чипы подписи и оплаты — двумя запросами на весь реестр, а не по запросу на строку (04.12.2026).
    signed = {}
    for mid, total, ok in db.execute(text("""
            SELECT master_deal_id, count(*), count(*) FILTER (WHERE sign_state = 'подписан')
              FROM (SELECT master_deal_id, sign_state FROM sales_annexes
                     WHERE master_deal_id IS NOT NULL AND no IS NOT NULL
                    UNION ALL
                    SELECT master_deal_id, sign_state FROM master_deal_upds) x
             GROUP BY master_deal_id""")).all():
        signed[mid] = (int(total), int(ok))
    paid = {}
    for mid, total, ok in db.execute(text("""
            SELECT k.master_deal_id, count(*),
                   count(*) FILTER (WHERE coalesce(p.paid, 0) + 0.01 >= coalesce(k.gross, 0))
              FROM master_deal_upds k
              LEFT JOIN LATERAL (
                  SELECT sum(CASE WHEN o.income > 0 THEN o.income ELSE o.expense END) AS paid
                    FROM operations o
                   WHERE o.status = 'ОПЛАЧЕНО'
                     AND (o.master_deal_upd_id = k.id
                          OR o.parent_operation_id IN (SELECT id FROM operations WHERE master_deal_upd_id = k.id))
              ) p ON true
             GROUP BY k.master_deal_id""")).all():
        paid[mid] = (int(total), int(ok))
    out = []
    reg_rows = db.execute(_ROWS).all()
    # Пакеты — одним запросом на весь реестр, а не db.get в цикле (15.12.2026).
    mds = {md.id: md for md in db.query(MasterDeal).filter(
        MasterDeal.id.in_([r[0] for r in reg_rows] or [0])).all()}
    for r in reg_rows:
        m = mds.get(r[0])
        if not SC.all_in_scope(db, m, own):            # как карточка: суммы и эффективность всего пакета (аудит 21.10.2026)
            continue
        closing = m.status in (MST.WAIT_CONTRACTOR, MST.WAIT_SCANS, MST.WAIT_PAY)
        sig = signed.get(m.id) if closing else None
        pay = paid.get(m.id) if closing else None
        out.append({"code": r[1], "status": r[2], "status_label": MST.label(db, m), "todo": MST.todo(db, m), "period": r[3],
                    "signed": sig[1] if sig else None, "docs_total": sig[0] if sig else None,
                    "paid_kits": pay[1] if pay else None, "kits_total": pay[0] if pay else None,
                    "contract": {"number": r[4], "date": _iso(r[5])}, "counterparty": r[6], "payer": r[7], "built_by": r[8],
                    "deals": r[9], "net": round(r[10], 2) if r[10] is not None else None,
                    "gross": round(r[11], 2) if r[11] is not None else None,
                    "ds": [a["number"] for a in TA.annexes_of(db, m)], "created_at": _iso(r[12], timespec="seconds"),
                    "advertisers": list(r[13] or []), "brands": list(r[14] or []),
                    "deal_codes": list(r[15] or []),           # поиск реестра по коду исходной сделки (12.11.2026)
                    "contract_id": m.contract_id, "step": MST.row_step(db, m), "send": MST.send_count(db, m),
                    "requests": reqs.get(m.id, []),
                    "edo_stage": _edo_stage(db, m),
                    # канал — отдельной колонкой (хендофф v2): бумажный по факту пакет остаётся бумажным, иначе — из договора
                    "channel": MST.PAPER if MST.is_paper(db, m) else MST.channel_of(db, m),
                    # «Ждём сканы» (23.11.2026, владелец): бумажный пакет ждёт сканов и в «ждём оплату», и в «ждём сканы» —
                    # вкладка показывает его в обеих, пока подписанных документов нет. Оплата при этом в архив не уводит:
                    # в архив пускает только `_check_forward` по подписанным документам.
                    "scans": bool(MST.is_paper(db, m) and m.status in (MST.WAIT_PAY, MST.WAIT_SCANS)
                                  and IS.unsigned(db, m)),
                    **({"efficiency": row_efficiency(db, m)} if fin and r[10] is not None else {})})
    return out
