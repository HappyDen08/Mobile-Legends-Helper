import asyncio
import logging
from contextlib import asynccontextmanager

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramNetworkError
from fastapi import FastAPI
from starlette.middleware.sessions import SessionMiddleware

from app.admin.setup import setup_admin
from app.api.chat import router as chat_router
from app.api.chat import set_bot_instance
from app.api.draft import router as draft_router
from app.api.frames import router as frames_router
from app.api.routes import router
from app.bot.bot import create_bot, create_dispatcher
from app.config.settings import settings
from app.db.base import Base, async_session, engine
from app.services.cache import cache

log = logging.getLogger(__name__)


async def _run_bot(bot: Bot, dp: Dispatcher) -> None:
    """The Telegram bot, started again while Telegram cannot be reached:
    the app's API does not depend on it and keeps serving meanwhile."""
    while True:
        try:
            await bot.delete_webhook(drop_pending_updates=True)
            # Asks Telegram who the bot is before polling, which retries by itself.
            await dp.start_polling(bot)
            return
        except TelegramNetworkError:
            log.exception("Telegram cannot be reached; the bot starts again in 30 s, the API keeps working")
            await asyncio.sleep(30)
        except Exception:
            # A task's error is not seen unless told: say why the bot stopped.
            log.exception("The Telegram bot stopped")
            raise


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with async_session() as session:
        await cache.warm(session)

    bot = create_bot()
    dp = create_dispatcher()
    set_bot_instance(bot)

    polling_task = asyncio.create_task(_run_bot(bot, dp))

    yield

    polling_task.cancel()
    await bot.session.close()
    await engine.dispose()


def create_app() -> FastAPI:
    app = FastAPI(title="Mobile Legends Bot", lifespan=lifespan)
    app.include_router(router, prefix="/api")
    app.include_router(draft_router, prefix="/api")
    app.include_router(frames_router, prefix="/api")
    if settings.admin_username and settings.admin_password and settings.admin_secret_key:
        app.add_middleware(SessionMiddleware, secret_key=settings.admin_secret_key)
        app.include_router(chat_router, prefix="/api")
        setup_admin(app)
    else:
        log.warning("ADMIN_USERNAME, ADMIN_PASSWORD or ADMIN_SECRET_KEY is not set; the admin panel is off")
    return app
