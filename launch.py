"""Start the classroom client and its local API. Telegram is strictly opt-in."""

import argparse
import asyncio
import contextlib
import getpass
import os
import re
import socket
import sys
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.utils.token import TokenValidationError

from app.bot import Gateway
from app.server import WEBHOOK, client, receiver

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"


class SetupError(Exception):
    pass


class LocalServer(uvicorn.Server):
    # asyncio.run manages Ctrl+C for both servers in this process.
    def capture_signals(self):
        return contextlib.nullcontext()


@contextlib.asynccontextmanager
async def serve(app, port=0):
    with socket.socket() as sock:
        try:
            sock.bind((HOST, port))
        except OSError:
            if not port:
                raise
            sock.bind((HOST, 0))
        port = sock.getsockname()[1]
        server = LocalServer(
            uvicorn.Config(
                app,
                host=HOST,
                port=port,
                proxy_headers=False,
                access_log=False,
                log_level="error",
                ws="none",
                server_header=False,
                timeout_graceful_shutdown=8,
            )
        )
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(15):
                while not server.started:
                    if task.done():
                        await task
                        raise SetupError("Не удалось запустить локальный сервер.")
                    await asyncio.sleep(0.025)
            yield port
        finally:
            server.should_exit = True
            await task


def credential(name, prompt):
    value = os.environ.get(name) or getpass.getpass(prompt)
    if not value.strip():
        raise SetupError("Пустое значение. Для пробы без ключей откройте Start.cmd.")
    return value.strip()


def validate_url(url):
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
    ):
        raise SetupError("Укажите базовый адрес HTTPS без пути.")
    return url.rstrip("/")


@contextlib.asynccontextmanager
async def connect(gateway, port):
    """Own only the webhook we registered. No pending updates are discarded."""
    bot = gateway.bot
    try:
        me = await bot.get_me()
        info = await bot.get_webhook_info()
    except Exception:
        raise SetupError("Telegram недоступен. Проверьте подключение и токен бота.") from None
    if not me.username or not re.fullmatch(r"[a-zA-Z0-9_]+", me.username):
        raise SetupError("У бота нет корректного имени.")
    if info.url:
        raise SetupError(
            "У этого бота уже настроен вебхук. Используйте отдельного учебного бота. См. README.md."
        )
    gateway.link = f"https://t.me/{me.username}?start=login"
    tunnel = None
    public = os.getenv("WEBHOOK_BASE_URL")
    if not public:
        token = credential("NGROK_AUTHTOKEN", "Authtoken из личного кабинета ngrok (ввод скрыт): ")
        print("Подключаю ngrok только к приёмнику вебхуков…", flush=True)
        try:
            import ngrok

            async with asyncio.timeout(30):
                tunnel = await ngrok.forward(f"http://{HOST}:{port}", authtoken=token)
                public = tunnel.url()
        except Exception:
            raise SetupError(
                "Не удалось подключить ngrok. Проверьте authtoken, сеть и доступность сервиса."
            ) from None
    address = ""
    registered = False
    try:
        address = validate_url(public) + WEBHOOK
        try:
            registered = await bot.set_webhook(
                url=address,
                secret_token=gateway.secret,
                allowed_updates=["message"],
                max_connections=4,
            )
            if not registered or (await bot.get_webhook_info()).url != address:
                raise SetupError("Telegram не подтвердил вебхук.")
        except Exception:
            raise SetupError(
                "Telegram не принял вебхук. Проверьте публичный HTTPS-адрес."
            ) from None
        print(f"Бот @{me.username} подключён. Команда для получения кода — /start.", flush=True)
        yield
    finally:
        if registered:
            try:
                if (await bot.get_webhook_info()).url == address:
                    await bot.delete_webhook(drop_pending_updates=False)
            except Exception:
                print("Не удалось подтвердить отключение вебхука. См. README.md.")
        if tunnel is not None:
            with contextlib.suppress(Exception):
                await tunnel.close()


async def show(url, browser):
    print(f"Парус  •  {url}", flush=True)
    packaged = ROOT / "electron" / "electron.exe"
    npm = ROOT / "node_modules" / ".bin" / ("electron.cmd" if os.name == "nt" else "electron")
    executable = packaged if packaged.is_file() else npm
    if not browser and executable.is_file():
        try:
            env = {
                k: v
                for k, v in os.environ.items()
                if k
                not in {"BOT_TOKEN", "NGROK_AUTHTOKEN", "WEBHOOK_BASE_URL", "ELECTRON_RUN_AS_NODE"}
            }
            proc = await asyncio.create_subprocess_exec(
                str(executable), str(ROOT), url, cwd=ROOT, env=env
            )
            if await proc.wait() == 0:
                return
        except OSError:
            pass
        print("Открою запасной вариант в браузере.")
    with contextlib.suppress(Exception):
        await asyncio.to_thread(webbrowser.open, url)
    print("Оставьте это окно открытым. Чтобы остановить сервер, нажмите Enter.", flush=True)
    await asyncio.to_thread(sys.stdin.readline)


async def main(telegram, browser):
    if telegram:
        print("Режим Telegram. Используйте отдельного учебного бота. Ключи не сохраняются.")
        token = credential("BOT_TOKEN", "Токен бота из @BotFather (ввод скрыт): ")
        try:
            bot = Bot(token, session=AiohttpSession(timeout=12))
        except TokenValidationError:
            raise SetupError("Неверный формат токена BotFather.") from None
        gateway = Gateway(bot)
    else:
        gateway = Gateway()
        print("Деморежим. Локальный бот и вымышленный профиль. Интернет не нужен.")
    async with contextlib.AsyncExitStack() as stack:
        stack.push_async_callback(gateway.close)
        if telegram:
            fixed = 8766 if os.getenv("WEBHOOK_BASE_URL") else 0
            receiver_port = await stack.enter_async_context(serve(receiver(gateway), fixed))
            if fixed and receiver_port != fixed:
                raise SetupError("Порт 8766 занят. Освободите его для своего HTTPS-туннеля.")
            await stack.enter_async_context(connect(gateway, receiver_port))
        port = await stack.enter_async_context(serve(client(gateway), 8765))
        await show(f"http://{HOST}:{port}/", browser)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--telegram", action="store_true")
    parser.add_argument("--browser", action="store_true")
    options = parser.parse_args()
    try:
        asyncio.run(main(options.telegram, options.browser))
    except KeyboardInterrupt:
        pass
    except SetupError as error:
        print(error)
        sys.exit(1)
    except Exception as error:
        print("Запуск прерван.", type(error).__name__, "Инструкции есть в README.md.")
        sys.exit(1)
