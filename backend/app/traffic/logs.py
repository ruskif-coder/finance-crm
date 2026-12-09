# -*- coding: utf-8 -*-
"""Логи обмена с DSP и Weborama для админки трафика (владелец 01.10.2026): вкладка «Логи»,
две ленты, каждая строка — сделка + площадка + креатив.

Журналы живут в разных местах и ссылаются на наши объекты по-разному — сводим здесь:

  DSP (`dsp_send_log`, аналитическая база): `local_ref` = `cr<id>` (креатив РК) или номер
      РК; иначе — хеш DSP в `ms_xxhash` или в параметрах запроса (`xxhash`,
      `campaign_xxhash`), по нему ищется креатив или кампания.
  Weborama (`weborama_submissions`, основная база): `kind` + `local_id` — project → сделка,
      campaign → РК, insertion/tag → площадка РК. Креатива у Weborama нет: пиксель
      заводится на площадку.

Токены в журнале DSP уже вырезаны при записи (`dsp.client._redact`); здесь ничего не
раскрывается сверх того, что лежит в журнале.
"""
import json
import re
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

CR_REF = re.compile(r"^cr(\d+)$")
MAX_BODY = 4000      # тело запроса/ответа в ленте — обрезаем: экран, а не архив


def _full(v) -> Optional[str]:
    if v is None:
        return None
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, indent=2)


def as_text(system: str, rows: list) -> str:
    """Скачиваемый лог (владелец 01.10.2026): по порядку, старые сверху — «1. вызвали
    такой запрос с таким телом, 2. …», как просит поддержка DSP."""
    title = {'dsp': 'DSP', 'weborama': 'Weborama', 'edo': 'Диадок'}.get(system, system)
    out = [f"Лог обмена с {title}: {len(rows)} записей, старые сверху. Время UTC."]
    for n, r in enumerate(reversed(rows), 1):
        ts = r["ts"].strftime("%d.%m.%Y %H:%M:%S") if r.get("ts") else "—"
        head = [f"{n}. {ts}", r.get("method") or "—", "успех" if r.get("ok") else "ОШИБКА"]
        head += [f"{k} {r[k]}" for k in ("deal", "publisher", "creative", "ref", "hash") if r.get(k)]
        out.append("\n===== " + " · ".join(str(x) for x in head))
        if r.get("error"):
            out.append("Ошибка: " + str(r["error"]))
        out.append("Запрос:\n" + (r.get("request") or "—"))
        if system in ("dsp", "edo"):
            out.append("Ответ:\n" + (r.get("response") or "—"))
    return "\n".join(out) + "\n"


def _short(v) -> Optional[str]:
    if v is None:
        return None
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return s if len(s) <= MAX_BODY else s[:MAX_BODY] + " …"


def _params(req) -> dict:
    if isinstance(req, str):
        try:
            req = json.loads(req)
        except ValueError:
            return {}
    return (req or {}).get("params") or {} if isinstance(req, dict) else {}


def _creatives(db: Session, ids=(), hashes=()) -> dict:
    """{('id', n) | ('hash', h): {deal, publisher, creative}} одним запросом."""
    if not ids and not hashes:
        return {}
    rows = db.execute(text("""
        SELECT cr.id, upper(coalesce(cr.ms_creative_xxhash, '')) AS h, cr.ms_title AS title, cr.creative_no,
               d.id AS deal_id, d.code, pub.name AS publisher
          FROM ad_campaign_creative cr
          JOIN ad_campaign a ON a.id = cr.campaign_id
          JOIN sales_deals d ON d.id = a.deal_id
          LEFT JOIN ad_campaign_placement pl ON pl.id = cr.placement_id
          LEFT JOIN sales_publishers pub ON pub.id = pl.publisher_id
         WHERE cr.id = ANY(:ids) OR upper(coalesce(cr.ms_creative_xxhash, '')) = ANY(:hs)
    """), {"ids": list(ids) or [0], "hs": [h.upper() for h in hashes] or [""]}).mappings().all()
    out = {}
    for r in rows:
        v = {"deal_id": r["deal_id"], "deal": r["code"], "publisher": r["publisher"],
             "creative": r["title"] or f"креатив №{r['creative_no']}"}
        out[("id", r["id"])] = v
        if r["h"]:
            out[("hash", r["h"])] = v
    return out


