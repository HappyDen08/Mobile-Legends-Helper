from aiogram import Router

from app.bot.handlers.start import router as start_router
from app.bot.handlers.menu import router as menu_router
from app.bot.handlers.draft import router as draft_router
from app.bot.handlers.stats import router as stats_router
from app.bot.handlers.match import router as match_router
from app.bot.handlers.heroes import router as heroes_router


def setup_routers() -> Router:
    router = Router()
    router.include_router(start_router)
    router.include_router(draft_router)
    router.include_router(stats_router)
    router.include_router(match_router)
    router.include_router(heroes_router)
    router.include_router(menu_router)  # menu last — it has catch-all handlers
    return router
