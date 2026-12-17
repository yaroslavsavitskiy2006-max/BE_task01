import asyncio
import io
import re
import secrets
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from fastapi.testclient import TestClient

import launch
from app.auth import Codes, TooManyAttempts, User
from app.bot import Gateway, avatar
from app.server import WEBHOOK, client, receiver

URL = "http://127.0.0.1:8765"
HEADER = "X-Telegram-Bot-Api-Secret-Token"
OWNER = User(id=23, first_name="Тест")


def test_lifetime_and_new_code():
    now = [10.0]
    codes = Codes(lambda: now[0])
    first = codes.issue(OWNER)
    second = codes.issue(OWNER)
    assert first != second and codes.auth(first) is None
    now[0] += 180
    assert codes.auth(second) is None


def test_leading_zeros(monkeypatch):
    monkeypatch.setattr(secrets, "randbelow", lambda n: 9)
    codes = Codes()
    assert codes.issue(OWNER) == "000009"
    assert codes.auth("000009") == OWNER


def test_concurrent_use():
    vault = Codes()
    pin = vault.issue(OWNER)
    with ThreadPoolExecutor(max_workers=5) as executor:
        assert list(executor.map(vault.auth, [pin] * 5)).count(OWNER) == 1


def test_retry_limit():
    clock = [0]
    codes = Codes(lambda: clock[0])
    for _ in range(6):
        assert codes.auth("000000") is None
    with pytest.raises(TooManyAttempts):
        codes.auth("000000")
    clock[0] += 61
    assert codes.auth(codes.issue(OWNER)) == OWNER


def test_local_demo():
    gateway = Gateway()
    with TestClient(client(gateway), base_url=URL) as c:
        assert c.get("/health").json() == {"status": "ok"}
        assert c.get("/config").json()["demo"]
        assert "LoginWindow" in c.get("/").text
        assert c.get("/ui/app.js").status_code == 200
        assert c.post(WEBHOOK).status_code == 404
        key = c.post("/demo/start").json()["key"]
        assert re.fullmatch(r"[0-9]{6}", key)
        response = c.post("/auth", json={"key": key})
        assert response.status_code == 200
        user = response.json()
        assert user["username"] == "alex_demo" and user["last_name"] == "Морозов"
        assert c.get(user["avatar"]).headers["content-type"].startswith("image/svg+xml")
        assert c.post("/auth", json={"key": key}).status_code == 401
        assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("value", ["", "abc123", "123", "１２３４５６", "1234567", None, 123456])
def test_bad_keys(value):
    with TestClient(client(Gateway()), base_url=URL) as c:
        assert c.post("/auth", json={"key": value}).status_code == 422


def test_foreign_origin_and_host():
    with TestClient(client(Gateway()), base_url=URL) as c:
        assert (
            c.post("/demo/start", headers={"Origin": "https://external.invalid"}).status_code == 403
        )
        assert c.get("/health", headers={"Host": "external.invalid"}).status_code == 400


def fake_bot():
    bot = Bot("42:" + secrets.token_urlsafe(24))
    bot.session.make_request = AsyncMock(return_value=True)
    bot.get_user_profile_photos = AsyncMock(return_value=SimpleNamespace(photos=[]))
    return bot


def sample(uid=9, chat="private", command="/start login"):
    return {
        "update_id": uid,
        "message": {
            "message_id": 1,
            "date": 1750000000,
            "chat": {"id": 55, "type": chat},
            "from": {"id": 55, "is_bot": False, "first_name": "Саша"},
            "text": command,
        },
    }


def test_complete_webhook_and_login():
    bot = fake_bot()
    gw = Gateway(bot)
    header = {HEADER: gw.secret}
    with TestClient(receiver(gw)) as public, TestClient(client(gw), base_url=URL) as local:
        assert public.get("/health").status_code == 404
        assert public.post("/auth").status_code == 404
        assert public.get("/openapi.json").status_code == 404
        assert local.post("/demo/start").status_code == 404
        assert public.post(WEBHOOK, json=sample()).status_code == 403
        assert public.post(WEBHOOK, json=sample(), headers={HEADER: "wrong"}).status_code == 403
        assert public.post(WEBHOOK, json={}, headers=header).status_code == 400
        assert public.post(WEBHOOK, json=sample(6, "group"), headers=header).status_code == 200
        assert (
            public.post(
                WEBHOOK, json=sample(7, command="обычный текст"), headers=header
            ).status_code
            == 200
        )
        assert bot.session.make_request.await_count == 0
        for _ in range(2):
            assert public.post(WEBHOOK, json=sample(), headers=header).json() == {"ok": True}
        assert bot.session.make_request.await_count == 1
        send = bot.session.make_request.await_args.args[1]
        assert send.chat_id == 55
        pin = re.search(r"\b[0-9]{6}\b", send.text)[0]
        user = local.post("/auth", json={"key": pin}).json()
        assert user == {
            "id": 55,
            "first_name": "Саша",
            "last_name": None,
            "username": None,
            "avatar": None,
        }
        assert local.post("/auth", json={"key": pin}).status_code == 401