def _campaigns(db: Session, ids=(), hashes=()) -> dict:
    if not ids and not hashes:
        return {}
    rows = db.execute(text("""
        SELECT a.id, upper(coalesce(a.ms_campaign_xxhash, '')) AS h, d.id AS deal_id, d.code
          FROM ad_campaign a JOIN sales_deals d ON d.id = a.deal_id
         WHERE a.id = ANY(:ids) OR upper(coalesce(a.ms_campaign_xxhash, '')) = ANY(:hs)
    """), {"ids": list(ids) or [0], "hs": [h.upper() for h in hashes] or [""]}).mappings().all()
    out = {}
    for r in rows:
        v = {"deal_id": r["deal_id"], "deal": r["code"], "publisher": None, "creative": None}
        out[("id", r["id"])] = v
        if r["h"]:
            out[("hash", r["h"])] = v
    return out


def _resolve(r, crs: dict, camps: dict) -> dict:
    """Запись журнала DSP → {deal, publisher, creative}: по `cr<id>`, по хешу креатива или
    кампании в запросе, по номеру РК. Не нашли — пусто, а не ошибка: в журнале есть и
    вызовы без нашей сделки (демо, тесты)."""
    ref = (r["local_ref"] or "").strip()
    p = _params(r["request"])
    m = CR_REF.match(ref)
    hit = crs.get(("id", int(m.group(1)))) if m else None
    for h in (p.get("xxhash"), r["ms_xxhash"]):
        if not hit and isinstance(h, str) and h.strip():
            hit = crs.get(("hash", h.strip().upper())) or camps.get(("hash", h.strip().upper()))
    if not hit and ref.isdigit():
        hit = camps.get(("id", int(ref)))
    if not hit and isinstance(p.get("campaign_xxhash"), str):
        hit = camps.get(("hash", p["campaign_xxhash"].strip().upper()))
    return hit or {}


def dsp_rows(db: Session, limit: Optional[int] = 200, only_errors: bool = False,
             deal: Optional[str] = None, engine=None, prod_only: bool = True,
             full: bool = False) -> list:
    """Лента DSP, новые сверху. `deal` — код сделки (фильтр после сведения: журнал
    сделок не знает). `limit=None` — все строки; `full` — тела целиком (скачивание)."""
    from app.dsp import journal
    from app.dsp.client import PROD
    rows = journal.rows(None if limit is None else limit * (5 if deal else 1),
                        contour=PROD if prod_only else None, only_errors=only_errors,
                        engine=engine)

    cr_ids, camp_ids, hashes = set(), set(), set()
    for r in rows:
        ref = (r["local_ref"] or "").strip()
        m = CR_REF.match(ref)
        if m:
            cr_ids.add(int(m.group(1)))
        elif ref.isdigit():
            camp_ids.add(int(ref))
        p = _params(r["request"])
        for h in (r["ms_xxhash"], p.get("xxhash"), p.get("campaign_xxhash")):
            if isinstance(h, str) and h.strip():
                hashes.add(h.strip())
    body = _full if full else _short
    crs = _creatives(db, cr_ids, hashes)
    camps = _campaigns(db, camp_ids, hashes)

    out = []
    for r in rows:
        ref = (r["local_ref"] or "").strip()
        hit = _resolve(r, crs, camps)
        if deal and (hit.get("deal") or "").upper() != deal.upper():
            continue
        out.append({"id": r["id"], "ts": r["ts"], "method": r["method"],
                    "entity": r["entity_type"], "ref": ref or r["ms_xxhash"],
                    "hash": r["ms_xxhash"], "ok": r["ok"], "error": r["error"],
                    "contour": r["contour"], "deal_id": hit.get("deal_id"),
                    "deal": hit.get("deal"), "publisher": hit.get("publisher"),
                    "creative": hit.get("creative"),
                    "request": body(r["request"]), "response": body(r["response"])})
        if limit is not None and len(out) >= limit:
            break
    return out


