import time
from collections import defaultdict
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from app.config import settings


class ThrottleMiddleware(BaseMiddleware):
    def __init__(
        self,
        rate_limit: float = None,
        max_messages: int = None,
        window: float = None,
    ):
        super().__init__()
        self.rate_limit = rate_limit or settings.throttle_rate_limit
        self.max_messages = max_messages or settings.throttle_max_messages
        self.window = window or settings.throttle_window
        self._timestamps: Dict[int, list[float]] = defaultdict(list)
        self._warned: Dict[int, float] = {}
        self._albums: Dict[int, str | None] = {}

    def _cleanup(self, user_id: int, now: float):
        self._timestamps[user_id] = [
            t for t in self._timestamps[user_id] if now - t < self.window
        ]

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        user_id = None
        if isinstance(event, (Message, CallbackQuery)) and event.from_user:
            user_id = event.from_user.id

        if user_id is None:
            return await handler(event, data)

        # An album reaches the bot as one message per photo within the same
        # instant. To the user it is a single message, so only its first
        # photo is counted; Telegram caps an album at ten.
        album = getattr(event, "media_group_id", None)
        if album and album == self._albums.get(user_id):
            return await handler(event, data)

        now = time.monotonic()
        self._cleanup(user_id, now)

        timestamps = self._timestamps[user_id]

        if timestamps and (now - timestamps[-1]) < self.rate_limit:
            await self._warn(event, user_id, now)
            return

        if len(timestamps) >= self.max_messages:
            await self._warn(event, user_id, now)
            return

        timestamps.append(now)
        self._albums[user_id] = album
        return await handler(event, data)

    async def _warn(self, event: TelegramObject, user_id: int, now: float):
        last_warn = self._warned.get(user_id, 0)
        if now - last_warn < 5:
            return

        self._warned[user_id] = now
        text = f"Too many requests. Please wait {int(self.window)}s."

        if isinstance(event, Message):
            await event.answer(text)
        elif isinstance(event, CallbackQuery):
            await event.answer(text, show_alert=True)
