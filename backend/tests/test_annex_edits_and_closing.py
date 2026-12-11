# -*- coding: utf-8 -*-
"""ДС: быстрая правка блоков зоны аккаунта и основание для закрывающих документов (14.10.2026).

Сборка проверяется на подставленных строках плана; ручка правки — на настоящем черновике, который убирается по id после теста
(и строки журнала тоже — по id, а не по окну времени).
"""
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import func, text

import app.model_registry  # noqa: F401
from app.annex_tpl import assemble as AS
from app.annex_tpl.assemble import CLOSING_KEY, validate_edit
from app.database import SessionLocal
from app.routers import annexes as A
from app.sales.models import SalesAnnex
from tests.test_annex_tpl_document import SAMPLE, _contract, _version, stub_plan  # noqa: F401  (stub_plan — фикстура)


@pytest.fixture
def db():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.rollback()
        s.close()


def _assemble(db, edits=None, blocks=None, kind=None):
    return AS.assemble(db, _contract(db), _version(blocks), period_from=date(2026, 11, 1), period_to=date(2026, 11, 30),
                       deal_ids=[1, 2], no=7, edits=edits, kind=kind)


def test_edit_of_an_account_block_is_applied_and_keeps_the_substitutions_live(db, stub_plan):  # noqa: F811
    m = _assemble(db, edits={"p1": "Услуги для бренда {бренд}: правка аккаунта."})
    p1 = next(b for b in m["blocks"] if b["id"] == "p1")
    assert p1["edited"] is True and p1["text"].endswith("правка аккаунта.") and "{" not in p1["text"]
    assert p1["source_text"] == "Услуги для бренда {бренд}: правка аккаунта."        # в редактор уходит текст с подстановками
    assert p1["template_text"] != p1["source_text"]
    assert m["edits"] == {"p1": "Услуги для бренда {бренд}: правка аккаунта."}


def test_edit_of_a_lawyer_block_is_ignored_by_assembly(db, stub_plan):  # noqa: F811
    """Блок после таблицы МП аккаунт не правит: даже если правка попала в хранилище, сборка её не применяет."""
    m = _assemble(db, edits={"p11": "Подмена стоимости."})
    cost = next(b for b in m["blocks"] if b["id"] == "p11")
    assert cost["edited"] is False and "Подмена" not in cost["text"]


def test_closing_basis_follows_the_owners_sample(db, stub_plan, monkeypatch):  # noqa: F811
    monkeypatch.setattr(AS, "_brands_only", lambda db, ids: "Магне В6")
    m = _assemble(db)
    cb = m["closing_basis"]
    # в заглушке плана есть и размещение, и допы — основание смешанного ДС (владелец 21.10.2026)
    assert cb["edited"] is False and cb["template"] == AS.closing_template_for([{"kind": "base"}, {"kind": "extra"}])
    assert cb["text"].startswith("Размещение рекламных материалов и оказание дополнительных услуг (")
    # Слово в основании — ТО ЖЕ, что в заголовке документа (владелец 31.10.2026: «синхронизировать
    # надо»). В образце 14.10 они расходились: заголовок «Приложение № 68», основание «согласно
    # Доп.соглашению», — это был дефект, а не правило. Проверяем оба положения тумблера.
    # С 02.11.2026 тег номера печатает знак (владелец: «нужно “№24”»): образец 14.10 был без «№».
    assert "бренда «Магне В6», в сети SIMB-AD, согласно Приложению №7 от " in cb["text"]
    assert m["number"] == "Приложение № 7"
    ds = _assemble(db, kind="дс")
    assert "в сети SIMB-AD, согласно Дополнительному соглашению №7 от " in ds["closing_basis"]["text"]
    assert ds["number"] == "Дополнительное соглашение № 7", "в документе — полная форма, не «ДС»"
    assert cb["text"].endswith("г., с 01.11.2026 по 30.11.2026г.")
    assert m["values"]["сеть"] == "SIMB-AD" and len(m["values"]["дата_дс_кратко"]) == 8          # ДД.ММ.ГГ
    mine = _assemble(db, edits={CLOSING_KEY: "Услуги по {бренд_название}, ДС {номер_дс}."})["closing_basis"]
    assert mine["edited"] is True and mine["text"].startswith("Услуги по Магне В6, ДС №7")


def test_validate_edit_rules():
    blocks = SAMPLE
    assert validate_edit(blocks, "p1", "Нормальный текст {бренд}.") is None
    assert "только юрист" in validate_edit(blocks, "p11", "Текст стоимости.")
    assert "Нет такого" in validate_edit(blocks, "нет", "Текст пункта.")
    assert "Неизвестная подстановка" in validate_edit(blocks, "p1", "Текст {что_это}.")
    assert "пустым" in validate_edit(blocks, "p1", "  ")
    assert validate_edit(blocks, CLOSING_KEY, "Основание {номер_дс}.") is None            # основание — любому с правом на приложения


