from aiogram.fsm.state import State, StatesGroup


class UserState(StatesGroup):
    start = State()
    menu = State()
    draft_select_lane = State()
    draft_analysis = State()
    stats_upload = State()
    match_state = State()
    hero_info = State()
    hero_info_detail = State()
