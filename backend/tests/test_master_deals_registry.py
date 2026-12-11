# -*- coding: utf-8 -*-
"""Реестр мастер-сделок в «Финансах» и право `master_deals` (владелец 19.10.2026: «нет / просмотр / редактирование»)."""
import inspect

import pytest

import app.model_registry  # noqa: F401
from app.permissions import SECTIONS
from app.master_deal import registry as RG
from app.master_deal import scope as SC
from app.routers import master_deals as R


def test_section_is_finance_with_view_edit_and_approve():
    """approve — «согласование»: даты РК во внешнем ДС (владелец 05.11.2026: мастер аккаунт и админ)."""
    s = next(x for x in SECTIONS if x["key"] == "master_deals")
    assert s["group"] == "Финансы" and s["actions"] == ["view", "edit", "approve"]


def test_every_route_is_gated_by_master_deals_permission():
    """Читающие ручки — `master_deals` view, пишущие — edit; отметки подписи и отправка — `master_deals_sign`
    (владелец 04.12.2026: только финансы)."""
    src = inspect.getsource(R)
    assert 'require_permission("master_deals", "view")' in src and 'require_permission("master_deals", "edit")' in src
    sign = {("POST", "/{code}/doc-sign"), ("POST", "/{code}/sent"),
            ("POST", "/{code}/files"), ("DELETE", "/{code}/files/{file_id}"),
            ("POST", "/{code}/edo/draft"), ("DELETE", "/{code}/edo/draft"),
            ("POST", "/{code}/edo/send"), ("POST", "/{code}/edo/sync")}   # отметки, сканы, черновик и статусы — финансы
    for route in R.router.routes:
        calls = {d.call for d in route.dependant.dependencies}
        writes = bool(route.methods & {"PUT", "POST", "DELETE"}) and not route.path.endswith("/preview")
        key = (sorted(route.methods)[0], route.path) if route.methods else (None, route.path)
        annul_xml = route.path.endswith("/edo/annul/{document_id}/xml")
        want = R.MD_SIGN_VIEW if route.path.endswith("/edo/preview") else (
            R.MD_REVERT if key in (("POST", "/{code}/edo/annul"), ("POST", "/{code}/edo/redo-ds"),
                                   ("POST", "/{code}/edo/reissue-ds"),
                                   ("POST", "/{code}/edo/annul/{annulment_id}/cancel"),
                                   ("POST", "/{code}/edo/annul/{document_id}/patch"),
                                   ("GET", "/{code}/edo/annul/options")) or annul_xml else
            R.MD_SIGN if key in sign else (R.MD_EDIT if writes else R.MD_VIEW))
        if route.path.endswith("/efficiency"):        # своё право — «Эффективность мастер-сделок»
            continue
        assert want in calls, f"{route.methods} {route.path}: не то право (нужно {'sign' if key in sign else 'edit' if writes else 'view'})"


def test_registry_lists_only_packages_in_scope(monkeypatch):
    from app.database import SessionLocal
    from app.master_deal.models import MasterDeal
    db = SessionLocal()
    try:
        all_codes = {m.code for m in db.query(MasterDeal)}
        if not all_codes:
            pytest.skip("на стенде нет мастер-сделок")
        monkeypatch.setattr(SC, "own_reps", lambda db, user: None)
        rows = RG.rows(db, object())
        assert {r["code"] for r in rows} == all_codes
        r = rows[0]
        assert {"code", "status", "period", "contract", "counterparty", "deals", "net", "gross", "ds", "built_by", "advertisers", "brands", "todo"} <= set(r)
        monkeypatch.setattr(SC, "own_reps", lambda db, user: {-1})
        rows = RG.rows(db, object())
        assert not [x for x in rows if x["deals"]], "пакеты СО СДЕЛКАМИ чужой области не показываем"
        leaked = sorted(x["code"] for x in rows if not x["deals"])
        if leaked:      # известный пробел: у пустого пакета нечего проверять на «свои» — он виден всем
            pytest.xfail(f"пустые пакеты видны роли «свои»: {', '.join(leaked)} — открытый вопрос владельцу")
    finally:
        db.rollback()
        db.close()

def test_paper_package_in_wait_pay_is_flagged_for_scans(monkeypatch):
    """«Ждём сканы» (владелец 23.11.2026): бумажный пакет в «ждём оплату» без подписанных документов попадает в эту
    вкладку — иначе оплата уводит его из поля зрения, хотя документов клиента ещё нет. Подписали все — флаг снимается.

    Сломает: вкладка «ждём сканы» осталась пустой у бумаги или, наоборот, показывает пакет, который уже подписан."""
    import pytest as _pytest
    from sqlalchemy import text
    from app.database import SessionLocal
    from app.master_deal import issue as IS
    from app.master_deal import registry as RG
    from app.master_deal import scope as SC
    from app.master_deal import status as MST
    from app.master_deal.doc_sign import SIGNED
    from app.master_deal.models import MasterDeal

    db = SessionLocal()
    try:
        m = db.query(MasterDeal).filter(MasterDeal.status == MST.WAIT_PAY).first() or db.query(MasterDeal).first()
        if m is None:
            _pytest.skip("на стенде нет мастер-сделок")
        db.execute(text("UPDATE contracts SET issue_channel = 'бумага' WHERE id = :c"), {"c": m.contract_id})
        db.execute(text("UPDATE master_deals SET status = :s WHERE id = :i"), {"s": MST.WAIT_PAY, "i": m.id})
        # и отметку подписи, и канал отправки — у УПД И у ДС: ушедшее по ЭДО держит канал и не становится бумагой (status.is_paper)
        db.execute(text("UPDATE master_deal_upds SET sign_state = NULL, sign_channel = NULL WHERE master_deal_id = :i"), {"i": m.id})
        db.execute(text("UPDATE sales_annexes SET sign_state = NULL, sign_channel = NULL WHERE master_deal_id = :i"), {"i": m.id})
        db.flush()
        db.expire_all()
        monkeypatch.setattr(SC, "own_reps", lambda db, user: None)
        monkeypatch.setattr(SC, "can_finance", lambda db, user: False)

        def row():
            return next(r for r in RG.rows(db, object()) if r["code"] == m.code)

        assert row()["scans"] is True, "бумажный невыставленный пакет не попал во вкладку «ждём сканы»"
        db.execute(text("UPDATE master_deal_upds SET sign_state = :s WHERE master_deal_id = :i"),
                   {"s": SIGNED, "i": m.id})
        db.execute(text("UPDATE sales_annexes SET sign_state = :s WHERE master_deal_id = :i"),
                   {"s": SIGNED, "i": m.id})
        db.flush()
        db.expire_all()
        assert row()["scans"] is False, "подписанный пакет остался в «ждём сканы»"
        assert not IS.unsigned(db, m)
    finally:
        db.rollback()
        db.close()