def test_failed_send_allows_same_event_to_be_retried():
    bot = fake_bot()
    gw = Gateway(bot)
    bot.session.make_request.side_effect = [TimeoutError(), True]
    with TestClient(receiver(gw)) as c:
        assert c.post(WEBHOOK, headers={HEADER: gw.secret}, json=sample()).status_code == 503
        pin = re.search(r"\b[0-9]{6}\b", bot.session.make_request.await_args.args[1].text)[0]
        assert gw.codes.auth(pin) is None
        assert c.post(WEBHOOK, headers={HEADER: gw.secret}, json=sample()).status_code == 200


def test_avatar_bytes_and_fallback():
    bot = fake_bot()
    bot.get_user_profile_photos.return_value = SimpleNamespace(
        photos=[[SimpleNamespace(width=320, file_size=10)]]
    )
    bot.download = AsyncMock(return_value=io.BytesIO(b"\xff\xd8\xffjpg"))
    assert asyncio.run(avatar(bot, 55)).startswith("data:image/jpeg;base64,")
    bot.download.side_effect = TimeoutError()
    assert asyncio.run(avatar(bot, 55)) is None


def test_telegram_lifecycle(monkeypatch):
    import ngrok

    tunnel = SimpleNamespace(url=lambda: "https://example.org", close=AsyncMock())
    forward = AsyncMock(return_value=tunnel)
    monkeypatch.setattr(ngrok, "forward", forward)
    monkeypatch.setenv("NGROK_AUTHTOKEN", "local-test")
    monkeypatch.delenv("WEBHOOK_BASE_URL", raising=False)
    bot = fake_bot()
    gw = Gateway(bot)
    bot.get_me = AsyncMock(return_value=SimpleNamespace(username="sample_bot"))
    address = "https://example.org" + WEBHOOK
    bot.get_webhook_info = AsyncMock(
        side_effect=[SimpleNamespace(url=url) for url in ["", address, address]]
    )
    bot.set_webhook = AsyncMock(return_value=True)
    bot.delete_webhook = AsyncMock()

    async def verify():
        async with launch.connect(gw, 8901):
            assert gw.link == "https://t.me/sample_bot?start=login"
            assert bot.set_webhook.await_args.kwargs["url"] == address
            assert bot.set_webhook.await_args.kwargs["secret_token"] == gw.secret

    asyncio.run(verify())
    bot.delete_webhook.assert_awaited_once_with(drop_pending_updates=False)
    tunnel.close.assert_awaited_once()
    assert forward.await_args.args[0] == "http://127.0.0.1:8901"


def test_existing_webhook_preserved():
    bot = fake_bot()
    gw = Gateway(bot)
    bot.get_me = AsyncMock(return_value=SimpleNamespace(username="example_bot"))
    bot.get_webhook_info = AsyncMock(return_value=SimpleNamespace(url="https://example.org/other"))
    bot.set_webhook = AsyncMock()

    async def check():
        async with launch.connect(gw, 8766):
            pytest.fail("unexpectedly replaced an existing webhook")

    with pytest.raises(launch.SetupError):
        asyncio.run(check())
    bot.set_webhook.assert_not_awaited()


def test_malformed_webhook_body_and_size_limit():
    bot = fake_bot()
    gw = Gateway(bot)
    header = {HEADER: gw.secret}
    with TestClient(receiver(gw)) as c:
        assert c.post(WEBHOOK, content="data", headers=header).status_code == 415
        header["Content-Type"] = "application/json"
        assert c.post(WEBHOOK, content="{", headers=header).status_code == 400
        assert c.post(WEBHOOK, content=b" " * 256001, headers=header).status_code == 413


def test_explicit_webhook_url(monkeypatch):
    monkeypatch.setenv("WEBHOOK_BASE_URL", "https://example.org/")
    bot = fake_bot()
    gw = Gateway(bot)
    bot.get_me = AsyncMock(return_value=SimpleNamespace(username="sample_bot"))
    address = "https://example.org" + WEBHOOK
    bot.get_webhook_info = AsyncMock(
        side_effect=[SimpleNamespace(url=url) for url in ["", address, "https://other.invalid"]]
    )
    bot.set_webhook = AsyncMock(return_value=True)
    bot.delete_webhook = AsyncMock()

    async def verify():
        async with launch.connect(gw, 8766):
            assert bot.set_webhook.await_args.kwargs["url"] == address

    asyncio.run(verify())
    bot.delete_webhook.assert_not_awaited()


def test_expired_key_http():
    gateway = Gateway()
    now = [0]
    gateway.codes = Codes(lambda: now[0])
    with TestClient(client(gateway), base_url=URL) as c:
        key = c.post("/demo/start").json()["key"]
        now[0] += 180
        assert c.post("/auth", json={"key": key}).status_code == 401
        for _ in range(5):
            assert c.post("/auth", json={"key": key}).status_code == 401
        assert c.post("/auth", json={"key": key}).status_code == 429
