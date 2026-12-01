# -*- coding: utf-8 -*-
"""Кнопка «Обновить» в премодерации (владелец 01.12.2026): ручка `POST /api/premod/sync`.

Доступ — ромб ◆ `sync` в праве «Трафики · Премодерация» (владелец: «доп. функционал в рамках
страницы, отдельным ромбом»). Уровень «редактирование» его НЕ даёт: кнопка не ставит вердикт,
но дёргает внешний кабинет, поэтому выдаётся отдельно и снимается отдельно.

Приборы:
· ромб включён → 200 и счётчики (SSP подменён — сеть в тестах закрыта);
· есть только «редактирование» → 403, кабинет SSP не трогаем;
· без прав → 403; админ → всегда 200;
· второй одновременный клик → 409, а не второй обход кабинета;
· кабинет не настроен → 409 с понятным текстом;
· запись в SSP по-прежнему запрещена — это стережёт `test_premod_demo_readonly`.
"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

import app.model_registry  # noqa: F401
from app.database import SessionLocal
from app.main import app
from app.premod import ssp
from app.premod import sync as PS
from app.routers import premod as R
from app.routers.auth import get_current_user

STATS = {"seen": 121, "new": 1, "refetched": 0, "failed": 0}
SECTION = "traffic_premod"


class _Role:
    def __init__(self, key):
        self.key, self.id = key, None


class _User:
    def __init__(self, key, role_id=None):
        self.id, self.name, self.email = None, "test", "t@t"
        self.role, self.role_id, self.consent_accepted_at = _Role(key), role_id, True


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
    if R._SYNC_LOCK.locked():          # тест «уже идёт» держит замок сам — снимаем, иначе он утащит соседей
        R._SYNC_LOCK.release()


def _role_with(where: str):
    """Реальный role_id по условию на права — прибор проверяет ту же строку, что и прод."""
    db = SessionLocal()
    try:
        return db.execute(text(f"SELECT rp.role_id FROM role_permissions rp WHERE {where} "
                               "ORDER BY rp.role_id LIMIT 1")).scalar()
    finally:
        db.close()


def _set_flag(role_id, column, value):
    db = SessionLocal()
    try:
        db.execute(text(f"UPDATE role_permissions SET {column} = :v WHERE role_id = :r AND section = :s"),
                   {"v": value, "r": role_id, "s": SECTION})
        db.commit()
    finally:
        db.close()


@pytest.fixture
def diamond_on():
    """Роль с «редактированием» премодерации, у которой на время теста включён ромб ◆ `can_sync`.
    Прежнее значение возвращаем — прибор не оставляет следов."""
    role_id = _role_with(f"rp.section = '{SECTION}' AND rp.can_edit = 1")
    assert role_id, "в базе нет роли с редактированием премодерации — прибору нечего выдавать"
    db = SessionLocal()
    before = db.execute(text(f"SELECT can_sync FROM role_permissions WHERE role_id = :r AND section = '{SECTION}'"),
                        {"r": role_id}).scalar()
    db.close()
    _set_flag(role_id, "can_sync", 1)
    try:
        yield role_id
    finally:
        _set_flag(role_id, "can_sync", before or 0)


def test_diamond_sync_allows_the_button(client, diamond_on, monkeypatch):
    monkeypatch.setattr(ssp, "configured", lambda: True)
    monkeypatch.setattr(PS, "sync", lambda db: dict(STATS))
    app.dependency_overrides[get_current_user] = lambda: _User("traffic", diamond_on)

    r = client.post("/api/premod/sync")
    assert r.status_code == 200, r.text
    assert r.json()["stats"] == STATS


def test_edit_level_alone_is_not_enough(client, monkeypatch):
    """Права решать по креативам для кнопки НЕ хватает — ромб ◆ отдельный."""
    role_id = _role_with(f"rp.section = '{SECTION}' AND rp.can_edit = 1 "
                         "AND coalesce(rp.can_sync, 0) = 0")
    assert role_id, "нет роли «редактирование без ромба» — прибор проверять нечего"
    called = []
    monkeypatch.setattr(ssp, "configured", lambda: True)
    monkeypatch.setattr(PS, "sync", lambda db: called.append(1) or dict(STATS))
    app.dependency_overrides[get_current_user] = lambda: _User("traffic", role_id)

    r = client.post("/api/premod/sync")
    assert r.status_code == 403
    assert called == [], "без ромба кабинет SSP не трогаем"


def test_role_without_rights_is_refused(client, monkeypatch):
    monkeypatch.setattr(ssp, "configured", lambda: True)
    called = []
    monkeypatch.setattr(PS, "sync", lambda db: called.append(1) or dict(STATS))
    app.dependency_overrides[get_current_user] = lambda: _User("viewer", -1)   # роли -1 нет: прав ноль

    assert client.post("/api/premod/sync").status_code == 403
    assert called == []


def test_admin_always_may(client, monkeypatch):
    monkeypatch.setattr(ssp, "configured", lambda: True)
    monkeypatch.setattr(PS, "sync", lambda db: dict(STATS))
    app.dependency_overrides[get_current_user] = lambda: _User("admin")

    assert client.post("/api/premod/sync").status_code == 200


def test_second_click_does_not_pull_twice(client, diamond_on, monkeypatch):
    calls = []
    monkeypatch.setattr(ssp, "configured", lambda: True)
    monkeypatch.setattr(PS, "sync", lambda db: calls.append(1) or dict(STATS))
    app.dependency_overrides[get_current_user] = lambda: _User("traffic", diamond_on)

    assert R._SYNC_LOCK.acquire(blocking=False)       # изображаем идущий сбор
    try:
        r = client.post("/api/premod/sync")
        assert r.status_code == 409 and "уже идёт" in r.json()["detail"]
        assert calls == [], "второй клик не должен трогать кабинет SSP"
    finally:
        R._SYNC_LOCK.release()


def test_unconfigured_cabinet_is_reported(client, diamond_on, monkeypatch):
    monkeypatch.setattr(ssp, "configured", lambda: False)
    called = []
    monkeypatch.setattr(PS, "sync", lambda db: called.append(1) or {})
    app.dependency_overrides[get_current_user] = lambda: _User("traffic", diamond_on)

    r = client.post("/api/premod/sync")
    assert r.status_code == 409 and "не настроен" in r.json()["detail"]
    assert called == []
