from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.keyboards.menu import get_menu_keyboard
from app.bot.states import UserState
from app.db.repositories.user import UserRepository

router = Router()


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, session: AsyncSession):
    repo = UserRepository(session)
    await repo.get_or_create(
        telegram_id=message.from_user.id,
        username=message.from_user.username,
        first_name=message.from_user.first_name,
    )

    await state.set_state(UserState.menu)
    await message.answer(
        f"Welcome to Mobile Legends Bot, {message.from_user.first_name}!\n"
        "Choose an option from the menu below:",
        reply_markup=get_menu_keyboard(),
    )
