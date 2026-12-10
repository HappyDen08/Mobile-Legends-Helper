"""
In-memory cache for heroes and items.

Loads all heroes and items from the DB once at startup,
provides fast lookups by name/id without hitting the database.
Call `warm()` during app startup after tables are created.
"""

import asyncio
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.hero import Hero
from app.db.models.item import Item


@dataclass
class CacheStore:
    heroes_by_id: dict[int, Hero] = field(default_factory=dict)
    heroes_by_name: dict[str, Hero] = field(default_factory=dict)
    items_by_id: dict[int, Item] = field(default_factory=dict)
    items_by_name: dict[str, Item] = field(default_factory=dict)
    _ready: asyncio.Event = field(default_factory=asyncio.Event)

    async def warm(self, session: AsyncSession) -> None:
        heroes = (await session.execute(select(Hero))).scalars().all()
        for h in heroes:
            self.heroes_by_id[h.id] = h
            self.heroes_by_name[h.name.lower()] = h

        items = (await session.execute(select(Item))).scalars().all()
        for i in items:
            self.items_by_id[i.id] = i
            self.items_by_name[i.name.lower()] = i

        self._ready.set()
        print(f"Cache warmed: {len(heroes)} heroes, {len(items)} items")

    async def wait_ready(self) -> None:
        await self._ready.wait()

    def get_hero_by_name(self, name: str) -> Hero | None:
        return self.heroes_by_name.get(name.lower())

    def get_hero_by_id(self, hero_id: int) -> Hero | None:
        return self.heroes_by_id.get(hero_id)

    def get_item_by_name(self, name: str) -> Item | None:
        return self.items_by_name.get(name.lower())

    def get_item_by_id(self, item_id: int) -> Item | None:
        return self.items_by_id.get(item_id)

    def all_heroes(self) -> list[Hero]:
        return sorted(self.heroes_by_id.values(), key=lambda h: h.name)

    def all_items(self) -> list[Item]:
        return sorted(self.items_by_id.values(), key=lambda i: i.name)

    def search_heroes(self, query: str) -> list[Hero]:
        q = query.lower()
        return [h for h in self.heroes_by_id.values() if q in h.name.lower()]

    def invalidate(self) -> None:
        self.heroes_by_id.clear()
        self.heroes_by_name.clear()
        self.items_by_id.clear()
        self.items_by_name.clear()
        self._ready.clear()


cache = CacheStore()