def wr_rows(db: Session, limit: Optional[int] = 200, only_errors: bool = False,
            deal: Optional[str] = None, full: bool = False) -> list:
    """Лента Weborama, новые сверху. Успех — завершена и без ошибки; «без ответа» —
    вызов ушёл, ответа нет (`finished_at` пуст): такие показываем как ошибку."""
    rows = db.execute(text(f"""
        SELECT w.id, w.started_at AS ts, w.finished_at, w.kind, w.method, w.local_id, w.wcm_id,
               w.http_status, w.error, w.request,
               coalesce(dp.id, dc.id, dl.id) AS deal_id,
               coalesce(dp.code, dc.code, dl.code) AS deal,
               pub.name AS publisher
          FROM weborama_submissions w
          LEFT JOIN sales_deals dp ON w.kind = 'project' AND dp.id = w.local_id
          LEFT JOIN ad_campaign ac ON w.kind = 'campaign' AND ac.id = w.local_id
          LEFT JOIN sales_deals dc ON dc.id = ac.deal_id
          LEFT JOIN ad_campaign_placement pl ON w.kind IN ('insertion', 'tag') AND pl.id = w.local_id
          LEFT JOIN ad_campaign ap ON ap.id = pl.campaign_id
          LEFT JOIN sales_deals dl ON dl.id = ap.deal_id
          LEFT JOIN sales_publishers pub ON pub.id = pl.publisher_id
         WHERE (:deal = '' OR upper(coalesce(dp.code, dc.code, dl.code)) = upper(:deal))
           {"AND (w.error IS NOT NULL OR w.finished_at IS NULL)" if only_errors else ""}
         ORDER BY w.id DESC LIMIT :n
    """), {"n": limit, "deal": deal or ""}).mappings().all()
    return [{"id": r["id"], "ts": r["ts"], "method": r["method"], "entity": r["kind"],
             "ref": r["local_id"], "hash": r["wcm_id"],
             "ok": bool(r["finished_at"]) and not r["error"],
             "error": r["error"] or (None if r["finished_at"] else "вызов ушёл, ответа нет"),
             "http_status": r["http_status"], "deal_id": r["deal_id"], "deal": r["deal"],
             "publisher": r["publisher"], "creative": None,
             "request": (_full if full else _short)(r["request"]), "response": None} for r in rows]


