import html
import logging

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.keyboards.menu import get_menu_keyboard
from app.bot.states import UserState
from app.services.build_advisor import setup_lines
from app.services.item_model import advise_with_model
from app.services.match_recognition import recognize_match

router = Router()
log = logging.getLogger(__name__)


def _line(player: dict) -> str:
    hero = player["hero"] + ("" if player["hero_sure"] else " (?)")
    kda = "/".join("?" if player[k] is None else str(player[k]) for k in ("kills", "deaths", "assists"))
    gold = "?" if player["gold"] is None else player["gold"]
    # Names come from icon file names; one with "&" or "<" would break the HTML.
    return html.escape(f"{hero} — {kda}, {gold} gold\n    {', '.join(player['items']) or 'no items'}", quote=False)


@router.message(UserState.match_state, F.text == "Back to Menu")
async def match_back(message: Message, state: FSMContext):
    await state.set_state(UserState.menu)
    await message.answer("Main menu:", reply_markup=get_menu_keyboard())


def _advice_text(advice: dict | None, hero_sure: bool) -> str:
    if advice is None:
        return "No item advice: I couldn't tell your row, or I have no builds for your hero."

    # Hero and item names come from Moonton's service.
    def esc(text: str) -> str:
        return html.escape(text, quote=False)

    lines = []
    if not hero_sure:
        lines.append(esc(f"I'm not sure your hero is {advice['hero']} — the advice assumes it.") + "\n")
    if advice["note"]:
        lines.append(f"<i>{esc(advice['note'])}</i>")
    if advice["next"]:
        lines.append(f"<b>Next item: {esc(advice['next']['name'])}</b>")
        lines += [esc(f"  • {reason}") for reason in advice["next"].get("reasons", [advice["next"]["reason"]])]
        lines.append(f"<i>{esc(advice['next']['effect'])}</i>")
        if advice["sell"]:
            lines.append(f"<b>Slots full: sell {esc(advice['sell']['name'])}</b> — {esc(advice['sell']['reason'])}")
    else:
        lines.append("The core is done and I see no item to add against this enemy team.")
    core = " → ".join(name + (" (have)" if have else "") for name, have in advice["core"])
    lines.append(esc(f"{advice['hero']}, {advice['lane']} lane build: {core}"))
    full = ", ".join(name + (" (have)" if have else "") for name, have in advice["full"])
    lines += ["", "<b>Full build:</b> " + esc(full + ("" if advice["boots"] else " + boots"))]
    if advice["toughness"]:
        lines += ["", esc(advice["toughness"])]
    if advice["situational"]:
        lines += ["", "<b>Against this enemy team:</b>"]
        for s in advice["situational"]:
            lines += [esc(f"  • {s['name']} — {s['reason']}"), f"    <i>{esc(s['effect'])}</i>"]
    if advice["setups"]:
        lines += ["", "<b>Setups on this lane:</b>"]
        lines += [esc(f"  • {line}") for line in setup_lines(advice["setups"])]
    return "\n".join(lines)


@router.message(UserState.match_state, F.photo)
async def match_photo(message: Message, bot: Bot, session: AsyncSession):
    file = await bot.download(message.photo[-1])
    try:
        match = await recognize_match(file.read())
    except Exception:
        log.exception("recognize_match failed")
        await message.answer("Failed to read the screenshot. Try again.")
        return
    if match is None:
        await message.answer("I can't find the scoreboard. Open it in the match and send the Equipment tab.")
        return

    players, you = match["players"], match["you"]
    lines = ["<b>Match state</b> — what I read, check it. (?) marks a hero I'm not sure about.", ""]
    if you is None:
        lines.append("I couldn't tell which row is yours.")
    else:
        own = players[you]
        lines += [f"<b>You:</b> {_line(own)}", f"    Spell: {own['spell'] or 'not readable (on cooldown?)'}"]
    lines += ["", "<b>Allies</b>"] + [_line(p) for i, p in enumerate(players[:5]) if i != you]
    lines += ["", "<b>Enemies</b>"] + [_line(p) for p in players[5:]]
    await message.answer("\n".join(lines))
    advice = await advise_with_model(session, match)
    await message.answer(_advice_text(advice, you is None or players[you]["hero_sure"]))


@router.message(UserState.match_state)
async def match_invalid(message: Message):
    await message.answer("Please send a screenshot of the in-game scoreboard, or press 'Back to Menu'.")