# ── ручка правки на настоящем черновике ───────────────────────────────────────────────────────

@pytest.fixture
def draft_env():
    s = SessionLocal()
    high_a = s.query(func.max(SalesAnnex.id)).scalar() or 0
    high_l = s.execute(text("select coalesce(max(id), 0) from audit_log")).scalar()
    s.close()
    yield
    s = SessionLocal()
    s.execute(text("delete from sales_deal_annex_allocation where annex_id > :a"), {"a": high_a})
    s.execute(text("delete from sales_annexes where id > :a"), {"a": high_a})
    s.execute(text("delete from audit_log where id > :l"), {"l": high_l})
    s.commit()
    s.close()


def test_edit_endpoint_on_a_draft_stores_edits_and_refuses_the_lawyer_zone(draft_env):
    db = SessionLocal()
    try:
        c = _contract(db)
        actor = SimpleNamespace(id=None, name="тест", role=SimpleNamespace(key="admin", is_master=True))
        d = A.create_annex(A.AnnexIn(contract_id=c.id, period_from=date(2026, 6, 1), period_to=date(2026, 6, 30), total_amount=1000), db, actor)
        out = A.edit_block(d["id"], A.EditIn(key="p1", text="Правка {бренд} аккаунтом."), db, actor)
        assert out["edits"] == {"p1": "Правка {бренд} аккаунтом."}
        assert db.query(SalesAnnex).get(d["id"]).blocks == {"edits": {"p1": "Правка {бренд} аккаунтом."}}
        with pytest.raises(HTTPException) as e:
            A.edit_block(d["id"], A.EditIn(key="p11", text="Подмена стоимости."), db, actor)
        assert e.value.status_code == 400 and "юрист" in e.value.detail
        back = A.edit_block(d["id"], A.EditIn(key="p1", text=None), db, actor)           # вернуть по шаблону
        assert back["edits"] == {} and db.query(SalesAnnex).get(d["id"]).blocks is None
    finally:
        db.close()


def test_a_document_frozen_before_the_closing_basis_existed_is_upgraded_for_the_screen(db, stub_plan, monkeypatch):  # noqa: F811
    """Экран падал на замороженном документе без `closing_basis` (приложение 766 пересоздали до появления блока, 14.10.2026)."""
    from app.annex_tpl import document as D
    monkeypatch.setattr(AS, "_brands_only", lambda db, ids: "Магне В6")
    old = {"blocks": [{"id": "p1", "text": "Замороженный текст."}], "values": {"бренд": "Старый"}, "amount": 1.0}
    annex = SimpleNamespace(blocks=old, no=3, date=date(2026, 10, 31), template_version_id=None, period_from=date(2026, 11, 1),
                            period_to=date(2026, 11, 30), total_amount=1000.0)
    up = D.upgrade_frozen(db, annex, _contract(db), [1, 2])
    assert up["blocks"][0]["text"] == "Замороженный текст." and up["values"]["бренд"] == "Старый"      # замороженное не тронуто
    assert "бренда «Магне В6»" in up["closing_basis"]["text"] and up["edits"] == {}
    assert "closing_basis" not in old                                                           # исходный документ не изменён на месте


def test_old_frozen_blocks_get_source_text_so_the_editor_is_not_empty(db, stub_plan):  # noqa: F811
    """Окно правки пункта открывалось пустым у документа, замороженного до появления `source_text` (скриншот владельца 14.10.2026)."""
    from app.annex_tpl import document as D
    old = {"blocks": [{"id": "pre", "sys": "pre"}, {"id": "p1", "title": "Предмет", "zone": "acc", "template_text": "Текст {бренд}.", "text": "Текст Икс."},
                      {"id": "mp", "sys": "table"}, {"id": "p11", "title": "Стоимость", "zone": "law", "template_text": "Деньги.", "text": "Деньги."}],
           "values": {}, "edits": {"p1": "Правка {бренд}."}, "closing_basis": {}}
    annex = SimpleNamespace(blocks=old, no=3, date=date(2026, 10, 31), template_version_id=None, period_from=date(2026, 11, 1),
                            period_to=date(2026, 11, 30), total_amount=1000.0)
    up = D.upgrade_frozen(db, annex, _contract(db), [1, 2])
    p1 = next(b for b in up["blocks"] if b["id"] == "p1")
    law = next(b for b in up["blocks"] if b["id"] == "p11")
    assert p1["source_text"] == "Правка {бренд}." and p1["edited"] is True          # правка аккаунта — в редактор с подстановками
    assert law["source_text"] == "Деньги." and law["edited"] is False
    assert all("source_text" not in b for b in old["blocks"])                        # исходный документ не изменён на месте