def edo_rows(db: Session, limit: Optional[int] = 200, only_errors: bool = False,
             deal: Optional[str] = None, full: bool = False) -> list:
    """Лента Диадока: сообщения, события синхронизации и заявки. Новые сверху, как DSP/Weborama.

    В `request` — то, что мы отправили/получили (payload события или meta сообщения); тела
    ограничены `_short`, при скачивании — целиком. Сделка подтягивается по `master_deal_id`.
    """
    n = 100000 if limit is None else max(int(limit) * 3, 100)
    who = (deal or "").strip().upper()
    body = _full if full else _short
    out = []

    # Сырой HTTP-обмен с Диадоком (09.12.2026): каждый запрос, включая 4xx/5xx и сетевые сбои.
    # Если таблицы ещё нет (до миграции) или записей нет — падаем в старую бизнес-ленту ниже.
    try:
        api = db.execute(text("""
            SELECT l.id, l.at AS ts, l.method, l.path, l.status, l.ok, l.duration_ms, l.message_id,
                   coalesce(l.deal_code, m.code) AS deal, l.request, l.response, l.error
              FROM edo_api_log l
              LEFT JOIN edo_messages em ON em.message_id = l.message_id
              LEFT JOIN master_deals m ON m.id = em.master_deal_id
             WHERE (:deal = '' OR upper(coalesce(l.deal_code, m.code)) = :deal)
               AND (:only_errors = false OR l.ok = false)
             ORDER BY l.id DESC LIMIT :n
        """), {"deal": who, "only_errors": only_errors, "n": n}).mappings().all()
        if api:
            return [{"id": f"api-{r['id']}", "ts": r["ts"], "method": r["method"], "entity": r["path"],
                     "ref": r["message_id"], "hash": None, "ok": bool(r["ok"]),
                     "error": r["error"], "http_status": r["status"],
                     "deal_id": None, "deal": r["deal"], "publisher": r["path"],
                     "creative": r["message_id"], "duration_ms": r["duration_ms"],
                     "request": body(r["request"]), "response": body(r["response"])} for r in api]
    except Exception:  # noqa: BLE001 — до миграции таблицы нет; журнал не должен ронять экран
        pass

    msgs = db.execute(text("""
        SELECT em.id, coalesce(em.sent_at, em.created_at) AS ts, em.kind, em.message_id, em.state,
               em.meta, m.code AS deal, m.id AS deal_id, em.master_deal_id
          FROM edo_messages em JOIN master_deals m ON m.id = em.master_deal_id
         WHERE (:deal = '' OR upper(m.code) = :deal)
         ORDER BY em.id DESC LIMIT :n
    """), {"deal": who, "n": n}).mappings().all()
    for r in msgs:
        ok = r["state"] != "удалён"
        err = (r["meta"] or {}).get("error") if isinstance(r["meta"], dict) else None
        out.append({"id": f"msg-{r['id']}", "ts": r["ts"], "method": "PostMessage" if r["message_id"] else "Draft",
                    "entity": r["kind"], "ref": r["message_id"] or f"message/{r['id']}",
                    "hash": None, "ok": ok, "error": err, "deal_id": r["deal_id"], "deal": r["deal"],
                    "publisher": None, "creative": None,
                    "request": body(r["meta"] or {"kind": r["kind"], "state": r["state"]}),
                    "response": body({"message_id": r["message_id"], "state": r["state"]})})

    events = db.execute(text("""
        SELECT ee.id, ee.created_at AS ts, ee.event_id, ee.type, ee.message_id, ee.payload,
               m.code AS deal, m.id AS deal_id
          FROM edo_events ee
          LEFT JOIN edo_messages em ON em.message_id = ee.message_id
          LEFT JOIN master_deals m ON m.id = em.master_deal_id
         WHERE (:deal = '' OR upper(m.code) = :deal)
         ORDER BY ee.id DESC LIMIT :n
    """), {"deal": who, "n": n}).mappings().all()
    for r in events:
        payload = r["payload"] or {}
        err = payload.get("error") if isinstance(payload, dict) else None
        out.append({"id": f"evt-{r['id']}", "ts": r["ts"], "method": r["type"], "entity": "событие",
                    "ref": r["event_id"], "hash": None, "ok": err is None, "error": err,
                    "deal_id": r["deal_id"], "deal": r["deal"], "publisher": None, "creative": None,
                    "request": body(payload), "response": body({"message_id": r["message_id"]})})

    reqs = db.execute(text("""
        SELECT er.id, er.created_at AS ts, er.kind, er.state, er.reason, m.code AS deal, m.id AS deal_id
          FROM edo_requests er JOIN master_deals m ON m.id = er.master_deal_id
         WHERE (:deal = '' OR upper(m.code) = :deal)
         ORDER BY er.id DESC LIMIT :n
    """), {"deal": who, "n": n}).mappings().all()
    for r in reqs:
        ok = r["state"] in ("закрыта",)
        out.append({"id": f"req-{r['id']}", "ts": r["ts"], "method": f"заявка:{r['kind']}",
                    "entity": r["state"], "ref": r["id"], "hash": None,
                    "ok": ok, "error": r["reason"] if r["state"] == "не удалась" else None,
                    "deal_id": r["deal_id"], "deal": r["deal"], "publisher": None, "creative": None,
                    "request": body({"kind": r["kind"], "reason": r["reason"]}),
                    "response": body({"state": r["state"]})})

    out.sort(key=lambda x: (x["ts"] is None, x["ts"]), reverse=True)
    if only_errors:
        out = [r for r in out if not r["ok"]]
    return out if limit is None else out[:limit]
