# -*- coding: utf-8 -*-
"""Клиент Диадока: OIDC refresh без секретов в конфиге, транспорт на моке (без сети)."""
import httpx
import pytest

from app.edo import client as C


def _clear(monkeypatch, tmp_path):
    for k in C.ENV + ("DIADOC_REFRESH_FILE",):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DIADOC_REFRESH_FILE", str(tmp_path / "refresh"))


def test_config_reports_missing_without_secrets(monkeypatch, tmp_path):
    _clear(monkeypatch, tmp_path)
    monkeypatch.setenv("DIADOC_CLIENT_SECRET", "s3cr3t-value")
    cfg = C.config()
    assert cfg["configured"] is False
    assert "DIADOC_CLIENT_ID" in cfg["missing"]
    assert "s3cr3t-value" not in str(cfg), "значение секрета не отдаём"


def test_client_needs_config(monkeypatch, tmp_path):
    _clear(monkeypatch, tmp_path)
    with pytest.raises(C.EdoError) as e:
        C.DiadokClient()
    assert e.value.status == 503 and "DIADOC_CLIENT_ID" in e.value.message


def test_refresh_auth_and_bearer_call(monkeypatch, tmp_path):
    _clear(monkeypatch, tmp_path)
    monkeypatch.setenv("DIADOC_CLIENT_ID", "cid")
    monkeypatch.setenv("DIADOC_CLIENT_SECRET", "csecret")
    monkeypatch.setenv("DIADOC_REFRESH_TOKEN", "old-refresh")
    monkeypatch.setenv("DIADOC_BOX_ID", "box")
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host != "identity.kontur.ru":
            assert request.headers.get("accept") == "application/json", "без Accept API отдаёт protobuf"
        seen.append((request.method, str(request.url), request.headers.get("authorization"), request.content))
        if request.url.host == "identity.kontur.ru" and request.url.path == "/connect/token":
            return httpx.Response(200, json={"access_token": "tok", "refresh_token": "new-refresh", "expires_in": 86400})
        return httpx.Response(200, json={"ok": True})

    client = C.DiadokClient(transport=httpx.MockTransport(handler))
    assert client.get_message("m1") == {"ok": True}
    assert seen[0][0] == "POST" and seen[0][1].startswith(C.TOKEN_URL)
    body = seen[0][3].decode()
    assert "grant_type=refresh_token" in body and "client_secret=csecret" in body
    assert "/V3/GetMessage?" in seen[1][1]
    assert seen[1][2] == "Bearer tok"
    assert (tmp_path / "refresh").read_text() == "new-refresh"


def test_resolve_box_from_my_organizations(monkeypatch, tmp_path):
    _clear(monkeypatch, tmp_path)
    monkeypatch.setenv("DIADOC_CLIENT_ID", "cid")
    monkeypatch.setenv("DIADOC_CLIENT_SECRET", "csecret")
    monkeypatch.setenv("DIADOC_REFRESH_TOKEN", "r")
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.host == "identity.kontur.ru":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        return httpx.Response(200, json={"Organizations": [{"Boxes": [{"BoxId": "b1"}]}]})

    client = C.DiadokClient(transport=httpx.MockTransport(handler))
    assert client.resolve_box() == "b1"
    assert "/GetMyOrganizations" in seen
