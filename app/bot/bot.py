from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage, SimpleEventIsolation

from app.bot.handlers import setup_routers
from app.bot.middlewares.ban import BanMiddleware
from app.bot.middlewares.db import DbSessionMiddleware
from app.bot.middlewares.logging import ActionLoggingMiddleware
from app.bot.middlewares.throttle import ThrottleMiddleware
from app.config import settings
from app.db.base import async_session


def create_bot() -> Bot:
    return Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


def create_dispatcher() -> Dispatcher:
    # One user's messages are handled one at a time: the photos of an album
    # arrive together and must not run their OCR all at once.
    dp = Dispatcher(storage=MemoryStorage(), events_isolation=SimpleEventIsolation())
    dp.update.middleware(DbSessionMiddleware(session_pool=async_session))
    dp.message.middleware(ThrottleMiddleware())
    dp.callback_query.middleware(ThrottleMiddleware())
    dp.message.middleware(BanMiddleware())
    dp.callback_query.middleware(BanMiddleware())
    dp.message.middleware(ActionLoggingMiddleware())
    dp.callback_query.middleware(ActionLoggingMiddleware())
    dp.include_router(setup_routers())
    return dp
