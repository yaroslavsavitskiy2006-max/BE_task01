"""The same aiogram router handles Telegram and the local sample update."""

import asyncio
import base64
import logging
import secrets
import time
from collections import deque

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ChatType
from aiogram.filters import CommandStart
from aiogram.types import Message, Update

from .auth import Codes, User


async def avatar(bot: Bot, user_id: int) -> str | None:
    try:
        async with asyncio.timeout(5):
            photos = await bot.get_user_profile_photos(user_id=user_id, limit=1)
            if not photos.photos or not photos.photos[0]:
                return None
            size = min(photos.photos[0], key=lambda s: abs(s.width - 320))
            if size.file_size and size.file_size > 1_000_000:
                return None
            stream = await bot.download(size)
            if not stream:
                return None
            data = stream.read(1_000_001)
            if len(data) <= 1_000_000 and data.startswith(b"\xff\xd8\xff"):
                return "data:image/jpeg;base64," + base64.b64encode(data).decode()
    except Exception:
        # A missing picture must never prevent sign-in. Never print Bot API URLs.
        logging.info("No profile picture available")
    return None


class Gateway:
    def __init__(self, bot: Bot | None = None):
        self.demo = bot is None
        # The local Dispatcher expects a Bot. No network calls are made in demo.
        self.bot = bot if bot is not None else Bot("1:" + secrets.token_urlsafe(24))
        self.secret = secrets.token_urlsafe(32)
        self.codes = Codes()
        self.link: str | None = None
        self.seen: deque[int] = deque(maxlen=4096)
        self.dispatcher = Dispatcher(disable_fsm=True)
        router = Router(name="private_login")
        router.message.register(self.start, CommandStart(), F.chat.type == ChatType.PRIVATE)
        self.dispatcher.include_router(router)
        self.lock = asyncio.Lock()

    async def start(self, message: Message):
        sender = message.from_user
        if not sender or sender.is_bot or message.chat.id != sender.id:
            return
        user = User(
            id=sender.id,
            first_name=sender.first_name,
            last_name=sender.last_name,
            username=sender.username,
        )
        key = self.codes.issue(user)
        if self.demo:
            return key
        try:
            await message.answer(
                f"Парус · Код входа в учебное приложение: {key}\n"
                "Код действует 3 минуты и подходит для одного входа. Никому его не сообщайте.",
                protect_content=True,
            )
        except Exception:
            self.codes.revoke(key)
            raise

    async def dispatch(self, update: Update):
        # Serialize short /start requests to avoid racing two PIN deliveries.
        async with self.lock:
            if update.update_id in self.seen:
                return None
            result = await self.dispatcher.feed_update(self.bot, update)
            self.seen.append(update.update_id)
            return result

    async def demo_start(self):
        if not self.demo:
            raise RuntimeError("Demo is disabled")
        number = secrets.randbits(48)
        update = Update.model_validate(
            {
                "update_id": number,
                "message": {
                    "message_id": 1,
                    "date": int(time.time()),
                    "chat": {"id": 22001, "type": "private"},
                    "from": {
                        "id": 22001,
                        "is_bot": False,
                        "first_name": "Алексей",
                        "last_name": "Морозов",
                        "username": "alex_demo",
                    },
                    "text": "/start",
                },
            },
            context={"bot": self.bot},
        )
        return await self.dispatch(update)

    async def close(self):
        await self.bot.session.close()
