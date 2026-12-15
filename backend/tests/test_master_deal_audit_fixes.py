# -*- coding: utf-8 -*-
"""Находки аудита 20.10.2026 — каждая красным тестом до правки."""
import inspect

import pytest

from app.master_deal import status as ST


class _M:
    def __init__(self, status="выставление", channel="бумага"):
        self.id, self.code, self.status, self.channel, self.updated_at = 1, "M-T", status, channel, None
        self.signed_by_us_at = self.signed_by_us_by = self.sent_at = self.sent_by = None
        self.track_no = self.docs_closed_at = self.docs_closed_by = None


class _U:
    id = 7
    role = type("R", (), {"key": "role_8", "is_master": False})()


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(ST, "channel_of", lambda db, m: m.channel)


def test_scope_checked_before_every_write():
    """Каждая пишущая ручка мастер-сделки проверяет ВСЕ сделки пакета до записи (иначе запись проходит, а ответ — 403)."""
    from app.routers import master_deals as R
    for route in R.router.routes:
        if not (route.methods & {"PUT", "POST", "DELETE"}) or route.path.endswith("/preview") or route.path.startswith("/deal/"):
            continue
        src = inspect.getsource(route.endpoint)
        assert "_master_rw(" in src, f"{route.path}: пакет берётся без полной проверки области"


def test_scan_upload_only_for_paper_doc_already_at_client():
    """Скан подписанного — к бумажному документу, ушедшему клиенту (02.11.2026: по документу, а не по статусу пакета)."""
    from types import SimpleNamespace as NS
    from app.master_deal import files as F
    from app.master_deal.service import MasterError
    for st, ch in (("выпущен", None), ("согласован", None), ("подписан у нас", "бумага"), ("выставлен", "ЭДО")):
        with pytest.raises(MasterError) as e:
            F.check_upload_allowed(None, NS(sign_state=st, sign_channel=ch))
        assert e.value.status == 409
    F.check_upload_allowed(None, NS(sign_state="выставлен", sign_channel="бумага"))
    F.check_upload_allowed(None, NS(sign_state="подписан", sign_channel="бумага"))      # замена скана


def test_media_type_from_extension_not_client():
    from app.master_deal import files as F
    assert F.media_type("скан.PDF") == "application/pdf" and F.media_type("x.jpg") == "image/jpeg"


def test_bridge_updates_only_planned_and_isolates_failures():
    from app.master_deal import bridge as BR
    src = inspect.getsource(BR.sync_kit)
    assert "!= PLANNED" in src, "мост меняет только операцию в статусе «план поступлений» — правки бухгалтера не затирает"
    assert "begin_nested" in inspect.getsource(BR.sync_package), "сбой одного комплекта не должен ломать сессию"


def test_autostop_isolates_each_placement():
    from app.prio import autostop as AS
    src = inspect.getsource(AS.run)
    assert "begin_nested" in src or src.count("try:") >= 1 and "_deal_of" in src.split("try:")[1], \
        "сбой одной площадки (нет сделки, сверка упала) не роняет прогон"


def test_package_view_returns_full_event_log(monkeypatch):
    """Журнал пакета в карточке/расхлопе — не обрезан до 3/10 записей (15.12.2026, M-0073: 35 событий)."""
    from sqlalchemy import text
    from app.database import SessionLocal
    from app.master_deal import status as ST
    from app.master_deal.models import MasterDeal
    from app.models import User
    from app.routers import master_deals as R
    monkeypatch.setattr(ST, "channel_of", lambda db, m: "ЭДО")
    db = SessionLocal()
    try:
        m = db.query(MasterDeal).order_by(MasterDeal.id).first()
        admin = db.query(User).filter(User.is_active == 1).order_by(User.id).first()
        if m is None or admin is None:
            pytest.skip("на стенде нет мастер-сделки/пользователя")
        for i in range(15):
            db.execute(text("""INSERT INTO audit_log (action, entity_type, entity_id, details, user_name)
                               VALUES ('test_event', 'master_deal', :m, :d, 'Тест')"""),
                       {"m": m.id, "d": f"{m.code}: тестовое событие {i + 1}"})
        db.flush()
        events = R._view(db, m, admin)["events"]
        assert len(events) >= 15, "журнал пакета обрезан — расхлоп/карточка не увидят все события"
        assert events[0]["what"] == "тестовое событие 15", "журнал должен идти от новых к старым"
    finally:
        db.rollback()
        db.close()
