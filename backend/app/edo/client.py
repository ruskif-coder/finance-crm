# -*- coding: utf-8 -*-
"""Клиент Диадока (этап 1, шаг 2): OIDC refresh, черновик, чтение статусов, удаление черновика.

Авторизация — OpenID Connect Refresh Token Flow (Client ID + Client Secret + refresh_token → access_token).
Client Credentials Flow Диадоку не подходит. Ключи только из окружения; refresh-токен после ротации сохраняется
в файл, чтобы рестарт не терял новое значение. В логи и документы секреты не попадают.
"""
import os
import time
from typing import Any, Dict, Optional

import httpx

DEFAULT_URL = "https://diadoc-api.kontur.ru"
TOKEN_URL = "https://identity.kontur.ru/connect/token"
TIMEOUT = 20.0
ENV = ("DIADOC_API_URL", "DIADOC_CLIENT_ID", "DIADOC_CLIENT_SECRET", "DIADOC_REFRESH_TOKEN", "DIADOC_BOX_ID")
REFRESH_FILE = os.getenv("DIADOC_REFRESH_FILE", "/app/uploads/edo/refresh_token")


class EdoError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _env(name: str) -> str:
    return (os.getenv(name) or "").strip()


def _read_refresh() -> str:
    """Файл важнее env: после первого обмена Диадок выдаёт новый refresh, и старый в .env уже недействителен."""
    path = os.getenv("DIADOC_REFRESH_FILE", REFRESH_FILE)
    try:
        with open(path, encoding="utf-8") as fh:
            saved = fh.read().strip()
        if saved:
            return saved
    except OSError:
        pass
    return (os.getenv("DIADOC_REFRESH_TOKEN") or "").strip()


def _save_refresh(token: str) -> None:
    if not token:
        return
    path = os.getenv("DIADOC_REFRESH_FILE", REFRESH_FILE)
    try:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(token)
    except OSError:
        pass                       # не роняем запрос из-за прав на файл; токен останется в памяти


def config() -> dict:
    """Что настроено. Секреты не отдаём: только имена недостающих переменных."""
    url = (os.getenv("DIADOC_API_URL") or "").strip()
    client_id = (os.getenv("DIADOC_CLIENT_ID") or "").strip()
    secret = (os.getenv("DIADOC_CLIENT_SECRET") or "").strip()
    box = (os.getenv("DIADOC_BOX_ID") or "").strip()
    vals = {"DIADOC_API_URL": url, "DIADOC_CLIENT_ID": client_id, "DIADOC_CLIENT_SECRET": secret,
            "DIADOC_REFRESH_TOKEN": _read_refresh(), "DIADOC_BOX_ID": box}
    missing = [k for k in ENV[1:] if k != "DIADOC_BOX_ID" and not vals[k]]
    return {"configured": not missing, "missing": missing, "url": vals["DIADOC_API_URL"] or DEFAULT_URL,
            "box_id": vals["DIADOC_BOX_ID"] or None}


