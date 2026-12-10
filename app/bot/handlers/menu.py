from pathlib import Path

from aiogram import Router, F
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, FSInputFile
from sqlalchemy.ext.asyncio import AsyncSession

EXAMPLES_DIR = Path(__file__).parent.parent.parent.parent / "assets" / "examples"

from app.bot.keyboards.menu import get_back_keyboard, get_menu_keyboard, get_lane_keyboard, get_lane_inline_keyboard
from app.bot.states import UserState
from app.db.repositories.user import UserRepository
from app.db.repositories.user_hero_stats import UserHeroStatsRepository
from app.services.analytics.recommender import MIN_PLAYER_MATCHES, MIN_SEASON_MATCHES

router = Router()


@router.message(UserState.menu, F.text == "Draft Analysis")
async def menu_draft(message: Message, state: FSMContext):
    await state.set_state(UserState.draft_select_lane)
    await state.update_data(selected_lanes=set())

    # Show example screenshot so user knows what to send
    example = EXAMPLES_DIR / "draft_example.jpg"
    if example.exists():
        await message.answer_photo(
            FSInputFile(example),
            caption=(
                "<b>Draft Analysis</b>\n\n"
                "📸 Send a screenshot like this — the hero selection screen during draft phase.\n\n"
                "Make sure the screen shows:\n"
                "  • Your team's picked heroes (left panel)\n"
                "  • Enemy team's picked heroes (right panel)\n"
                "  • Banned heroes (top bar with ✖)\n\n"
                "First, select your lane(s):"
            ),
            reply_markup=get_lane_keyboard(),
        )
    else:
        await message.answer(
            "<b>Draft Analysis</b>\n\n"
            "📸 <b>How to use:</b> Open the hero selection screen during draft phase "
            "and take a screenshot. Make sure your team (left) and enemy team (right) picks are visible, "
            "as well as the ban bar at the top.\n\n"
            "First, select your lane(s):",
            reply_markup=get_lane_keyboard(),
        )
    await message.answer("Lanes:", reply_markup=get_lane_inline_keyboard())


@router.message(UserState.menu, F.text == "My Stats")
async def menu_stats(message: Message, state: FSMContext):
    await state.set_state(UserState.stats_upload)

    example = EXAMPLES_DIR / "stats_example_all_seasons.jpg"
    if example.exists():
        await message.answer_photo(
            FSInputFile(example),
            caption=(
                "<b>Hero Stats Upload</b>\n\n"
                "📸 Send a screenshot like this — go to:\n"
                "<b>Profile → Battlefield → Favorite</b>\n"
                "Both tabs work: the <b>All Seasons</b> cards and the <b>Current Season</b> table.\n\n"
                "I'll read your match counts and win rates and recommend only heroes you play: "
                f"{MIN_PLAYER_MATCHES}+ matches overall or {MIN_SEASON_MATCHES}+ this season.\n\n"
                "You can send multiple screenshots (scroll down for more heroes)."
            ),
            reply_markup=get_back_keyboard(),
        )
    else:
        await message.answer(
            "<b>Hero Stats Upload</b>\n\n"
            "📸 <b>How to get the screenshot:</b>\n"
            "Go to <b>Profile → Battlefield → Favorite</b> in MLBB.\n"
            "Take a screenshot of the <b>All Seasons</b> cards or the <b>Current Season</b> table.\n\n"
            "I'll recommend only heroes you play: "
            f"{MIN_PLAYER_MATCHES}+ matches overall or {MIN_SEASON_MATCHES}+ this season.\n"
            "You can send multiple screenshots (scroll down for more heroes).",
            reply_markup=get_back_keyboard(),
        )


@router.message(UserState.menu, F.text == "Match State")
async def menu_match(message: Message, state: FSMContext):
    await state.set_state(UserState.match_state)
    await message.answer(
        "<b>Match State</b>\n\n"
        "📸 During a match open the scoreboard and send a screenshot of its "
        "<b>Equipment</b> tab — both teams with K/D/A, gold and items.\n\n"
        "For now I only read the table and show what I see; item advice comes next.",
        reply_markup=get_back_keyboard(),
    )


@router.message(UserState.menu, F.text == "Heroes")
async def menu_heroes(message: Message, state: FSMContext):
    await state.set_state(UserState.hero_info)
    await message.answer(
        "<b>Hero Database</b>\n\n"
        "Type a hero name to see details, counter picks, synergies and builds.",
        reply_markup=get_back_keyboard(),
    )


@router.message(UserState.menu, F.text == "Profile")
async def menu_profile(message: Message, state: FSMContext, session: AsyncSession):
    user_repo = UserRepository(session)
    user = await user_repo.get_or_create(
        telegram_id=message.from_user.id,
        username=message.from_user.username,
        first_name=message.from_user.first_name,
    )

    stats_repo = UserHeroStatsRepository(session)
    user_stats = await stats_repo.get_user_stats(user.id)

    text = (
        f"<b>Profile</b>\n\n"
        f"Name: {user.first_name or 'N/A'}\n"
        f"Username: @{user.username or 'N/A'}\n"
        f"Heroes tracked: {len(user_stats)}\n"
    )

    if user_stats:
        text += "\n<b>Top 5 Heroes:</b>\n"
        for s in user_stats[:5]:
            text += f"  {s['hero_name']} - {s['winrate']:.1f}% WR ({s['matches']} games)\n"

    await message.answer(text)


@router.message(UserState.menu, F.text == "Settings")
async def menu_settings(message: Message, state: FSMContext):
    await message.answer("Settings section - coming soon!")


@router.message(UserState.menu)
async def menu_unknown(message: Message, state: FSMContext):
    await message.answer("Please use the menu buttons below.", reply_markup=get_menu_keyboard())
