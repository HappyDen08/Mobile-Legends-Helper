import html
import io
import logging
from pathlib import Path

ASSETS_DIR = Path(__file__).parent.parent.parent.parent / "assets" / "heroes_images"

from aiogram import Router, F, Bot

log = logging.getLogger(__name__)
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.keyboards.menu import (
    get_back_keyboard, get_menu_keyboard, get_lane_keyboard,
    get_lane_inline_keyboard, ALL_LANES,
)
from app.bot.states import UserState
from app.db.models.hero import Hero
from app.db.repositories.user import UserRepository
from app.services.build_advisor import get_hero_build, setup_lines
from app.services.cache import cache
from app.services.draft_recognition import recognize_draft
from app.services.recommendation import get_recommendation

router = Router()


# --- Lane selection (inline toggle) ---

@router.message(UserState.draft_select_lane, F.text == "Back to Menu")
async def lane_back(message: Message, state: FSMContext):
    await state.set_state(UserState.menu)
    await message.answer("Main menu:", reply_markup=get_menu_keyboard())


@router.callback_query(UserState.draft_select_lane, F.data.startswith("lane:"))
async def lane_toggle(callback: CallbackQuery, state: FSMContext):
    action = callback.data.split(":", 1)[1]

    if action == "done":
        fsm_data = await state.get_data()
        selected = fsm_data.get("selected_lanes", set())

        if not selected:
            await callback.answer("Select at least one lane, or press Skip.", show_alert=True)
            return

        lanes_list = sorted(selected)
        await state.update_data(selected_lanes=lanes_list)
        await state.set_state(UserState.draft_analysis)

        await callback.message.edit_text(
            f"Lanes: <b>{', '.join(lanes_list)}</b>"
        )
        await callback.message.answer(
            "Now send a screenshot of your draft/pick screen.\n"
            "I'll analyze picks, bans and recommend the best hero for you!",
            reply_markup=get_back_keyboard(),
        )
        await callback.answer()
        return

    if action == "skip":
        await state.update_data(selected_lanes=[])
        await state.set_state(UserState.draft_analysis)

        await callback.message.edit_text("Lanes: <b>any</b>")
        await callback.message.answer(
            "Now send a screenshot of your draft/pick screen.\n"
            "I'll analyze picks, bans and recommend the best hero for you!",
            reply_markup=get_back_keyboard(),
        )
        await callback.answer()
        return

    # Toggle lane
    if action not in ALL_LANES:
        await callback.answer()
        return

    fsm_data = await state.get_data()
    selected = set(fsm_data.get("selected_lanes", []))

    if action in selected:
        selected.discard(action)
    else:
        selected.add(action)

    await state.update_data(selected_lanes=list(selected))

    await callback.message.edit_reply_markup(
        reply_markup=get_lane_inline_keyboard(selected)
    )
    await callback.answer()


# --- Draft analysis ---

@router.message(UserState.draft_analysis, F.text == "Back to Menu")
async def draft_back(message: Message, state: FSMContext):
    await state.set_state(UserState.menu)
    await message.answer("Main menu:", reply_markup=get_menu_keyboard())


