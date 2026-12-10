import secrets

from fastapi import HTTPException
from sqladmin.authentication import AuthenticationBackend
from starlette.requests import HTTPConnection, Request

from app.config.settings import settings


class AdminAuth(AuthenticationBackend):
    async def login(self, request: Request) -> bool:
        form = await request.form()
        username = str(form.get("username", ""))
        password = str(form.get("password", ""))

        # Both compared every time, so the answer time does not tell which one was wrong.
        user_ok = secrets.compare_digest(username.encode(), settings.admin_username.encode())
        password_ok = secrets.compare_digest(password.encode(), settings.admin_password.encode())
        if user_ok and password_ok:
            request.session.update({"token": "authenticated"})
            return True
        return False

    async def logout(self, request: Request) -> bool:
        request.session.clear()
        return True

    async def authenticate(self, request: Request) -> bool:
        token = request.session.get("token")
        return token == "authenticated"


def admin_only(connection: HTTPConnection) -> None:
    """For routes outside the panel: they read the panel's session cookie,
    which create_app makes readable on the whole app."""
    if connection.session.get("token") != "authenticated":
        raise HTTPException(401, "admin login required")