class DiadokClient:
    """Тонкая обёртка над HTTP API. `transport` — подмена для тестов (httpx.MockTransport)."""

    def __init__(self, transport: Optional[httpx.BaseTransport] = None, timeout: float = TIMEOUT):
        cfg = config()
        if not cfg["configured"]:
            raise EdoError(503, "Диадок не настроен: нет " + ", ".join(cfg["missing"]))
        self.url = cfg["url"].rstrip("/")
        self.box_id = cfg["box_id"]
        self._client_id = (os.getenv("DIADOC_CLIENT_ID") or "").strip()
        self._client_secret = (os.getenv("DIADOC_CLIENT_SECRET") or "").strip()
        self._refresh = _read_refresh()
        self._transport = transport
        self._timeout = timeout
        self._token: Optional[str] = None
        self._expires_at = 0.0
        self._box: Optional[str] = None

    def _http(self) -> httpx.Client:
        kwargs = {"timeout": self._timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    def authenticate(self) -> str:
        """Refresh Token Flow: identity.kontur.ru → access_token + новый refresh_token."""
        if not self._refresh:
            raise EdoError(503, "Диадок: нет refresh-токена")
        with self._http() as c:
            r = c.post(TOKEN_URL, data={"grant_type": "refresh_token", "client_id": self._client_id,
                                        "client_secret": self._client_secret, "refresh_token": self._refresh})
        if r.status_code != 200:
            raise EdoError(r.status_code, f"Диадок: авторизация не прошла ({r.status_code})")
        data = r.json() or {}
        token = data.get("access_token")
        if not token:
            raise EdoError(502, "Диадок: в ответе авторизации нет access_token")
        self._token = token
        self._expires_at = time.time() + max(int(data.get("expires_in") or 0), 60)
        new_refresh = data.get("refresh_token")
        if new_refresh and new_refresh != self._refresh:
            self._refresh = new_refresh
            _save_refresh(new_refresh)
        return token

    def _headers(self) -> dict:
        if not self._token or time.time() >= self._expires_at - 60:
            self.authenticate()
        # Без Accept API отвечает protobuf: тогда r.json() тихо даёт {} и «нет организаций».
        return {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}

    def _call(self, method: str, path: str, *, params: Optional[dict] = None, json: Optional[dict] = None) -> dict:
        from app.edo import api_log as AL
        for attempt in range(2):
            timer = AL.Timer()
            try:
                with self._http() as c:
                    r = c.request(method, f"{self.url}{path}", params=params or {}, json=json, headers=self._headers())
            except Exception as e:  # noqa: BLE001 — сеть/таймаут тоже должен быть в журнале
                AL.write(method, path, duration_ms=timer.ms(), request={"params": params, "body": json}, error=str(e))
                raise
            body = None
            try:
                body = r.json()
            except ValueError:
                body = r.text[:2000] if r.text else None
            AL.write(method, path, status=r.status_code, duration_ms=timer.ms(),
                     request={"params": params, "body": json}, response=body,
                     error=None if r.status_code < 400 else (r.text or f"HTTP {r.status_code}")[:2000],
                     message_id=(body.get("MessageId") if isinstance(body, dict) else None))
            if r.status_code == 401 and attempt == 0:
                self._token = None
                continue
            if r.status_code >= 400:
                raise EdoError(r.status_code, f"Диадок {path}: {r.status_code}")
            return body or {}
        raise EdoError(401, "Диадок: авторизация не прошла")

    def my_organizations(self) -> list:
        data = self._call("GET", "/GetMyOrganizations")
        return data.get("Organizations") or []

    def resolve_box(self) -> str:
        """Ящик отправителя: из env или первый ящик первой своей организации (один раз на клиент)."""
        if self._box:
            return self._box
        if self.box_id:
            self._box = self.box_id
            return self._box
        for org in self.my_organizations():
            boxes = org.get("Boxes") or []
            if boxes and boxes[0].get("BoxId"):
                self._box = boxes[0]["BoxId"]
                return self._box
        raise EdoError(422, "Диадок: у пользователя нет ящика")

    def organizations_by_inn(self, inn: str, kpp: Optional[str] = None) -> list:
        params = {"inn": inn}
        if kpp:
            params["kpp"] = kpp
        data = self._call("GET", "/GetOrganizationsByInnKpp", params=params)
        return data.get("Organizations") or []

    def counteragents(self, query: str) -> list:
        """Контрагенты ящика по ИНН/названию. `myBoxId` — GUID, не полный BoxId."""
        box = self.resolve_box()
        guid = box.split("@", 1)[0]
        data = self._call("GET", "/V3/GetCounteragents",
                          params={"myBoxId": guid, "query": query, "pageSize": 100})
        return data.get("Counteragents") or []

    def recipient_box(self, inn: str, kpp: Optional[str] = None) -> Optional[str]:
        """Ящик получателя: сначала из контрагентов (там бывает не тот ящик, что в справочнике организаций).
        КПП в Диадоке может быть головного юрлица, а в договоре — обособленного: тогда ищем по ИНН."""
        fallback = []
        for c in self.counteragents(inn):
            org = c.get("Organization") or {}
            if org.get("Inn") != inn:
                continue
            if c.get("CurrentStatus") != "IsMyCounteragent":
                continue
            boxes = org.get("Boxes") or []
            box = boxes[0].get("BoxId") if boxes else None
            if not box:
                continue
            if not kpp or org.get("Kpp") in (None, kpp):
                return box
            fallback.append(box)
        if fallback:                      # КПП не совпал (обособленное подразделение) — ИНН тот же
            return fallback[0]
        for org in self.organizations_by_inn(inn):
            boxes = org.get("Boxes") or []
            if boxes and boxes[0].get("BoxId"):
                return boxes[0]["BoxId"]
        return None

    def post_message(self, payload: Dict[str, Any], operation_id: Optional[str] = None) -> dict:
        params = {"boxId": self.resolve_box()}
        if operation_id:
            params["operationId"] = operation_id
        return self._call("POST", "/V3/PostMessage", params=params, json=payload)

    def get_message(self, message_id: str, entity_id: Optional[str] = None) -> dict:
        params = {"boxId": self.resolve_box(), "messageId": message_id}
        if entity_id:
            params["entityId"] = entity_id
        return self._call("GET", "/V3/GetMessage", params=params)

    def get_events(self, after_index_key: Optional[str] = None) -> dict:
        params = {"boxId": self.resolve_box()}
        if after_index_key:
            params["afterIndexKey"] = after_index_key
        return self._call("GET", "/V3/GetDocflowEvents", params=params)

    def recycle_draft(self, message_id: str) -> dict:
        """Черновик: POST /RecycleDraft?boxId=<GUID>&draftId=<message_id>, без тела."""
        box = self.resolve_box()
        return self._call("POST", "/RecycleDraft",
                          params={"boxId": box.split("@", 1)[0], "draftId": message_id})

    def post_patch(self, payload: Dict[str, Any]) -> dict:
        return self._call("POST", "/V3/PostMessagePatch", params={"boxId": self.resolve_box()}, json=payload)

    def generate_revocation_request_xml(self, message_id: str, attachment_id: str, comment: str = "") -> str:
        """V2/GenerateRevocationRequestXml: XML предложения об аннулировании (подписывает человек)."""
        return self._call("POST", "/V2/GenerateRevocationRequestXml",
                          params={"boxId": self.resolve_box(), "messageId": message_id,
                                  "attachmentId": attachment_id, "contentTypeId": "revocation_request_02"},
                          json={"Comment": (comment or "")[:500]})

    def post_revocation(self, message_id: str, parent_entity_id: str, content_b64: str,
                        signature_b64: str) -> dict:
        """PostMessagePatch с уже подписанным XML предложения об аннулировании."""
        return self.post_patch({"BoxId": self.resolve_box(), "MessageId": message_id,
                                "RevocationRequests": [{"ParentEntityId": parent_entity_id,
                                                        "SignedContent": {"Content": content_b64,
                                                                          "Signature": signature_b64}}]})
