from aiogram import Bot
from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.auth import admin_only
from app.api.ws_manager import manager
from app.db.base import get_session
from app.db.models.chat_message import ChatMessage
from app.db.models.user import User

# Telegram conversations: for the admin panel only.
router = APIRouter(dependencies=[Depends(admin_only)])

_bot_instance: Bot | None = None


def set_bot_instance(bot: Bot):
    global _bot_instance
    _bot_instance = bot


def get_bot() -> Bot:
    return _bot_instance


class SendMessageRequest(BaseModel):
    telegram_id: int
    text: str


@router.get("/chats/users")
async def get_chat_users(session: AsyncSession = Depends(get_session)):
    stmt = (
        select(
            User.id,
            User.telegram_id,
            User.username,
            User.first_name,
            User.is_banned,
        )
        .order_by(User.id.desc())
    )
    result = await session.execute(stmt)
    users = []
    for row in result.all():
        unread_stmt = select(ChatMessage.id).where(
            ChatMessage.telegram_id == row.telegram_id,
            ChatMessage.direction == "in",
            ChatMessage.is_read == False,
        )
        unread_result = await session.execute(unread_stmt)
        unread_count = len(unread_result.all())

        users.append({
            "id": row.id,
            "telegram_id": row.telegram_id,
            "username": row.username,
            "first_name": row.first_name,
            "is_banned": row.is_banned,
            "unread": unread_count,
        })
    return users


@router.get("/chats/{telegram_id}/messages")
async def get_chat_messages(
    telegram_id: int,
    limit: int = 50,
    offset: int = 0,
    session: AsyncSession = Depends(get_session),
):
    stmt = (
        select(ChatMessage)
        .where(ChatMessage.telegram_id == telegram_id)
        .order_by(ChatMessage.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    result = await session.execute(stmt)
    messages = result.scalars().all()

    await session.execute(
        update(ChatMessage)
        .where(
            ChatMessage.telegram_id == telegram_id,
            ChatMessage.direction == "in",
            ChatMessage.is_read == False,
        )
        .values(is_read=True)
    )
    await session.commit()

    return [
        {
            "id": m.id,
            "direction": m.direction,
            "content_type": m.content_type,
            "text": m.text,
            "created_at": m.created_at.isoformat(),
        }
        for m in reversed(messages)
    ]


@router.post("/chats/send")
async def send_message_to_user(
    req: SendMessageRequest,
    session: AsyncSession = Depends(get_session),
):
    bot = get_bot()
    if bot is None:
        return {"error": "Bot not initialized"}

    await bot.send_message(chat_id=req.telegram_id, text=req.text)

    result = await session.execute(
        select(User.id).where(User.telegram_id == req.telegram_id)
    )
    user_id = result.scalar_one_or_none()

    msg = ChatMessage(
        user_id=user_id or 0,
        telegram_id=req.telegram_id,
        direction="out",
        content_type="text",
        text=req.text,
    )
    session.add(msg)
    await session.commit()
    await session.refresh(msg)

    data = {
        "id": msg.id,
        "direction": "out",
        "content_type": "text",
        "text": req.text,
        "created_at": msg.created_at.isoformat(),
    }
    await manager.broadcast_new_message(req.telegram_id, data)

    return {"ok": True}


@router.websocket("/ws/chat/{telegram_id}")
async def ws_chat(websocket: WebSocket, telegram_id: int):
    await manager.connect(websocket, telegram_id)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket, telegram_id)
