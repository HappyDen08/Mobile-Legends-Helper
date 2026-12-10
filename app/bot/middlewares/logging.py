from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.fsm.context import FSMContext
from aiogram.types import TelegramObject, Message, CallbackQuery
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.ws_manager import manager
from app.db.models.chat_message import ChatMessage
from app.db.models.user import User
from app.db.models.user_action import UserAction


class ActionLoggingMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        session: AsyncSession = data.get("session")
        if session is None:
            return await handler(event, data)

        telegram_id = None
        action_type = "unknown"
        content = None

        if isinstance(event, Message) and event.from_user:
            telegram_id = event.from_user.id
            if event.text:
                action_type = "message"
                content = event.text
            elif event.photo:
                action_type = "photo"
                content = event.caption
            elif event.document:
                action_type = "document"
                content = event.document.file_name
            elif event.sticker:
                action_type = "sticker"
                content = event.sticker.emoji
            else:
                action_type = "other_message"
        elif isinstance(event, CallbackQuery) and event.from_user:
            telegram_id = event.from_user.id
            action_type = "callback"
            content = event.data

        if telegram_id is None:
            return await handler(event, data)

        result = await session.execute(
            select(User.id).where(User.telegram_id == telegram_id)
        )
        user_id = result.scalar_one_or_none()

        if user_id is not None:
            state: FSMContext = data.get("state")
            current_state = await state.get_state() if state else None

            action = UserAction(
                user_id=user_id,
                action_type=action_type,
                content=content,
                state=current_state,
            )
            session.add(action)

            chat_msg = ChatMessage(
                user_id=user_id,
                telegram_id=telegram_id,
                direction="in",
                content_type=action_type,
                text=content,
            )
            session.add(chat_msg)
            await session.commit()
            await session.refresh(chat_msg)

            await manager.broadcast_new_message(telegram_id, {
                "id": chat_msg.id,
                "direction": "in",
                "content_type": action_type,
                "text": content,
                "created_at": chat_msg.created_at.isoformat(),
            })

        return await handler(event, data)
