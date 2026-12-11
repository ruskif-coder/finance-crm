# -*- coding: utf-8 -*-
"""Разовая сверка очереди ЭДО: убрать заявки, которых уже нет в живом контуре.

По умолчанию — сухой прогон. `--apply` только с явного слова владельца.

Правила:
  · `отправить` на удалённом сообщении → закрыть;
  · `отправить` на отправленном сообщении → закрыть (она уже не «требует подписи»);
  · `аннулировать`, у которого аннулирование отменено/подтверждено/потеряно → закрыть;
  · активное аннулирование и черновик, который реально ждёт подписи, не трогаем.

    python -m scripts.edo_requests_reconcile
    python -m scripts.edo_requests_reconcile --apply
"""
import argparse
import sys
from collections import Counter

sys.path.insert(0, "/app")

import app.model_registry  # noqa: F401
from app.database import SessionLocal
from app.edo import annulment as AN
from app.edo import state as S
from app.edo.models import EdoAnnulment, EdoMessage, EdoRequest
from app.master_deal.models import MasterDeal


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    db = SessionLocal()
    counts = Counter()
    actions = []
    try:
        rows = (db.query(EdoRequest)
                .filter(EdoRequest.state.in_(AN.ACTIVE_REQUEST_STATES)).all())
        for req in rows:
            msg = db.get(EdoMessage, req.message_id) if req.message_id else None
            keep = False
            why = ""
            if req.kind == S.REQUEST_ANNUL:
                ann = db.get(EdoAnnulment, req.annulment_id) if req.annulment_id else None
                if ann is None or ann.state not in AN.PENDING:
                    why, keep = "аннулирование не активно", False
                else:
                    keep = True
            elif msg is None:
                why, keep = "нет сообщения", False
            elif msg.state == S.MESSAGE_DELETED:
                why, keep = "сообщение удалено", False
            elif msg.state == S.MESSAGE_SENT:
                why, keep = "сообщение отправлено", False
            else:
                keep = True
            if keep:
                counts["keep"] += 1
                continue
            counts[why] += 1
            actions.append((req.id, req.kind, req.master_deal_id, why))
            if args.apply:
                if req.kind == S.REQUEST_ANNUL and req.annulment_id:
                    m = db.get(MasterDeal, req.master_deal_id)
                    if m is not None:
                        try:
                            AN.cancel(db, m, req.annulment_id, None)
                        except ValueError:
                            req.state = S.REQUEST_CANCELLED
                            req.closed_at, req.closed_by = AN._now(), None
                else:
                    req.state = S.REQUEST_CLOSED
                    req.closed_at, req.closed_by = AN._now(), None
        print("Сухой прогон" if not args.apply else "Применяю")
        for rid, kind, mid, why in actions:
            print(f"  id={rid} {kind} пакет={mid}: {why}")
        print(dict(counts))
        if args.apply:
            db.commit()
            print("готово")
        else:
            db.rollback()
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
