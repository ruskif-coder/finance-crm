# -*- coding: utf-8 -*-
"""Разово проставить `report_daily_coef.mp_freq` — частоту МП на дату (07.12.2026).

Зачем. Колонка добавлена миграцией `2026-12-07_report_coef_mp_freq.sql`, но у строк, посчитанных
раньше, она пустая — а значит потолок недели и уники остатка у них по-прежнему берут ТЕКУЩУЮ частоту
МП и могут сдвинуться при правке плана. Скрипт фиксирует им сегодняшнюю частоту их сделки: после
этого отчёт за прошлое не двигается.

Честная оговорка: частоты «на тот день» у нас нет (в старых строках её не хранили), поэтому берётся
частота последнего медиаплана сделки на сегодня. Это ОДНОРАЗОВОЕ приведение, а не пересчёт задним
числом: числа охвата не меняются, меняется только источник частоты для будущих сборок.

    python -m app.scripts...  нет: python scripts/2026-12-07_report_coef_mp_freq_backfill.py --dry-run
"""
import argparse
import sys

sys.path.insert(0, "/app")

import app.model_registry  # noqa: F401
from sqlalchemy import text

from app.ad.build import deal_plan
from app.database import SessionLocal


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="только показать, что изменится")
    args = ap.parse_args()

    db = SessionLocal()
    try:
        deals = db.execute(text("""
            SELECT c.deal_id, count(*) AS rows, count(cr.id) AS creatives
              FROM ad_campaign_creative cr
              JOIN ad_campaign_placement p ON p.id = cr.placement_id
              JOIN ad_campaign c ON c.id = p.campaign_id
             GROUP BY 1 ORDER BY 1""")).all()
        total = filled = skipped = 0
        for deal_id, _rows, _cr in deals:
            freq = float(deal_plan(db, deal_id)["freq"] or 0)
            if not freq:
                skipped += 1
                continue
            sql = text("""
                UPDATE report_daily_coef c SET mp_freq = :f
                 WHERE c.mp_freq IS NULL
                   AND c.creative_id IN (SELECT cr.id FROM ad_campaign_creative cr
                                           JOIN ad_campaign_placement p ON p.id = cr.placement_id
                                          WHERE p.campaign_id IN (SELECT id FROM ad_campaign WHERE deal_id = :d))""")
            if args.dry_run:
                n = db.execute(text("""
                    SELECT count(*) FROM report_daily_coef c
                     WHERE c.mp_freq IS NULL
                       AND c.creative_id IN (SELECT cr.id FROM ad_campaign_creative cr
                                               JOIN ad_campaign_placement p ON p.id = cr.placement_id
                                              WHERE p.campaign_id IN (SELECT id FROM ad_campaign WHERE deal_id = :d))"""),
                               {"d": deal_id}).scalar()
            else:
                n = db.execute(sql, {"f": freq, "d": deal_id}).rowcount
            total += int(n or 0)
            filled += 1
            print(f"  сделка {deal_id}: частота МП {freq} — {'будет' if args.dry_run else ''} проставлено {n} строк")
        if not args.dry_run:
            db.commit()
        print(f"итого строк: {total} | сделок с частотой: {filled} | без частоты в МП: {skipped}"
              f" | режим: {'dry-run' if args.dry_run else 'применено'}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
