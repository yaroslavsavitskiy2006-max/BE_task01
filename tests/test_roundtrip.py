"""Local end-to-end test. Two real HTTP ports, a capture instead of a Telegram account."""

import asyncio
import re
import secrets
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
from aiogram import Bot

from app.bot import Gateway
from app.server import WEBHOOK, client, receiver
from launch import serve


def test_two_live_http_ports():
    async def run():
        bot = Bot("12:" + secrets.token_urlsafe(24))
        send = AsyncMock(return_value=True)
        bot.session.make_request = send
        bot.get_user_profile_photos = AsyncMock(return_value=SimpleNamespace(photos=[]))
        gateway = Gateway(bot)
        gateway.link = "https://t.me/sample_bot?start=login"
        event = {
            "update_id": 108,
            "message": {
                "message_id": 17,
                "date": 1777777777,
                "chat": {"id": 18, "type": "private"},
                "from": {
                    "id": 18,
                    "first_name": "Аня",
                    "last_name": "Тестова",
                    "username": "anna_demo",
                    "is_bot": False,
                },
                "text": "/start",
            },
        }
        try:
            async with serve(receiver(gateway)) as outside, serve(client(gateway)) as inside:
                assert inside != outside
                pub = f"http://127.0.0.1:{outside}"
                local = f"http://127.0.0.1:{inside}"
                async with httpx.AsyncClient(trust_env=False) as http:
                    assert (await http.get(local + "/health")).json()["status"] == "ok"
                    assert (await http.get(local + "/config")).json()["bot_url"] == gateway.link
                    assert (await http.get(pub + "/")).status_code == 404
                    assert (await http.post(local + "/demo/start")).status_code == 404
                    response = await http.post(
                        pub + WEBHOOK,
                        json=event,
                        headers={"X-Telegram-Bot-Api-Secret-Token": gateway.secret},
                    )
                    assert response.status_code == 200
                    pin = re.search(r"\b[0-9]{6}\b", send.await_args.args[1].text)[0]
                    profile = await http.post(
                        local + "/auth", json={"key": pin}, headers={"Origin": local}
                    )
                    assert profile.json()["username"] == "anna_demo"
                    assert profile.json()["last_name"] == "Тестова"
                    assert (await http.post(local + "/auth", json={"key": pin})).status_code == 401
        finally:
            await gateway.close()

    asyncio.run(run())