# ── пункт 1 и основание по умолчанию — из прошлого ДС договора ─────────────────────────────────

def _annex_row(db, contract, number, edits):
    row = SalesAnnex(contract_id=contract.id, number=number, period_from=date(2026, 6, 1), period_to=date(2026, 6, 30),
                     blocks={"edits": edits} if edits is not None else None)
    db.add(row)
    db.flush()
    return row


def test_previous_annex_edit_becomes_the_default_and_reset_stops_it(db):
    from app.annex_tpl import document as D
    c = _contract(db)
    _annex_row(db, c, "Приложение № 1", {"p1": "Текст из первого ДС {бренд}.", "closing_basis": "Основание из первого."})
    _annex_row(db, c, "Приложение № 2", {"p1": "Свежий текст из второго ДС."})
    third = _annex_row(db, c, None, None)
    prev = D.previous_defaults(db, third, c)
    assert prev["p1"] == {"text": "Свежий текст из второго ДС.", "from": "Приложение № 2"}          # самая свежая правка ключа
    assert prev["closing_basis"]["from"] == "Приложение № 1"                                        # цепочка: ключ берётся там, где он есть
    _annex_row(db, c, "Приложение № 3", {"p1": None})                                                # явный сброс «по шаблону»
    fourth = _annex_row(db, c, None, None)
    assert "p1" not in D.previous_defaults(db, fourth, c) and "closing_basis" in D.previous_defaults(db, fourth, c)


def test_assembly_applies_inherited_text_by_template_block_id_and_marks_it(db, stub_plan):  # noqa: F811
    defaults = {"p1": {"text": "Унаследованный пункт для {бренд}.", "from": "Приложение № 2"},
                "p11": {"text": "Подмена стоимости.", "from": "Приложение № 2"},                  # юридический блок — привязка не применяется
                "нет_такого": {"text": "Пункта нет в шаблоне.", "from": "Приложение № 2"},
                "closing_basis": {"text": "Основание из прошлого ДС {номер_дс}.", "from": "Приложение № 2"}}
    m = AS.assemble(db, _contract(db), _version(), period_from=date(2026, 11, 1), period_to=date(2026, 11, 30), deal_ids=[1, 2], no=7, defaults=defaults)
    p1 = next(b for b in m["blocks"] if b["id"] == "p1")
    assert p1["edited"] is False and p1["inherited_from"] == "Приложение № 2" and p1["text"].startswith("Унаследованный пункт для ")
    cost = next(b for b in m["blocks"] if b["id"] == "p11")
    assert cost["inherited_from"] is None and "Подмена" not in cost["text"]
    assert m["closing_basis"]["inherited_from"] == "Приложение № 2" and m["closing_basis"]["text"] == "Основание из прошлого ДС №7."
    assert m["edits"] == {"p1": "Унаследованный пункт для {бренд}.", "closing_basis": "Основание из прошлого ДС {номер_дс}."}   # эффективные — их заморозит подтверждение
    own = AS.assemble(db, _contract(db), _version(), period_from=date(2026, 11, 1), period_to=date(2026, 11, 30), deal_ids=[1, 2], no=7,
                      edits={"p1": "Свой текст."}, defaults=defaults)
    assert next(b for b in own["blocks"] if b["id"] == "p1")["text"] == "Свой текст." and next(b for b in own["blocks"] if b["id"] == "p1")["inherited_from"] is None
    reset = AS.assemble(db, _contract(db), _version(), period_from=date(2026, 11, 1), period_to=date(2026, 11, 30), deal_ids=[1, 2], no=7,
                        edits={"p1": None, "closing_basis": None}, defaults=defaults)
    assert next(b for b in reset["blocks"] if b["id"] == "p1")["inherited_from"] is None
    assert reset["closing_basis"]["template"] == AS.closing_template_for([{"kind": "base"}, {"kind": "extra"}])
    assert reset["edits"]["p1"] is None and reset["edits"]["closing_basis"] is None        # сброс замораживается и обрывает цепочку для следующего ДС


# ── период основания — своей УПД, а не документа (25.11.2026, M-0043) ──────────────────────────

def _upd(brand="Teva / Ново-пассит"):
    from types import SimpleNamespace
    return SimpleNamespace(brand=brand, service=None, basis_text=None, master_deal_id=None)


def _row(brand, start, end="2026-10-31", device="WEB"):
    return {"brand": brand, "date_from": start, "date_to": end, "device": device,
            "position": "еФарм", "kind": "base", "amount": 100.0}


