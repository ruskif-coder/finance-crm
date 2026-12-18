# -*- coding: utf-8 -*-
"""«Документы для бухгалтерии» по хендоффу (05.11.2026): выдача страницы, черновик, разбор XML УПД, «Внести» с серверной
проверкой, возврат со снимком и «пришла повторно», ответ аккаунта, повтор номера, срок закрытия и рабочие часы.

Поломки, которые ловит набор:
- сервер принимает «Внести» без PDF или с XML чужого покупателя (фронту не верим — правила повторяются на сервере);
- XML 1С не разбирается (версии 5.01/5.03, пространство имён) или пропускает DOCTYPE;
- праздник 04.11 считается рабочим — ожидание и срок закрытия врут;
- после возврата и исправления не видно, что поменялось, а «ответ» аккаунта не помечен как новое;
- черновик сохраняет что угодно, а не поля формы; после внесения черновик остаётся.
Живой пакет стенда, транзакция откатывается."""
from datetime import date, datetime, timezone

import pytest

from tests._untouched_kit import untouched_kit
from sqlalchemy import text

import app.model_registry  # noqa: F401
from app.master_deal import status as ST

XML_503 = """<?xml version="1.0" encoding="windows-1251"?>
<Файл ИдФайл="ON_NSCHFDOPPR_1" ВерсФорм="5.03">
 <Документ КНД="1115131" Функция="СЧФДОП">
  <СвСчФакт НомерДок="{number}" ДатаДок="31.10.2026">
   <СвПрод><ИдСв><СвЮЛУч НаимОрг="Мы" ИННЮЛ="7700000002" КПП="770002001"/></ИдСв></СвПрод>
   <СвПокуп><ИдСв><СвЮЛУч НаимОрг="Они" ИННЮЛ="{inn}" КПП="{kpp}"/></ИдСв></СвПокуп>
  </СвСчФакт>
  <ТаблСчФакт>
   <СведТов НомСтр="1" НаимТов="{svc}" СтТовБезНДС="{net}" СтТовУчНал="{gross}"/>
   <ВсегоОпл СтТовБезНДСВсего="{net}" СтТовУчНалВсего="{gross}"><СумНалВсего><СумНал>{vat}</СумНал></СумНалВсего></ВсегоОпл>
  </ТаблСчФакт>
  <СвПродПер><СвПер><ОснПер РеквНаимДок="Приложение" РеквНомерДок="45"/><ОснПер РеквНаимДок="Договор" РеквНомерДок="{ct}"/></СвПер></СвПродПер>
 </Документ>
</Файл>"""


def _xml(**kw) -> bytes:
    d = {"inn": "7700000001", "kpp": "770001001", "net": "500000.20", "vat": "110000.04", "gross": "610000.24", "ct": "РМ 11-11-25",
         "svc": "Размещение рекламных материалов бренда «Тестовый бренд», в сети SIMB-AD", "number": "405"}
    d.update(kw)
    return XML_503.format(**d).encode("cp1251")


# ── разбор XML ───────────────────────────────────────────────────────────────────────────────────

def test_xml_503_gives_number_date_sums_buyer_and_contract():
    from app.onec_desk import xmlparse as XP
    x = XP.parse(_xml(), "РМ 11-11-25")
    assert (x["number"], x["date"]) == ("405", "31.10.2026")
    assert (x["net"], x["vat"], x["gross"]) == ("500 000,20", "110 000,04", "610 000,24")
    assert x["buyer"] == {"inn": "7700000001", "kpp": "770001001"}
    assert x["contract"] == "РМ 11-11-25", "среди оснований — договор сделки, а не приложение"


def test_xml_501_attributes_are_read_too():
    from app.onec_desk import xmlparse as XP
    raw = _xml().decode("cp1251").replace('НомерДок="405" ДатаДок=', 'НомерСчФ="77" ДатаСчФ=').replace(
        'РеквНаимДок="Договор" РеквНомерДок=', 'НаимОсн="Договор" НомОсн=').encode("cp1251")
    x = XP.parse(raw, None)
    assert x["number"] == "77" and x["contract"] == "РМ 11-11-25"


