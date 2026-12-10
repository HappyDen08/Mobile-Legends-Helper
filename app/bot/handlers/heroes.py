import html

from aiogram import Router, F
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.keyboards.menu import get_back_keyboard, get_menu_keyboard, get_hero_detail_keyboard
from app.bot.states import UserState
from app.db.repositories.hero import HeroRepository
from app.services.build_advisor import setup_lines
from app.services.cache import cache

router = Router()


@router.message(UserState.hero_info, F.text == "Back to Menu")
async def heroes_back(message: Message, state: FSMContext):
    await state.set_state(UserState.menu)
    await message.answer("Main menu:", reply_markup=get_menu_keyboard())


@router.message(UserState.hero_info, F.text)
async def hero_search(message: Message, state: FSMContext, session: AsyncSession):
    hero = cache.get_hero_by_name(message.text.strip())

    if hero is None:
        await message.answer(
            f"Hero '<b>{message.text}</b>' not found.\n"
            "Please type the exact hero name (e.g. Fanny, Chou, Ling)."
        )
        return

    roles = ", ".join(hero.role) if hero.role else "N/A"
    lanes = ", ".join(hero.lane_recc) if hero.lane_recc else "N/A"
    text = (
        f"<b>{hero.name}</b>\n"
        f"Role: {roles}\n"
        f"Lane: {lanes}"
    )

    await state.set_state(UserState.hero_info_detail)
    await state.update_data(hero_id=hero.id)
    await message.answer(text, reply_markup=get_hero_detail_keyboard(hero.id))


@router.message(UserState.hero_info_detail, F.text == "Back to Menu")
async def hero_detail_back(message: Message, state: FSMContext):
    await state.set_state(UserState.menu)
    await message.answer("Main menu:", reply_markup=get_menu_keyboard())


@router.callback_query(F.data.startswith("hero_counters:"))
async def hero_counters_cb(callback: CallbackQuery, session: AsyncSession):
    hero_id = int(callback.data.split(":")[1])
    hero_repo = HeroRepository(session)
    counters = await hero_repo.get_counters([hero_id])

    if not counters:
        await callback.answer("No counter data available.", show_alert=True)
        return

    lines = [f"<b>Counter Picks:</b>"]
    for c in counters[:10]:
        lines.append(f"  {c['counter_hero']} - effectiveness: {c['effectiveness']}/10")
        if c.get("notes"):
            lines.append(f"    {c['notes']}")

    await callback.message.answer("\n".join(lines))
    await callback.answer()


@router.callback_query(F.data.startswith("hero_synergies:"))
async def hero_synergies_cb(callback: CallbackQuery, session: AsyncSession):
    hero_id = int(callback.data.split(":")[1])
    hero_repo = HeroRepository(session)
    synergies = await hero_repo.get_synergies([hero_id])

    if not synergies:
        await callback.answer("No synergy data available.", show_alert=True)
        return

    lines = [f"<b>Best Synergies:</b>"]
    for s in synergies[:10]:
        lines.append(f"  {s['synergy_hero']} - score: {s['score']}/10")
        if s.get("notes"):
            lines.append(f"    {s['notes']}")

    await callback.message.answer("\n".join(lines))
    await callback.answer()


@router.callback_query(F.data.startswith("hero_builds:"))
async def hero_builds_cb(callback: CallbackQuery, session: AsyncSession):
    hero_id = int(callback.data.split(":")[1])
    hero_repo = HeroRepository(session)
    builds = await hero_repo.get_builds(hero_id)

    if not builds:
        await callback.answer("No builds available.", show_alert=True)
        return

    # Item, spell and talent names come from Moonton's service.
    def esc(text: str) -> str:
        return html.escape(text, quote=False)

    item_name = {item.id: item.name for item in await hero_repo.get_all_items()}
    hero = cache.get_hero_by_id(hero_id)
    lines = [f"<b>{esc(hero.name)} — builds by lane</b>"] if hero else []
    # The hero's main lane first.
    for build in sorted(builds, key=lambda b: b.build_type != "standard"):
        core = " → ".join(item_name[i] for i in build.items["core"])
        lines += [
            "",
            f"<b>{esc(build.name)} lane</b>" + (" (main)" if build.build_type == "standard" else ""),
            esc(f"{core} — {build.notes}" if build.notes else core),
        ]
        lines += [esc(f"  • {line}") for line in setup_lines(build.setups or [])]

    await callback.message.answer("\n".join(lines))
    await callback.answer()


@router.callback_query(F.data.startswith("hero_skills:"))
async def hero_skills_cb(callback: CallbackQuery, session: AsyncSession):
    hero_id = int(callback.data.split(":")[1])
    hero = cache.get_hero_by_id(hero_id)

    if not hero or not hero.skills:
        await callback.answer("No skill data available.", show_alert=True)
        return

    lines = [f"<b>{hero.name} - Skills:</b>"]

    for skill in hero.skills:
        headline = skill.get("mw_headline", "")
        name = skill.get("skill_name", "N/A")
        desc = skill.get("text_between_hr_and_skill_terms", "").strip()
        cooldown = skill.get("cooldown", "")
        mana = skill.get("mana_cost", "")

        lines.append(f"\n<b>{headline}: {name}</b>")
        if desc:
            lines.append(desc)
        if cooldown:
            lines.append(f"Cooldown: {cooldown}s")
        if mana:
            lines.append(f"Mana: {mana}")

    await callback.message.answer("\n".join(lines))
    await callback.answer()


@router.message(UserState.hero_info)
async def hero_info_fallback(message: Message, state: FSMContext):
    await message.answer("Type a hero name to search, or press 'Back to Menu'.")
