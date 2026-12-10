import html
import logging

from aiogram import Router, F, Bot
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.keyboards.menu import get_back_keyboard, get_menu_keyboard
from app.bot.states import UserState
from app.db.repositories.user import UserRepository
from app.services.player_stats import save_hero_stats
from app.services.stats_recognition import recognize_stats

router = Router()
log = logging.getLogger(__name__)


@router.message(UserState.stats_upload, F.text == "Back to Menu")
async def stats_back(message: Message, state: FSMContext):
    await state.set_state(UserState.menu)
    await message.answer("Main menu:", reply_markup=get_menu_keyboard())


@router.message(UserState.stats_upload, F.photo)
async def stats_photo(message: Message, state: FSMContext, session: AsyncSession, bot: Bot):
    # In an album every photo gets its result; a "please wait" before each
    # of them would only double the messages.
    if not message.media_group_id:
        await message.answer("Analyzing your hero stats... Please wait.")

    photo = message.photo[-1]
    file = await bot.download(photo)
    image_bytes = file.read()

    try:
        data = await recognize_stats(image_bytes)
    except Exception:
        log.exception("recognize_stats failed")
        await message.answer(
            "Failed to analyze the screenshot. Please send a clearer image of your hero stats."
        )
        return

    heroes = data["heroes"]
    if not heroes:
        await message.answer(
            "No hero stats read. Send the Favorite Heroes screen: the <b>Current Season</b> table "
            "or the <b>All Seasons</b> cards (those need the game in English)."
        )
        return

    user_repo = UserRepository(session)
    user = await user_repo.get_or_create(
        telegram_id=message.from_user.id,
        username=message.from_user.username,
        first_name=message.from_user.first_name,
    )

    rows, not_found = await save_hero_stats(session, user.id, data)
    saved = [f"{row['hero']} — {row['matches']} matches, {row['winrate']}%" for row in rows]

    period = "Current season" if data["season"] else "All seasons"
    text = f"<b>Stats updated!</b>\n{period}, saved: {len(saved)} heroes\n" + "\n".join(saved)
    if not_found:
        text += f"\nNot recognized: {html.escape(', '.join(not_found))}"
    if data["unread"]:
        text += f"\nCould not read {data['unread']} hero(es) reliably — send that screenshot again."
    text += "\n\n📸 Send another screenshot to add more heroes, or press <b>Back to Menu</b>."

    await message.answer(text)


@router.message(UserState.stats_upload)
async def stats_invalid(message: Message, state: FSMContext):
    await message.answer("Please send a screenshot of your hero statistics, or press 'Back to Menu'.")
