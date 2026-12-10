from sqladmin import ModelView

from app.db.models.build import Build
from app.db.models.hero import Hero
from app.db.models.hero_counter import HeroCounter
from app.db.models.hero_synergy import HeroSynergy
from app.db.models.item import Item
from app.db.models.user import User
from app.db.models.user_action import UserAction
from app.db.models.user_hero_stats import UserHeroStats


class UserAdmin(ModelView, model=User):
    column_list = [
        User.id,
        User.telegram_id,
        User.username,
        User.first_name,
        User.is_banned,
        User.ban_reason,
        User.created_at,
    ]
    column_searchable_list = [User.username, User.first_name, User.telegram_id]
    column_sortable_list = [User.id, User.telegram_id, User.is_banned, User.created_at]
    column_default_sort = ("id", True)
    form_include_pk = False
    form_columns = [User.username, User.first_name, User.is_banned, User.ban_reason]
    column_labels = {
        User.is_banned: "Banned",
        User.ban_reason: "Ban Reason",
    }
    name = "User"
    name_plural = "Users"
    icon = "fa-solid fa-user"


class UserActionAdmin(ModelView, model=UserAction):
    column_list = [
        UserAction.id,
        UserAction.user_id,
        UserAction.action_type,
        UserAction.content,
        UserAction.state,
        UserAction.created_at,
    ]
    column_searchable_list = [UserAction.content, UserAction.action_type]
    column_sortable_list = [UserAction.id, UserAction.action_type, UserAction.created_at]
    column_default_sort = ("id", True)
    column_labels = {
        UserAction.action_type: "Type",
        UserAction.content: "Content / Data",
        UserAction.state: "Bot State",
    }
    can_create = False
    can_edit = False
    can_delete = False
    name = "Action Log"
    name_plural = "Action Logs"
    icon = "fa-solid fa-list"


class HeroAdmin(ModelView, model=Hero):
    column_list = [Hero.id, Hero.name, Hero.role, Hero.lane_recc, Hero.updated_at]
    column_searchable_list = [Hero.name]
    column_sortable_list = [Hero.id, Hero.name, Hero.updated_at]
    column_default_sort = ("name", False)
    name = "Hero"
    name_plural = "Heroes"
    icon = "fa-solid fa-mask"


class HeroCounterAdmin(ModelView, model=HeroCounter):
    column_list = [HeroCounter.id, HeroCounter.hero_id, HeroCounter.counter_hero_id, HeroCounter.effectiveness]
    column_sortable_list = [HeroCounter.id, HeroCounter.effectiveness]
    column_default_sort = ("effectiveness", True)
    name = "Counter Pick"
    name_plural = "Counter Picks"
    icon = "fa-solid fa-shield-halved"


class HeroSynergyAdmin(ModelView, model=HeroSynergy):
    column_list = [HeroSynergy.id, HeroSynergy.hero_id, HeroSynergy.synergy_hero_id, HeroSynergy.score]
    column_sortable_list = [HeroSynergy.id, HeroSynergy.score]
    column_default_sort = ("score", True)
    name = "Synergy"
    name_plural = "Synergies"
    icon = "fa-solid fa-handshake"


class ItemAdmin(ModelView, model=Item):
    column_list = [Item.id, Item.name, Item.category, Item.price]
    column_searchable_list = [Item.name, Item.category]
    column_sortable_list = [Item.id, Item.name, Item.category, Item.price]
    column_default_sort = ("name", False)
    name = "Item"
    name_plural = "Items"
    icon = "fa-solid fa-wand-sparkles"


class BuildAdmin(ModelView, model=Build):
    column_list = [Build.id, Build.hero_id, Build.name, Build.build_type, Build.spell]
    column_searchable_list = [Build.name, Build.build_type]
    column_sortable_list = [Build.id, Build.name, Build.build_type]
    column_default_sort = ("id", True)
    name = "Build"
    name_plural = "Builds"
    icon = "fa-solid fa-hammer"


class UserHeroStatsAdmin(ModelView, model=UserHeroStats):
    column_list = [
        UserHeroStats.id,
        UserHeroStats.user_id,
        UserHeroStats.hero_id,
        UserHeroStats.matches,
        UserHeroStats.winrate,
        UserHeroStats.grade,
        UserHeroStats.updated_at,
    ]
    column_sortable_list = [UserHeroStats.id, UserHeroStats.matches, UserHeroStats.winrate]
    column_default_sort = ("id", True)
    can_create = False
    can_edit = False
    can_delete = False
    name = "User Hero Stats"
    name_plural = "User Hero Stats"
    icon = "fa-solid fa-chart-bar"
