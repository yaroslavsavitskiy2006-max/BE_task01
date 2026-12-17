"""The local client and the tunneled receiver deliberately use different ports."""

import hmac
import json
import mimetypes
from pathlib import Path

from aiogram.types import Update
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .auth import Login, TooManyAttempts, User
from .bot import Gateway, avatar

BASE = Path(__file__).resolve().parents[1]
WEBHOOK = "/telegram/webhook"


def receiver(gateway: Gateway):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)

    @app.post(WEBHOOK)
    async def webhook(request: Request):
        header = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if gateway.demo or not hmac.compare_digest(header.encode(), gateway.secret.encode()):
            raise HTTPException(403)
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            raise HTTPException(415)
        data = bytearray()
        async for part in request.stream():
            if len(data) + len(part) > 256_000:
                raise HTTPException(413)
            data.extend(part)
        try:
            update = Update.model_validate(json.loads(data), context={"bot": gateway.bot})
        except (ValidationError, ValueError, UnicodeError, RecursionError):
            raise HTTPException(400, "Invalid update") from None
        try:
            await gateway.dispatch(update)
        except Exception:
            raise HTTPException(503, "Delivery failed") from None
        return {"ok": True}

    return app


def client(gateway: Gateway):
    # Windows registry may associate .js with text/plain, which breaks nosniff.
    for suffix, mime in [
        (".js", "text/javascript"),
        (".css", "text/css"),
        (".svg", "image/svg+xml"),
        (".ttf", "font/ttf"),
    ]:
        mimetypes.add_type(mime, suffix)
    app = FastAPI(title="Парус · BE_task01", docs_url=None, redoc_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.middleware("http")
    async def local(request: Request, call_next):
        origin = request.headers.get("origin")
        if request.method == "POST" and origin and origin != str(request.base_url).rstrip("/"):
            return JSONResponse({"detail": "Чужой источник запроса"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; "
            "form-action 'self'; object-src 'none'; base-uri 'none'"
        )
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.exception_handler(RequestValidationError)
    async def bad_input(request, exc):
        return JSONResponse({"detail": "Введите шесть цифр."}, status_code=422)

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/config")
    async def config():
        return {
            "demo": gateway.demo,
            "bot_url": gateway.link,
            "ttl": gateway.codes.lifetime,
        }

    @app.post("/auth")
    async def auth(body: Login) -> User:
        try:
            user = gateway.codes.auth(body.key)
        except TooManyAttempts:
            raise HTTPException(429, "Много попыток. Подождите минуту.") from None
        if not user:
            raise HTTPException(401, "Код неверный или устарел. Запросите новый у бота.")
        user.avatar = "/ui/avatar.svg" if gateway.demo else await avatar(gateway.bot, user.id)
        return user

    if gateway.demo:

        @app.post("/demo/start")
        async def sample():
            return {"key": await gateway.demo_start()}

    @app.get("/")
    async def login():
        return FileResponse(BASE / "client" / "index.html")

    app.mount("/ui", StaticFiles(directory=BASE / "client"))
    return app
