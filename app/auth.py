"""One process owns all short-lived codes. Only keyed digests are retained."""

import hashlib
import hmac
import secrets
from collections import deque
from threading import Lock
from time import monotonic

from pydantic import BaseModel, Field


class Login(BaseModel):
    key: str = Field(pattern=r"^[0-9]{6}$", strict=True)


class User(BaseModel):
    id: int
    first_name: str
    last_name: str | None = None
    username: str | None = None
    avatar: str | None = None


class TooManyAttempts(Exception):
    pass


class Codes:
    lifetime = 180

    def __init__(self, clock=monotonic):
        self.clock = clock
        self._salt = secrets.token_bytes(32)
        self._tickets: dict[bytes, tuple[float, User]] = {}
        self._lock = Lock()
        self._misses: deque[float] = deque()

    def _digest(self, key: str):
        return hmac.digest(self._salt, key.encode(), hashlib.sha256)

    def issue(self, user: User) -> str:
        with self._lock:
            now = self.clock()
            previous = set(self._tickets)
            self._tickets = {
                k: (expiry, owner)
                for k, (expiry, owner) in self._tickets.items()
                if expiry > now and owner.id != user.id
            }
            if len(self._tickets) >= 5000:
                raise TooManyAttempts
            while True:
                key = f"{secrets.randbelow(1000000):06d}"
                label = self._digest(key)
                if label not in previous:
                    self._tickets[label] = (now + self.lifetime, user)
                    return key

    def revoke(self, key: str):
        with self._lock:
            self._tickets.pop(self._digest(key), None)

    def auth(self, key: str) -> User | None:
        # Only the local client can reach this endpoint. Check and consume atomically.
        with self._lock:
            now = self.clock()
            while self._misses and self._misses[0] <= now - 60:
                self._misses.popleft()
            if len(self._misses) >= 6:
                raise TooManyAttempts
            ticket = self._tickets.pop(self._digest(key), None)
            if ticket and ticket[0] > now:
                return ticket[1]
            self._misses.append(now)
            return None
