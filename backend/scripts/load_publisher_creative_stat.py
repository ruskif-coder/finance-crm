# -*- coding: utf-8 -*-
"""Суточный отчёт площадки по креативам (xlsx) → `ad_creative_stat`.

Формат файла — как присылает Купер (`Отчет купер ноябрь.xlsx`): колонки
«День | Название кампании | Показы | Переходы | Уникальные показы», строка = креатив × день.
Название кампании — это `ad_campaign_creative.ms_title` (`<код сделки>-<код площадки>-cr<№>`),
поэтому кампании и площадки в скрипте не зашиты: он сам находит креатив по имени.

Что делает: upsert по `(creative_id, date, source)`. Повторный запуск того же файла не удваивает,
исправленный файл перезаписывает числа.

Отчёт по РК читает эту таблицу как «показы площадки» и ЗАМЕНЯЕТ ими сырьё DSP за тот же
креатив × день (см. `app/ad/rk_analysis.creative_days_of`).

Запуск (в контейнере, из /app):
    python -m scripts.load_publisher_creative_stat /tmp/Отчет_купер_ноябрь.xlsx --dry-run
    python -m scripts.load_publisher_creative_stat /tmp/Отчет_купер_ноябрь.xlsx
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
from collections import defaultdict

from sqlalchemy import text

from app.database import SessionLocal

# Заголовки файла — как есть у Купера; регистр и «ё» не важны.
COLS = {
    "day": ("день", "дата"),
    "name": ("название кампании", "кампания", "креатив"),
    "shows": ("показы",),
    "clicks": ("переходы", "клики"),
    "uniques": ("уникальные показы", "уники"),
}


def _norm(v) -> str:
    return str(v or "").strip().lower().replace("ё", "е")


# Имя в отчёте может нести хвост «номер креатива_инициалы» (`94U2FB-GSR-cr5-01_DG`), которого в
# `ms_title` нет: ДС хранит `СДЕЛКА-ПЛОЩАДКА-crN` (07.12.2026, отчёт Бондюэля пришёл с хвостами).
TITLE_RE = re.compile(r"^\s*([A-Za-z0-9]{4,8}-[A-Za-z0-9]{2,4}-cr\d+)", re.I)


def title_of(name: str) -> str:
    m = TITLE_RE.match(str(name or ""))
    return m.group(1) if m else str(name or "").strip()


def parse(path: str) -> list[dict]:
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    head = [_norm(c) for c in rows[0]]
    idx = {}
    for key, names in COLS.items():
        for i, h in enumerate(head):
            if h in names:
                idx[key] = i
                break
        if key not in idx:
            raise SystemExit(f"в файле нет колонки {names[0]!r}; заголовки: {rows[0]}")
    out = []
    for r in rows[1:]:
        if not r or r[idx["day"]] in (None, ""):
            continue
        day = r[idx["day"]]
        day = day.date() if isinstance(day, dt.datetime) else dt.date.fromisoformat(str(day)[:10])
        name = str(r[idx["name"]] or "").strip()
        if not name:
            continue
        out.append({"date": day, "ms_title": title_of(name),
                    "shows": int(r[idx["shows"]] or 0),
                    "clicks": int(r[idx["clicks"]] or 0),
                    "uniques": None if idx.get("uniques") is None else r[idx["uniques"]]})
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Отчёт площадки по креативам → ad_creative_stat")
    ap.add_argument("path", help="xlsx с колонками День / Название кампании / Показы / Переходы / Уникальные показы")
    ap.add_argument("--source", default="manual", help="источник (умолчание manual — отчёт площадки)")
    ap.add_argument("--dry-run", action="store_true", help="только показать, что легло бы")
    a = ap.parse_args()

    rows = parse(a.path)
    db = SessionLocal()
    try:
        names = {r["ms_title"] for r in rows}
        found = dict(db.execute(text("""
            SELECT cr.ms_title, cr.id FROM ad_campaign_creative cr
             WHERE cr.ms_title = ANY(:n)"""), {"n": list(names)}).all())
        missed = sorted(names - set(found))

        agg = defaultdict(lambda: [0, 0])
        for r in rows:
            cid = found.get(r["ms_title"])
            if cid is None:
                continue
            agg[(cid, r["date"])][0] += r["shows"]
            agg[(cid, r["date"])][1] += r["clicks"]

        print(f"строк в файле: {len(rows)} | креативов найдено: {len(found)} из {len(names)}"
              f" | пар креатив × день: {len(agg)}")
        if missed:
            print("НЕ найдены по ms_title (строки пропущены):", ", ".join(missed))
        if a.dry_run:
            for (cid, day), (sh, cl) in sorted(agg.items())[:10]:
                print(f"  {day}  creative {cid}  показы {sh}  клики {cl}")
            print("dry-run: в базу не писал")
            return

        written = 0
        for r in rows:
            cid = found.get(r["ms_title"])
            if cid is None:
                continue
            db.execute(text("""
                INSERT INTO ad_creative_stat (creative_id, date, source, shows, clicks, uniques, imported_at)
                VALUES (:c, :d, :s, :sh, :cl, :u, now())
                ON CONFLICT (creative_id, date, source) DO UPDATE SET
                    shows = EXCLUDED.shows, clicks = EXCLUDED.clicks,
                    uniques = EXCLUDED.uniques, imported_at = now()"""),
                {"c": cid, "d": r["date"], "s": a.source, "sh": r["shows"], "cl": r["clicks"],
                 "u": r["uniques"]})
            written += 1
        db.commit()
        print(f"записано строк: {written} (источник {a.source})")
    finally:
        db.close()


if __name__ == "__main__":
    main()
