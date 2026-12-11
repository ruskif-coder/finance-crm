# -*- coding: utf-8 -*-
"""Правка ДС 117/118: литеральный бренд в унаследованном тексте → плейсхолдер (11.12.2026).

В пункте 1 и в основании закрывающих у этих ДС стоит «Септолете Тотал» буквами: правку делали
на ДС другого бренда, и она уехала в соседний документ. Меняем литерал на `{бренд_название}` —
подстановка берёт бренд самой сделки, и текст становится пригодным для наследования.

    python -m scripts.fix_annex_brand_literal           # сухой прогон
    python -m scripts.fix_annex_brand_literal --apply
"""
import argparse
import sys

sys.path.insert(0, "/app")

import app.model_registry  # noqa: F401
from app.annex_tpl import assemble as AS
from app.database import SessionLocal
from app.sales.models import SalesAnnex

LITERAL = "Септолете Тотал"
PLACEHOLDER = "{бренд_название}"


def render(edit_text: str, values: dict) -> str:
    parts = AS._parts(edit_text, values)
    return "".join(p.get("t", "") for p in parts)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    db = SessionLocal()
    try:
        for aid in (117, 118):
            annex = db.get(SalesAnnex, aid)
            if annex is None:
                print(f"ДС {aid}: нет")
                continue
            blocks = dict(annex.blocks or {})
            edits = dict(blocks.get("edits") or {})
            values = dict(blocks.get("values") or {})
            changed = {}
            for key in ("p1", "closing_basis"):
                txt = edits.get(key)
                if isinstance(txt, str) and LITERAL in txt:
                    changed[key] = txt.replace(LITERAL, PLACEHOLDER)
            print(f"--- ДС {aid} ({annex.number}), бренд = {values.get('бренд')!r}")
            if not changed:
                print("    литерала нет — нечего менять")
                continue
            for key, new in changed.items():
                print(f"    {key}: станет {render(new, values)[:110]!r}")
            if a.apply:
                edits.update(changed)
                blocks["edits"] = edits
                annex.blocks = blocks
                db.add(annex)
                db.flush()
        if a.apply:
            db.commit()
            print("\nзаписано. проверка после записи:")
            for aid in (117, 118):
                annex = db.get(SalesAnnex, aid)
                db.refresh(annex)
                edits = (annex.blocks or {}).get("edits") or {}
                values = (annex.blocks or {}).get("values") or {}
                for key in ("p1", "closing_basis"):
                    if isinstance(edits.get(key), str):
                        print(f"  ДС {aid} · {key}: {render(edits[key], values)[:120]!r}")
        else:
            print("\nсухой прогон, база не тронута")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
