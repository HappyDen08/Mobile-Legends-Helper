from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from sqladmin import Admin

from app.admin.auth import AdminAuth
from app.admin.views import (
    BuildAdmin,
    HeroAdmin,
    HeroCounterAdmin,
    HeroSynergyAdmin,
    ItemAdmin,
    UserActionAdmin,
    UserAdmin,
    UserHeroStatsAdmin,
)
from app.config.settings import settings
from app.db.base import engine

TEMPLATES_DIR = Path(__file__).parent / "templates"


def setup_admin(app: FastAPI) -> Admin:
    authentication_backend = AdminAuth(secret_key=settings.admin_secret_key)
    admin = Admin(
        app,
        engine,
        title="MLBB Admin",
        authentication_backend=authentication_backend,
    )
    admin.add_view(UserAdmin)
    admin.add_view(UserActionAdmin)
    admin.add_view(HeroAdmin)
    admin.add_view(HeroCounterAdmin)
    admin.add_view(HeroSynergyAdmin)
    admin.add_view(ItemAdmin)
    admin.add_view(BuildAdmin)
    admin.add_view(UserHeroStatsAdmin)

    @app.get("/admin/chat", response_class=HTMLResponse)
    async def admin_chat(request: Request):
        token = request.session.get("token")
        if token != "authenticated":
            return HTMLResponse(status_code=302, headers={"Location": "/admin/login"})
        html = (TEMPLATES_DIR / "chat.html").read_text()
        return HTMLResponse(content=html)

    return admin