def test_xml_with_doctype_or_garbage_is_refused():
    from app.onec_desk import service as SV
    from app.onec_desk import xmlparse as XP
    with pytest.raises(SV.DeskError):
        XP.parse(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>')
    with pytest.raises(SV.DeskError):
        XP.parse(b"<not-an-upd/>")


# ── рабочие часы и срок закрытия ───────────────────────────────────────────────────────────────

def test_holiday_is_not_a_working_day():
    from app.onec_desk import rules as R
    a = datetime(2026, 11, 3, 9, 0, tzinfo=R.MSK)
    b = datetime(2026, 11, 5, 18, 0, tzinfo=R.MSK)
    assert R.work_hours(a, b) == 27
    assert R.work_hours(a, b, {date(2026, 11, 4)}) == 18, "04.11 — праздник"


def test_close_defaults_to_10th_and_closed_month_sets_closed_until():
    from app.database import SessionLocal
    from app.onec_desk import close as CL
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM accounting_close"))
        st = CL.settings(db, datetime(2026, 11, 5, 12, tzinfo=timezone.utc))
        assert st["month"] == "2026-10" and st["close_month_gen"] == "октября"
        assert st["close_at"].startswith("2026-11-10T18:00") and st["closed_until"] is None
        assert "2026-11-04" in st["calendar"]["holidays"]
        CL.save_close(db, "2026-09", datetime(2026, 10, 9, 18, tzinfo=CL.MSK), True, None)
        assert CL.settings(db, datetime(2026, 11, 5, tzinfo=timezone.utc))["closed_until"] == "30.09.2026"
    finally:
        db.rollback()
        db.close()


# ── заявка на живом пакете ──────────────────────────────────────────────────────────────────────

@pytest.fixture
def env(monkeypatch):
    from app.database import SessionLocal
    from app.master_deal.models import MasterDeal
    from app.models import User
    from app.onec_desk import files as OF
    from app.onec_desk import service as SV
    db = SessionLocal()
    k = untouched_kit(db)
    if k is None:
        db.close()
        pytest.skip("на стенде нет комплектов УПД")
    m = db.get(MasterDeal, k.master_deal_id)
    m.status = ST.WAIT_1C
    db.execute(text("UPDATE contracts SET issue_channel = coalesce(issue_channel, 'ЭДО') WHERE id = :c"), {"c": m.contract_id})
    for f in ("onec_state", "onec_at", "onec_invoice_no", "onec_upd_no", "onec_invoice_date", "onec_upd_date", "onec_net",
              "onec_vat", "onec_gross", "onec_by", "onec_draft", "onec_seen_at"):
        setattr(k, f, None)
    db.execute(text("DELETE FROM onec_desk_events WHERE upd_id = :k"), {"k": k.id})
    db.flush()
    sent = []
    monkeypatch.setattr(SV, "_notify", lambda db_, key, m_, **kw: sent.append(key))
    files = {}
    monkeypatch.setattr(OF, "files_of", lambda db_, m_, k_: dict(files))
    user = db.query(User).filter(User.is_active == 1).order_by(User.id).first()
    try:
        yield db, m, k, user, sent, files
    finally:
        db.rollback()
        db.close()


def _req(db, m, k):
    from app.onec_desk import board as BD
    return BD.request_for(db, m, k)


def _form(req, **kw):
    t = {key: round(sum(float(x[key]) for x in req["lines"]), 2) for key in ("net", "vat", "gross")}
    f = {"invNo": "411", "invDate": "31.10.2026", "updNo": "405", "updDate": "31.10.2026",
         **{key: f"{v:.2f}".replace(".", ",") for key, v in t.items()}, "comment": ""}
    f.update(kw)
    return f


def test_request_has_the_handoff_contract_shape(env):
    db, m, k, *_ = env
    r = _req(db, m, k)
    for key in ("code", "status", "since", "buyer", "contract", "annex", "brand", "period", "basis", "lines", "ds_signed",
                "draft", "seen", "resent", "returned", "done", "thread", "edo"):
        assert key in r, key
    assert r["status"] == "wait" and r["lines"] and {"service", "net", "vat_rate", "vat", "gross"} <= set(r["lines"][0])
    assert r["period"]["to"].endswith("T23:59:00+03:00")


def test_submit_without_pdfs_is_refused_and_with_them_enters(env):
    db, m, k, user, sent, files = env
    from app.onec_desk import service as SV
    db.execute(text("UPDATE contracts SET issue_channel = 'бумага' WHERE id = :c"), {"c": m.contract_id})   # XML не нужен
    req = _req(db, m, k)
    with pytest.raises(SV.DeskError) as e:
        SV.submit(db, m, k, _form(req), req, user)
    assert e.value.status == 409 and "PDF счёта" in e.value.message and "PDF УПД" in e.value.message
    files.update({"invoice": {"id": 1, "filename": "с.pdf"}, "upd": {"id": 2, "filename": "у.pdf"}})
    k.onec_draft = {"invNo": "411"}
    out = SV.submit(db, m, k, _form(req), req, user)
    assert k.onec_state == SV.DONE and k.onec_invoice_no == "411" and k.onec_upd_date == date(2026, 10, 31)
    assert k.onec_draft is None, "после внесения черновик стирается"
    assert "warns" in out


def test_submit_with_sum_diff_needs_comment(env):
    db, m, k, user, _, files = env
    from app.onec_desk import service as SV
    files.update({"invoice": {"id": 1, "filename": "с.pdf"}, "upd": {"id": 2, "filename": "у.pdf"}})
    req = _req(db, m, k)
    bump = {key: f"{round(sum(float(x[key]) for x in req['lines']), 2) + (3 if key != 'net' else 0):.2f}".replace(".", ",")
            for key in ("net", "vat", "gross")}
    with pytest.raises(SV.DeskError) as e:
        SV.submit(db, m, k, _form(req, **bump), req, user)
    assert "комментарий к расхождению" in e.value.message


def test_xml_of_another_buyer_blocks_submit(env, monkeypatch):
    db, m, k, user, _, files = env
    from app.onec_desk import files as OF
    from app.onec_desk import service as SV
    files.update({"invoice": {"id": 1, "filename": "с.pdf"}, "upd": {"id": 2, "filename": "у.pdf"}, "xml": {"id": 3, "filename": "у.xml"}})
    req = _req(db, m, k)
    monkeypatch.setattr(OF, "get", lambda *a: None)
    monkeypatch.setattr(OF, "read", lambda f: _xml(inn=req["buyer"]["inn"], kpp="000000000", ct=req["contract"]["no"]))
    with pytest.raises(SV.DeskError) as e:
        SV.submit(db, m, k, _form(req), req, user)
    assert "XML: не совпадает КПП покупателя" in e.value.message     # поле названо (04.12.2026), а не «одно из трёх»


def test_xml_number_must_match_accountant_upd_no(env, monkeypatch):
    """M-0063, 15.12.2026: бухгалтер ввела № УПД 296, в XML — 310; внесение должно блокироваться, а не проходить."""
    db, m, k, user, _, files = env
    from app.onec_desk import files as OF
    from app.onec_desk import service as SV
    files.update({"invoice": {"id": 1, "filename": "с.pdf"}, "upd": {"id": 2, "filename": "у.pdf"}, "xml": {"id": 3, "filename": "у.xml"}})
    req = _req(db, m, k)
    monkeypatch.setattr(OF, "get", lambda *a: None)
    monkeypatch.setattr(OF, "read", lambda f: _xml(inn=req["buyer"]["inn"], kpp=req["buyer"]["kpp"],
                                                   ct=req["contract"]["no"], number="310"))
    with pytest.raises(SV.DeskError) as e:
        SV.submit(db, m, k, _form(req, updNo="296"), req, user)
    assert "№ УПД" in e.value.message and "310" in e.value.message
    assert "296" in e.value.message, "в тексте должны быть оба номера — что ввели и что в XML"


def test_enter_direct_also_checks_xml_number(env, monkeypatch):
    """Прямой PUT /kit/{id} (правка внесённого) не должен обходить проверку № УПД против XML."""
    db, m, k, user, _, files = env
    from app.onec_desk import files as OF
    from app.onec_desk import service as SV
    files.update({"invoice": {"id": 1, "filename": "с.pdf"}, "upd": {"id": 2, "filename": "у.pdf"}, "xml": {"id": 3, "filename": "у.xml"}})
    req = _req(db, m, k)
    monkeypatch.setattr(OF, "get", lambda *a: None)
    monkeypatch.setattr(OF, "read", lambda f: _xml(number="310"))
    data = {"invoice_no": "411", "invoice_date": date(2026, 10, 31), "upd_no": "296", "upd_date": date(2026, 10, 31),
            "net": sum(float(x["net"]) for x in req["lines"]), "vat": sum(float(x["vat"]) for x in req["lines"]),
            "gross": sum(float(x["gross"]) for x in req["lines"]), "comment": None}
    with pytest.raises(SV.DeskError) as e:
        SV.enter(db, m, k, data, user)
    assert e.value.status == 409 and "в XML 310" in e.value.message
    assert k.onec_state is None, "номер не совпал — комплект не внесён"
    data["upd_no"] = "310"
    out = SV.enter(db, m, k, data, user)
    assert k.onec_state == SV.DONE and k.onec_upd_no == "310" and "moved" in out


def test_evaluate_compares_accountant_upd_no_with_xml():
    """Чистое правило: 296 при XML 310 — не готово; тот же номер, что в XML, — готово (без БД)."""
    from types import SimpleNamespace
    from decimal import Decimal
    from app.onec_desk import rules as R
    req = SimpleNamespace(buyer_inn="7700000001", buyer_kpp="770001001", contract_no="РМ 11-11-25", basis="",
                          ds_signed=True, channel="ЭДО")
    base = dict(inv_no="411", inv_date="31.10.2026", inv_pdf_id=1, upd_date="31.10.2026", upd_pdf_id=2, upd_xml_id=3,
                net="500 000,20", vat="110 000,04", gross="610 000,24", comment="",
                xml_buyer_inn="7700000001", xml_buyer_kpp="770001001", xml_contract="РМ 11-11-25", xml_basis="",
                xml_upd_no="310")
    exp = {"net": Decimal("500000.20"), "vat": Decimal("110000.04"), "gross": Decimal("610000.24")}
    bad = R.evaluate(req, R.Form(upd_no="296", **base), expected=exp, dup_inv=None, dup_upd=None,
                     closed_until=None, period_end=date(2026, 10, 31))
    assert not bad.ready and not bad.upd_ok
    assert any("№ УПД" in label and "310" in label for label, _ in bad.missing)
    good = R.evaluate(req, R.Form(upd_no="310", **base), expected=exp, dup_inv=None, dup_upd=None,
                      closed_until=None, period_end=date(2026, 10, 31))
    assert good.ready and good.upd_ok and not good.missing


def test_draft_keeps_only_form_fields(env):
    db, m, k, user, *_ = env
    from app.onec_desk import service as SV
    SV.save_draft(db, m, k, {"invNo": 411, "net": "1 000,00", "evil": "x", "invPdf": {"id": 9}}, user)
    assert k.onec_draft == {"invNo": "411", "net": "1 000,00"}


def test_return_snapshot_then_fixed_shows_changes(env):
    db, m, k, user, sent, _ = env
    from app.onec_desk import board as BD
    from app.onec_desk import service as SV
    req = _req(db, m, k)
    snap = BD.snapshot(req)
    snap["КПП покупателя"] = "000000000"                       # «тогда» КПП был другой
    SV.give_back(db, m, k, "КПП не тот", user, reason="реквизиты покупателя", snap=snap)
    assert sent == ["master_onec_returned"]
    assert _req(db, m, k)["returned"]["reason"] == "реквизиты покупателя: КПП не тот"
    SV.fixed(db, m, k, "поправили", user)
    r = _req(db, m, k)
    assert r["resent"] and any(c["label"] == "КПП покупателя" and c["from"] == "000000000" for c in r["resent"]["changes"])
    assert r["seen"] is False, "исправленное — с меткой, пока бухгалтер не открыл"
    SV.mark_seen(db, k)
    assert _req(db, m, k)["seen"] is True


def test_account_reply_is_unread_until_seen_and_question_notifies(env):
    db, m, k, user, sent, _ = env
    from app.onec_desk import service as SV
    SV.comment(db, k, "Прил. 89 и 90 — не дубль?", user, m=m)
    assert sent == ["master_onec_question"]
    SV.reply(db, m, k, "Нет, разные РК", user)
    r = _req(db, m, k)
    assert r["thread"][0]["from_account"] and r["thread"][0]["unread"] and r["seen"] is False
    SV.mark_seen(db, k)
    assert _req(db, m, k)["seen"] is True


def test_number_seen_in_another_draft_is_reported(env):
    db, m, k, user, *_ = env
    from app.master_deal.models import MasterDealUpd
    from app.onec_desk import service as SV
    other = db.query(MasterDealUpd).filter(MasterDealUpd.id != k.id).order_by(MasterDealUpd.id).first()
    if other is None:
        pytest.skip("нужен второй комплект")
    other.onec_state, other.onec_draft = None, {"invNo": "ТЕСТ-402"}
    db.flush()
    hit = SV.check_number(db, "inv", "ТЕСТ-402", k.id)
    assert hit and hit["status"] == "wait"
    assert SV.check_number(db, "inv", "ТЕСТ-402", other.id) is None, "свою заявку не считаем"


# ── архив ЭДО и номер договора в написании 1С (образец Такском, 05.11.2026) ─────────────────────

def _container(xml: bytes, main: str = "1/ON_NSCHFDOPPR_test.xml") -> bytes:
    import io
    import zipfile
    meta = (f'<?xml version="1.0" encoding="windows-1251"?><ContainerDescription xmlns="http://api-invoice.taxcom.ru/meta">'
            f'<DocFlow><Documents><Document><Files><MainImage Path="{main}"/><ExternalCard Path="1/card.xml"/></Files>'
            f'</Document></Documents></DocFlow></ContainerDescription>').encode("cp1251")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("meta.xml", meta)
        z.writestr("1/card.xml", '<?xml version="1.0"?><Card/>')
        z.writestr(main, xml)
    return buf.getvalue()


def test_edo_zip_container_is_unpacked_by_meta():
    from app.onec_desk import xmlparse as XP
    x = XP.parse(_container(_xml()), "РМ 11-11-25")
    assert x["number"] == "405" and x["gross"] == "610 000,24"


def test_contract_as_1c_writes_it_matches_ours():
    """1С: «Договор РМ 11-11-2025», у нас «РМ 11-11-25» (или «PM» латиницей) — это один договор."""
    from app.onec_desk import xmlparse as XP
    raw = _xml(ct="Договор РМ 11-11-2025")
    assert XP.parse(raw, "РМ 11-11-25")["contract"] == "РМ 11-11-25"
    assert XP.parse(raw, "PM-11-11-25")["contract"] == "PM-11-11-25"
    assert XP.parse(raw, "РМ 11-11-25")["contract_1c"] == "Договор РМ 11-11-2025"
    assert XP.parse(raw, "РМ 11-11-24")["contract"] != "РМ 11-11-24", "другой договор совпасть не должен"


def test_contract_in_dative_with_date_as_1c_writes_it_matches_ours():
    """Прод 12.11.2026, M-0010 ПОЛИСОРБ: 1С пишет основание «Договору РМ-01-06-26-1 от 01.06.2026» — падеж и дата договора.
    Сверка XML говорила «договор не совпадает», хотя договор тот же. Другой номер по-прежнему не совпадает."""
    from app.onec_desk import xmlparse as XP
    raw = _xml(ct="Договору РМ-01-06-26-1 от 01.06.2026")
    assert XP.parse(raw, "РМ-01-06-26-1")["contract"] == "РМ-01-06-26-1"
    assert XP.parse(raw, "РМ-01-06-26-2")["contract"] != "РМ-01-06-26-2"
    assert XP.contract_key("по договору № РМ 11-11-2025 от 11.11.2025 г.") == XP.contract_key("РМ 11-11-25")


# ── согласованное основание идёт в документ (владелец 05.11.2026) ────────────────────────────────

def test_xml_service_name_is_checked_against_agreed_basis():
    """В УПД 1С наименование услуги = согласованное основание; пробелы и вид кавычек не в счёт, другой текст — не совпало."""
    from app.onec_desk import xmlparse as XP
    agreed = 'Размещение  рекламных материалов бренда "Тестовый бренд", в сети SIMB-AD'
    assert XP.parse(_xml(), "РМ 11-11-25", agreed)["basis"] == agreed
    other = XP.parse(_xml(svc="Услуги по размещению рекламы"), "РМ 11-11-25", agreed)
    assert other["basis"] == "Услуги по размещению рекламы"


def test_multiline_basis_in_one_upd_line_matches():
    """Прод 19.11.2026, M-0039: шаблон пишет ОДНО основание в несколько строк («Кл. Заказчик», «Бренд», «РК» с новой строки),
    1С кладёт его в УПД одной строкой. Сверка искала каждую строку отдельной услугой — и ругалась на тот же текст.
    Поломка: перевод строки в основании снова считается границей услуг, когда весь текст совпал."""
    from app.onec_desk import xmlparse as XP
    agreed = 'Размещение рекламных материалов бренда «Тестовый бренд», в сети SIMB-AD\nКл. Заказчик: ООО «Тест».\nБренд: «Тестовый бренд».'
    one_line = 'Размещение рекламных материалов бренда «Тестовый бренд», в сети SIMB-AD Кл. Заказчик: ООО «Тест». Бренд: «Тестовый бренд».'
    assert XP.parse(_xml(svc=one_line), "РМ 11-11-25", agreed)["basis"] == agreed
    almost = one_line.replace("ООО «Тест»", "ООО «Тест-2»")
    assert XP.parse(_xml(svc=almost), "РМ 11-11-25", agreed)["basis"] == almost        # другой текст — по-прежнему не совпало


@pytest.mark.parametrize("got", [
    "Размещение рекламы по ДС №66 от 05.10.26 к Договору РМ-03-06-2024, бренд «Тест»",          # неразрывный пробел
    "Размещение рекламы по ДС № 66 от 05.10.26 к Договору РМ -03-06-2024 , бренд «Тест»",           # пробелы у знаков
    "Размещение рекламы по ДС №66 от 05.10.26 к Договору РМ–03–06–2024, бренд “Тест”",  # тире и кавычки
    "Размещение рекламы по ДС №66 от 05.10.26 к Договору РМ-03-06-2024, бренд ‘Тест’.",    # ‘’ и точка в конце
    "Размещение рек­ламы по ДС N°66 от 05.10.26 к Договору РМ-03-06-2024, бренд «Тест»",       # мягкий перенос, N° вместо №
    "РАЗМЕЩЕНИЕ РЕКЛАМЫ ПО ДС №66 ОТ 05.10.26 К ДОГОВОРУ РМ-03-06-2024, БРЕНД «ТЕСТ»",               # регистр
])
def test_basis_survives_invisible_formatting(got):
    """Разбор владельца 19.11.2026 «на чём ещё может упасть»: то, что 1С и копирование меняют незаметно, — не расхождение."""
    from app.onec_desk import xmlparse as XP
    agreed = "Размещение рекламы по ДС №66 от 05.10.26 к Договору РМ-03-06-2024, бренд «Тест»"
    assert XP.parse(_xml(svc=got), "РМ 11-11-25", agreed)["basis"] == agreed


def test_text_key_drops_zero_width_and_bom():
    """Символы нулевой ширины и BOM приходят в XML в UTF-8 (в cp1251 их нет) — проверка прямо на нормализации."""
    from app.onec_desk.xmlparse import text_key
    assert text_key("﻿бренд​ «Тест»⁠") == text_key("бренд «Тест»")


@pytest.mark.parametrize("got", [
    "Размещение рекламы по ДС №67 от 05.10.26 к Договору РМ-03-06-2024, бренд «Тест»",               # другой номер
    "Размещение рекламы по ДС №66 от 05.10.2026 к Договору РМ-03-06-2024, бренд «Тест»",             # другая запись даты
    "Размещение рекламы по ДС №66 от 05.10.26 к Договору РМ-03-06-2024, бренд «Тест2»",              # другое слово
])
def test_basis_real_difference_still_blocks(got):
    from app.onec_desk import xmlparse as XP
    agreed = "Размещение рекламы по ДС №66 от 05.10.26 к Договору РМ-03-06-2024, бренд «Тест»"
    assert XP.parse(_xml(svc=got), "РМ 11-11-25", agreed)["basis"] == got


# УПД из двух строк: 1С вписывает сеть в КАЖДУЮ строку — «(APP)» и «(WEB)» (прод 04.12.2026, M-0056).
XML_TWO = """<?xml version="1.0" encoding="windows-1251"?>
<Файл ИдФайл="ON_NSCHFDOPPR_2" ВерсФорм="5.03">
 <Документ КНД="1115131" Функция="СЧФДОП">
  <СвСчФакт НомерДок="406" ДатаДок="30.11.2026">
   <СвПрод><ИдСв><СвЮЛУч НаимОрг="Мы" ИННЮЛ="7700000002" КПП="770002001"/></ИдСв></СвПрод>
   <СвПокуп><ИдСв><СвЮЛУч НаимОрг="Они" ИННЮЛ="7700000001" КПП="770001001"/></ИдСв></СвПокуп>
  </СвСчФакт>
  <ТаблСчФакт>
   <СведТов НомСтр="1" НаимТов="{svc1}" СтТовБезНДС="320000.00" СтТовУчНал="388154.83"/>
   <СведТов НомСтр="2" НаимТов="{svc2}" СтТовБезНДС="585000.00" СтТовУчНал="709845.17"/>
   <ВсегоОпл СтТовБезНДСВсего="905000.00" СтТовУчНалВсего="1098000.00"><СумНалВсего><СумНал>193000.00</СумНал></СумНалВсего></ВсегоОпл>
  </ТаблСчФакт>
  <СвПродПер><СвПер><ОснПер РеквНаимДок="Приложение" РеквНомерДок="98"/><ОснПер РеквНаимДок="Договор" РеквНомерДок="{ct}"/></СвПер></СвПродПер>
 </Документ>
</Файл>"""

M0056_BASIS = ("Размещение рекламных материалов бренда «Простамол / Prostamol», в сети SIMB-AD, "
               "согласно Приложению №98 от 01.11.26 к Договору РМ 30-11-2023 от 30.11.23г., с 01.11.2026 по 30.11.2026г.")


def test_two_line_upd_with_network_marker_keeps_the_basis():
    """M-0056, 04.12.2026: строки сошлись до копейки, а основание «не совпало» только из-за пометки сети.

    Однострочный УПД приходит нашим основанием дословно; в многострочном 1С вставляет «(APP)» и «(WEB)» в каждую
    строку, и проверка на точное равенство переставала находить основание — «Внести» блокировалось на верном документе.
    До правки на проде: 61 комплект с XML, единственный многорочный (M-0056) и единственный с отказом."""
    from app.onec_desk import xmlparse as XP
    app = M0056_BASIS.replace("в сети SIMB-AD,", "в сети SIMB-AD (APP),")
    web = M0056_BASIS.replace("в сети SIMB-AD,", "в сети SIMB-AD (WEB),")
    raw = XML_TWO.format(svc1=app, svc2=web, ct="РМ 30-11-2023").encode("cp1251")
    assert XP.parse(raw, "РМ 30-11-2023", M0056_BASIS)["basis"] == M0056_BASIS


def test_two_line_upd_with_another_service_still_blocks():
    """Пометку сети прощаем, а другой текст — нет: если основания нет ни в одной строке, проверка по-прежнему отказывает.
    (Другой текст в ОДНОЙ строке ловит построчная сверка `lines_mismatch`, а не сверка основания.)"""
    from app.onec_desk import xmlparse as XP
    app = M0056_BASIS.replace("в сети SIMB-AD,", "в сети SIMB-AD (APP),").replace("Простамол", "Троксевазин")
    web = M0056_BASIS.replace("в сети SIMB-AD,", "в сети SIMB-AD (WEB),").replace("Простамол", "Троксевазин")
    raw = XML_TWO.format(svc1=app, svc2=web, ct="РМ 30-11-2023").encode("cp1251")
    assert XP.parse(raw, "РМ 30-11-2023", M0056_BASIS)["basis"] != M0056_BASIS


def test_request_lines_carry_agreed_basis(env):
    db, m, k, *_ = env
    r = _req(db, m, k)
    if r["basis"]:
        # строка УПД — согласованное основание; у УПД из нескольких строк — своё у каждой (06.11.2026)
        assert all(x["service"] in r["basis"].split("\n") for x in r["lines"]), "в строку УПД идёт согласованное основание"


def test_xml_with_other_service_name_blocks_submit(env, monkeypatch):
    db, m, k, user, _, files = env
    from app.onec_desk import files as OF
    from app.onec_desk import service as SV
    files.update({"invoice": {"id": 1, "filename": "с.pdf"}, "upd": {"id": 2, "filename": "у.pdf"}, "xml": {"id": 3, "filename": "у.xml"}})
    req = _req(db, m, k)
    if not req["basis"]:
        pytest.skip("у комплекта нет основания")
    monkeypatch.setattr(OF, "get", lambda *a: None)
    monkeypatch.setattr(OF, "read", lambda f: _xml(inn=req["buyer"]["inn"], kpp=req["buyer"]["kpp"], ct=req["contract"]["no"],
                                                   svc="Услуги по размещению рекламы"))
    with pytest.raises(SV.DeskError) as e:
        SV.submit(db, m, k, _form(req), req, user)
    # сообщение называет поле (04.12.2026): раньше было общее «покупатель, договор или основание»
    assert "не совпадает основание" in e.value.message


def test_request_shows_issue_channel_of_the_contract(env):
    """Бухгалтеру видно, как выставляем (владелец 06.11.2026): признак договора; бумажный — «бумага», не задан — None."""
    db, m, k, *_ = env
    from sqlalchemy import text as _t
    db.execute(_t("UPDATE contracts SET issue_channel = 'бумага' WHERE id = :c"), {"c": m.contract_id})
    assert _req(db, m, k)["channel"] == "бумага"
    db.execute(_t("UPDATE contracts SET issue_channel = NULL WHERE id = :c"), {"c": m.contract_id})
    assert _req(db, m, k)["channel"] is None


# ── XML обязателен, кроме бумаги; догрузка во внесённое (владелец 09.11.2026) ─────────────────────────

PDFS = {"invoice": {"id": 1, "filename": "с.pdf"}, "upd": {"id": 2, "filename": "у.pdf"}}


@pytest.mark.parametrize("channel", ["ЭДО", None])
def test_submit_without_xml_is_refused_unless_paper(env, channel):
    """Поломка: XML снова «по желанию» — ЭДО-комплект (или с незаданным каналом) вносится без файла для отправки клиенту."""
    db, m, k, user, _, files = env
    from app.onec_desk import service as SV
    db.execute(text("UPDATE contracts SET issue_channel = :ch WHERE id = :c"), {"ch": channel, "c": m.contract_id})
    files.update(PDFS)
    req = _req(db, m, k)
    with pytest.raises(SV.DeskError) as e:
        SV.submit(db, m, k, _form(req), req, user)
    assert "XML УПД" in e.value.message and "PDF" not in e.value.message


def test_paper_submit_needs_both_pdfs_but_no_xml(env):
    db, m, k, user, _, files = env
    from app.onec_desk import service as SV
    db.execute(text("UPDATE contracts SET issue_channel = 'бумага' WHERE id = :c"), {"c": m.contract_id})
    req = _req(db, m, k)
    files.update({"invoice": PDFS["invoice"]})
    with pytest.raises(SV.DeskError) as e:
        SV.submit(db, m, k, _form(req), req, user)
    assert "PDF УПД" in e.value.message and "XML" not in e.value.message
    files.update(PDFS)
    SV.submit(db, m, k, _form(req), req, user)
    assert k.onec_state == SV.DONE


def _entered(db, m, k, user, files):
    from app.onec_desk import service as SV
    db.execute(text("UPDATE contracts SET issue_channel = 'бумага' WHERE id = :c"), {"c": m.contract_id})
    files.update(PDFS)
    req = _req(db, m, k)
    SV.submit(db, m, k, _form(req), req, user)
    db.execute(text("UPDATE contracts SET issue_channel = 'ЭДО' WHERE id = :c"), {"c": m.contract_id})
    return _req(db, m, k)


def test_late_xml_must_match_what_was_entered(env):
    """Догрузка XML во внесённую заявку: файл чужого покупателя или с другим № УПД не принимается — внесённое уже ушло
    в операцию, сверять больше негде."""
    db, m, k, user, _, files = env
    from app.onec_desk import service as SV
    req = _entered(db, m, k, user, files)
    t = {key: f"{round(sum(float(x[key]) for x in req['lines']), 2):.2f}" for key in ("net", "vat", "gross")}
    good = dict(inn=req["buyer"]["inn"], kpp=req["buyer"]["kpp"], ct=req["contract"]["no"], svc=req["basis"] or "x", **t)
    SV.check_late_xml(m, k, _xml(**good), req)
    for bad in ({"kpp": "000000000"}, {"ct": "ЧУЖОЙ 1"}):
        with pytest.raises(SV.DeskError) as e:
            SV.check_late_xml(m, k, _xml(**{**good, **bad}), req)
        assert e.value.status == 409
    k.onec_upd_no = "999"
    with pytest.raises(SV.DeskError) as e:
        SV.check_late_xml(m, k, _xml(**good), req)
    assert "№ УПД" in e.value.message


def test_request_names_the_account_managers_of_its_deals(env):
    """Владелец 09.11.2026 (скриншот шапки заявки): «вот сюда нужно вывести аккаунта сделки» — бухгалтеру видно, к кому идти.
    Аккаунты — сделок, разнесённых на ДС этого комплекта, без повторов. Ломается, если имя пропадёт из ответа или повторится."""
    db, m, k, *_ = env
    want = sorted({r for (r,) in db.execute(text("""
        SELECT DISTINCT r.name FROM sales_deal_annex_allocation x JOIN sales_deals d ON d.id = x.deal_id
          JOIN sales_reps r ON r.id = d.account_manager_id WHERE x.annex_id = :a AND r.name IS NOT NULL"""), {"a": k.annex_id})})
    assert _req(db, m, k)["accounts"] == want


def test_accountant_attaches_signed_ds_scan_and_request_turns_signed(env, tmp_path, monkeypatch):
    """Хендофф 09.11.2026, вкладка «Ждут сканов»: внесли с неподписанным ДС — бухгалтер прикладывает скан подписанного ДС, заявка
    становится «ДС подписан». Скан ложится тем же путём, что в мастер-сделке (`master_deal.files.save_scan`), к ДС комплекта.
    Ломается, если скан ляжет не к тому ДС или без ДС у комплекта пройдёт молча."""
    from app.master_deal import files as MFL
    from app.onec_desk import files as OF
    from app.onec_desk.service import DeskError
    from app.sales.models import SalesAnnex
    db, m, k, user, *_ = env
    a = db.get(SalesAnnex, k.annex_id)
    a.origin, a.sign_state = "система", None
    a.master_deal_id, a.no = m.id, a.no or 987001      # у внесённой заявки ДС подтверждён и в пакете — скан кладут только к такому
    from app.master_deal import doc_sign as DSG
    a.sign_channel = "ЭДО"
    db.flush()
    with pytest.raises(DeskError):                    # ЭДО: подпись принесёт само (правило мастер-сделки) — скан не принимаем
        OF.save_ds_scan(db, m, k, user, filename="скан.pdf", content=b"%PDF-1.4 x")
    a.sign_channel, a.sign_state = DSG.PAPER, "выставлен"     # бумага у клиента — ждём подписанный экземпляр
    db.execute(text("DELETE FROM master_deal_files WHERE annex_id = :a AND kind = 'скан ДС'"), {"a": a.id})
    db.flush()
    monkeypatch.setattr(MFL, "ROOT", str(tmp_path))
    assert _req(db, m, k)["ds_signed"] is False
    OF.save_ds_scan(db, m, k, user, filename="скан.pdf", content=b"%PDF-1.4 x")
    assert _req(db, m, k)["ds_signed"] is True
    k.annex_id = None
    with pytest.raises(DeskError):
        OF.save_ds_scan(db, m, k, user, filename="скан.pdf", content=b"%PDF-1.4 x")


# ── архив (владелец 12.11.2026): пакеты после оплаты уходят из выдачи, грузятся только по кнопке ──────────

def _ids(rows):
    return {(r["code"]) for r in rows}


def test_archived_pack_leaves_the_board_and_comes_by_button(env):
    """Поломка: архивный пакет по-прежнему грузится со страницей (300 последних внесённых тянут и архив), или кнопка
    «Загрузить архив» приносит то, что и так на экране."""
    db, m, k, *_ = env
    from app.onec_desk import board as BD
    k.onec_state, k.onec_at = "внесён", datetime(2026, 11, 1)
    m.status = ST.ARCHIVE
    db.flush()
    code = BD.request_for(db, m, k)["code"]
    assert code not in _ids(BD.board(db)["requests"])
    arch = BD.board(db, archive=True)["requests"]
    assert code in _ids(arch)
    assert all(r["archived"] for r in arch)
    m.status = ST.WAIT_PAY
    db.flush()
    assert code in _ids(BD.board(db)["requests"]) and code not in _ids(BD.board(db, archive=True)["requests"])

# ── основание одной фразой и один процент СК (25.11.2026, M-0043 УПД 1) ────────────────────────

def test_basis_stays_one_phrase_when_the_upd_has_several_lines(env, monkeypatch):
    """Сломает: поле «Основание» снова получает склейку текстов строк — на экране это две слипшиеся фразы,
    а в 1С копируется мусор. Основание — уровня УПД; свои тексты — у строк."""
    db, m, k, *_ = env
    from app.onec_desk import board as BD
    kit = {"basis": "Основание УПД одной фразой.", "lines": [{"row_id": 1, "text": "Строка WEB, с 01.10"},
                                                             {"row_id": 2, "text": "Строка APP, с 05.10"}]}
    from app.onec_desk import queue as Q
    monkeypatch.setattr(BD.R, "work_hours", lambda *a, **k: 0.0)
    monkeypatch.setattr(Q, "_lines", lambda db_, k_, a_, values, rate: [
        {"row_id": 1, "service": "", "net": 100.0, "vat_rate": 22, "vat": 22.0, "gross": 122.0, "kind": "размещение"},
        {"row_id": 2, "service": "", "net": 200.0, "vat_rate": 22, "vat": 44.0, "gross": 244.0, "kind": "размещение"}])
    r = BD.request(db, m, k, kit, 1, [], ("09:00", "18:00", 1), __import__("datetime").datetime(2026, 11, 25, 12, 0),
                   c=__import__("types").SimpleNamespace(counterparty_name="X", inn="1", kpp=None, contract_number="1",
                                                         contract_date=None, issue_channel="ЭДО"))
    assert r["basis"] == "Основание УПД одной фразой.", r["basis"]
    assert len(r["lines"]) == 2 and [x["service"] for x in r["lines"]] == ["Строка WEB, с 01.10", "Строка APP, с 05.10"]


def test_sk_note_shows_one_percent_for_equal_deals_and_both_for_different(monkeypatch):
    """Сломает: плашка снова печатает «45, 45» — два одинаковых процента разных сделок одного комплекта."""
    from types import SimpleNamespace
    from app.onec_desk import board as B
    lines = [{"kind": "размещение", "deal_id": 1}, {"kind": "размещение", "deal_id": 2}]
    monkeypatch.setattr(B, "sk_in_bill", lambda db_, m_, only: [{"deal": "AAA", "pct": 45.0}, {"deal": "BBB", "pct": 45.0}])
    got = B.kit_sk_note(None, SimpleNamespace(), SimpleNamespace(rows=[]), lines)
    assert [x["pct"] for x in got] == [45.0], "одинаковый процент — одной записью"
    monkeypatch.setattr(B, "sk_in_bill", lambda db_, m_, only: [{"deal": "AAA", "pct": 45.0}, {"deal": "BBB", "pct": 30.0}])
    got2 = B.kit_sk_note(None, SimpleNamespace(), SimpleNamespace(rows=[]), lines)
    assert [x["pct"] for x in got2] == [45.0, 30.0], "разные проценты — оба видны"
