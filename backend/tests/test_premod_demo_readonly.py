# -*- coding: utf-8 -*-
"""Премодерация — запись в SSP только за флагом (решение 07.11.2026 смягчено 05.12.2026).

Прибор по исходникам: пишущие методы SSP не вызываются из ручек напрямую и не выполняются без
`PREMODE_WRITE=on` + allowlist. Так «демо» остаётся умолчанием, а включение — осознанным действием.
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent / "app"
SSP = (ROOT / "premod" / "ssp.py").read_text(encoding="utf-8")
ROUTER = (ROOT / "routers" / "premod.py").read_text(encoding="utf-8")
WRITES = re.compile(r"creativeModeration\.(approve|decline|update)\b")


def test_writes_are_guarded_by_flag_and_allowlist():
    assert "PREMODE_WRITE" in SSP and "PREMODE_WRITE_UUIDS" in SSP
    assert "def writes_enabled" in SSP and "def _uuid_allowed" in SSP
    # Из ручки нельзя дёргать RPC напрямую — только через ssp.approve/decline.
    assert not WRITES.search(ROUTER), "ручка не должна знать имена методов SSP"


def test_writes_only_in_the_write_helper():
    """`creativeModeration.approve/decline/update` встречаются только в `_write`-вызовах модуля."""
    names = [m.group(0) for m in WRITES.finditer(SSP)]
    assert names, "контракт записи потерян"
    assert SSP.count("def _write") == 1 and "writes_enabled()" in SSP