def test_basis_period_is_taken_from_its_own_rows_not_the_whole_document(db, stub_plan):  # noqa: F811
    """Сломает: в мультибрендовом ДС каждая УПД получает документный минимум (01.10) вместо своего старта."""
    from app.annex_tpl import document as TD
    m = _assemble(db)
    # документный период в модели — 01.11–30.11; у строки своё начало
    out = TD.upd_closing(m, _upd(), rows=[_row("Teva / Ново-пассит", "2026-10-08")], db=None)
    assert "с 08.10.2026 по 31.10.2026" in out["text"], out["text"]


def test_basis_period_of_a_second_brand_differs_from_the_first(db, stub_plan):  # noqa: F811
    """Две УПД одного ДС — у каждой свой старт: 08.10 у одной, 26.10 у другой."""
    from app.annex_tpl import document as TD
    m = _assemble(db)
    a = TD.upd_closing(m, _upd("Teva / Ново-пассит"), rows=[_row("Teva / Ново-пассит", "2026-10-08")], db=None)["text"]
    b = TD.upd_closing(m, _upd("Teva / Изопринозин"), rows=[_row("Teva / Изопринозин", "2026-10-26")], db=None)["text"]
    assert "с 08.10.2026" in a and "с 26.10.2026" in b and a != b


def test_without_dated_rows_the_document_period_stays(db, stub_plan):  # noqa: F811
    """Доп без дат (или внешний ДС) — периода строки нет, остаётся документный: молча пустым не становится."""
    from app.annex_tpl import document as TD
    m = _assemble(db)
    out = TD.upd_closing(m, _upd(), rows=[{"brand": "Teva / Ново-пассит", "kind": "extra", "amount": 100.0}], db=None)
    assert "с 01.11.2026 по 30.11.2026" in out["text"], out["text"]


def test_edited_text_with_a_literal_date_is_not_rewritten(db, stub_plan):  # noqa: F811
    """Текст, где человек вписал дату буквами, не трогаем: подставлять нечего, правка остаётся как есть."""
    from types import SimpleNamespace
    from app.annex_tpl import document as TD
    m = _assemble(db)
    k = SimpleNamespace(brand="Teva / Ново-пассит", service=None, master_deal_id=None,
                        basis_text="Размещение по бренду «Ново-пассит», период с 05.10.2026 по 31.10.2026, ДС №32.")
    out = TD.upd_closing(m, k, rows=[_row("Teva / Ново-пассит", "2026-10-08")], db=None)
    assert "с 05.10.2026 по 31.10.2026" in out["text"] and "08.10.2026" not in out["text"]


# ── правка другого бренда не наследуется (11.12.2026) ─────────────────────
#
# M-0063 (KRKA / Налгезин) печатал в пункте 1 и в основании закрывающих «Септолете Тотал»:
# правку сделали на ДС соседнего бренда, бренд вписали в текст руками, и наследование
# по договору перенесло её в следующий документ. Теперь наследование сверяет бренд.

class _Q:
    def __init__(self, rows):
        self.rows = rows

    def filter(self, *a, **k):
        return self

    def order_by(self, *a):
        return self

    def limit(self, n):
        return self

    def all(self):
        return self.rows


class _Db:
    def __init__(self, rows):
        self.rows = rows

    def query(self, *a, **k):
        return _Q(self.rows)


def _annex(aid, brand, edits=None):
    return SimpleNamespace(id=aid, number=f"№{aid}", blocks={"values": {"бренд": brand}, "edits": edits or {}})


def test_edits_of_another_brand_are_not_inherited():
    from app.annex_tpl import document as D

    contract = SimpleNamespace(id=1)
    prev = _annex(117, "KRKA / Септолете", {"p1": "бренда: «Септолете Тотал»", "closing_basis": "бренда «Септолете Тотал»"})
    cur = _annex(118, "KRKA / Налгезин")
    assert D.previous_defaults(_Db([prev]), cur, contract) == {}


def test_edits_of_the_same_brand_are_inherited():
    from app.annex_tpl import document as D

    contract = SimpleNamespace(id=1)
    prev = _annex(117, "KRKA / Септолете", {"p1": "свой текст"})
    cur = _annex(118, "KRKA / Септолете")
    got = D.previous_defaults(_Db([prev]), cur, contract)
    assert got["p1"]["text"] == "свой текст" and got["p1"]["from"] == "№117"


def test_annex_without_brand_still_inherits():
    """Черновик без модели бренда не знает — прежнее поведение, наследование работает."""
    from app.annex_tpl import document as D

    contract = SimpleNamespace(id=1)
    prev = _annex(117, "KRKA / Септолете", {"p1": "свой текст"})
    cur = SimpleNamespace(id=118, number="№118", blocks={"edits": {}})
    assert D.previous_defaults(_Db([prev]), cur, contract)["p1"]["text"] == "свой текст"
