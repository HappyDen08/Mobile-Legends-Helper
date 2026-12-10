from aiogram.types import (
    ReplyKeyboardMarkup,
    KeyboardButton,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)


def get_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Draft Analysis"), KeyboardButton(text="My Stats")],
            [KeyboardButton(text="Match State"), KeyboardButton(text="Heroes")],
            [KeyboardButton(text="Profile")],
            [KeyboardButton(text="Settings")],
        ],
        resize_keyboard=True,
    )


def get_back_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="Back to Menu")]],
        resize_keyboard=True,
    )


ALL_LANES = ["Mid", "Jungle", "Gold", "Exp", "Roam"]


def get_lane_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Back to Menu")],
        ],
        resize_keyboard=True,
    )


def get_lane_inline_keyboard(selected: set[str] | None = None) -> InlineKeyboardMarkup:
    selected = selected or set()
    buttons = []
    row = []
    for lane in ALL_LANES:
        label = f"[x] {lane}" if lane in selected else lane
        row.append(InlineKeyboardButton(text=label, callback_data=f"lane:{lane}"))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)

    buttons.append([
        InlineKeyboardButton(text="Done", callback_data="lane:done"),
        InlineKeyboardButton(text="Skip", callback_data="lane:skip"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def get_hero_detail_keyboard(hero_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Counter Picks", callback_data=f"hero_counters:{hero_id}"),
                InlineKeyboardButton(text="Synergies", callback_data=f"hero_synergies:{hero_id}"),
            ],
            [
                InlineKeyboardButton(text="Builds", callback_data=f"hero_builds:{hero_id}"),
                InlineKeyboardButton(text="Skills", callback_data=f"hero_skills:{hero_id}"),
            ],
        ]
    )
