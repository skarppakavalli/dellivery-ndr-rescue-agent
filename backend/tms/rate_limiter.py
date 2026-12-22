import asyncio
import time
from collections import deque
from hashlib import sha256


class Limiter:
    """Shared by all tasks on one event loop. No await inside budget updates."""

    def __init__(self, limit=30, clock=time.monotonic, sleep=asyncio.sleep):
        if not 1 <= limit <= 30:
            raise ValueError("Invalid TMS budget")
        self.limit, self.clock, self.sleep = limit, clock, sleep
        self.windows = {}
        self.cooldowns = {}

    async def acquire(self, token: bytes):
        window = self.windows.setdefault(token, deque())
        while True:
            now = self.clock()
            while window and window[0] <= now - 60:
                window.popleft()
            ready = self.cooldowns.get(token, now)
            if len(window) >= self.limit:
                ready = max(ready, window[0] + 60)
            if ready <= now:
                window.append(now)
                return
            await self.sleep(ready - now)

    def cooldown(self, token: bytes, seconds: float):
        self.cooldowns[token] = max(self.cooldowns.get(token, 0), self.clock() + seconds)


def fingerprint(key: str) -> bytes:
    return sha256(key.encode()).digest()