@router.message(UserState.draft_analysis, F.photo)
async def draft_photo(message: Message, state: FSMContext, session: AsyncSession, bot: Bot):
    await message.answer("Analyzing draft... Please wait.")

    photo = message.photo[-1]
    file = await bot.download(photo)
    image_bytes = file.read()

    try:
        draft = await recognize_draft(image_bytes)
    except Exception as e:
        log.exception("recognize_draft failed")
        await message.answer(
            "Failed to analyze the screenshot. Please send a clearer image of the draft screen.",
        )
        return

    # Heroes that are shown but not locked yet may still change.
    tentative = set(draft.get("tentative", []))

    def _picks(names: list[str]) -> str:
        return ", ".join(f"{n} (potential)" if n in tentative else n for n in names) or "none"

    allies = _picks(draft.get("allies", []))
    enemies = _picks(draft.get("enemies", []))
    bans = ", ".join(draft.get("bans", [])) or "none"

    # Get selected lanes from FSM
    fsm_data = await state.get_data()
    selected_lanes = fsm_data.get("selected_lanes", [])

    lane_line = f"Your lanes: {', '.join(selected_lanes)}\n" if selected_lanes else ""
    await message.answer(
        f"<b>Draft recognized:</b>\n"
        f"{lane_line}"
        f"Allies: {allies}\n"
        f"Enemies: {enemies}\n"
        f"Bans: {bans}\n\n"
        f"Generating recommendation..."
    )

    user_repo = UserRepository(session)
    user = await user_repo.get_or_create(
        telegram_id=message.from_user.id,
        username=message.from_user.username,
        first_name=message.from_user.first_name,
    )

    # Pass lanes as role hints
    if selected_lanes:
        draft["role_needed"] = selected_lanes

    try:
        rec = await get_recommendation(draft, user.id, session)
    except Exception as e:
        log.exception("get_recommendation failed")
        await message.answer("Failed to generate recommendation. Try again later.")
        return

    hero = rec.get("recommended_hero", "Unknown")
    roles = ", ".join(rec.get("roles", []))
    reasons = rec.get("reasons", [])
    win_prob = rec.get("win_probability")
    score = rec.get("total_score", 0)
    alternatives = rec.get("alternatives", [])

    # Format main recommendation
    lines = [f"<b>Pick: {hero}</b>"]
    if rec.get("outside_pool"):
        lines.insert(0, "None of the heroes you play fits this draft — best overall pick:")
    elif rec.get("personalized") is False:
        lines.insert(
            0,
            "I don't know which heroes you play, so this pick ignores it. "
            "Send your hero stats via <b>My Stats</b> and I'll recommend only heroes you play.\n",
        )
    if roles:
        lines.append(f"Role: {roles}")
    if win_prob is not None:
        lines.append(f"Win probability: {int(win_prob * 100)}%")
    lines.append(f"Score: {score:.2f}")
    lines.append("")

    # Reasons
    if reasons:
        lines.append("<b>Why:</b>")
        for r in reasons:
            prefix = "+" if not r.startswith("Warning") else "!"
            # The reasons can be a model's own words.
            lines.append(f"  {prefix} {html.escape(r, quote=False)}")
        lines.append("")

    # Alternatives
    if alternatives:
        lines.append("<b>Alternatives:</b>")
        for alt in alternatives:
            alt_name = alt.get("hero_name", "?")
            alt_prob = alt.get("win_probability")
            alt_line = f"  {alt_name} (score: {alt.get('total_score', 0):.2f})"
            if alt_prob is not None:
                alt_line += f" | {int(alt_prob * 100)}% win"
            lines.append(alt_line)
            alt_reasons = alt.get("reasons", [])
            if alt_reasons:
                lines.append(f"    {html.escape(alt_reasons[0], quote=False)}")

    # Off-role picks pros use on this lane; they rarely make the top three.
    hidden_pool = rec.get("hidden_pool")
    if hidden_pool:
        lines.append("")
        lines.append("<b>Hidden pool for your lane:</b>")
        lines.append("  " + ", ".join(f"{name} ({share:.0%} of its tournament games)" for name, share in hidden_pool))

    await message.answer("\n".join(lines))

    # Send hero icon
    from aiogram.types import FSInputFile
    hero_obj = cache.get_hero_by_name(hero)
    if hero_obj:
        icon_path = ASSETS_DIR / hero_obj.name / "icon.png"
        if icon_path.exists():
            await message.answer_photo(FSInputFile(icon_path))

    # Send situational build
    if hero_obj:
        build = await get_hero_build(
            session=session,
            hero_id=hero_obj.id,
            enemy_hero_names=draft.get("enemies", []),
            # With several lanes chosen the hero's usual build is the safer guess.
            lane=selected_lanes[0] if len(selected_lanes) == 1 else None,
        )
        if build:
            # Item, spell and emblem names come from Moonton's service.
            def esc(name: str) -> str:
                return html.escape(name, quote=False)

            build_lines = [f"<b>Recommended Build</b> ({build['lane']} lane)"]
            if build["spell"]:
                build_lines.append(f"Spell: {esc(build['spell'])}, emblem: {esc(build['emblem'])}")
            if build["talents"]:
                build_lines.append(f"Talents: {esc(', '.join(build['talents']))}")
            for item in build["core_items"]:
                build_lines.append(f"  • {esc(item['name'])}")
            if build["situational_items"]:
                build_lines.append("\n<b>Situational:</b>")
                for item in build["situational_items"]:
                    build_lines.append(f"  ⚡ {esc(item['name'])} — {item['reason']}")
            if len(build["setups"]) > 1:
                build_lines.append("\n<b>Other setups:</b>")
                build_lines += [f"  • {esc(line)}" for line in setup_lines(build["setups"][1:])]
            await message.answer("\n".join(build_lines))


@router.message(UserState.draft_analysis)
async def draft_invalid(message: Message, state: FSMContext):
    await message.answer("Please send a screenshot of your draft screen, or press 'Back to Menu'.")
