import pytest

from app.db.models.hero import Hero
from app.db.models.item import Item
from app.services.cache import CacheStore


class Rows:
    """Stands in for the database session: answers the cache's select of
    heroes and its select of items with the rows given. The models use
    Postgres column types, so an in-memory SQLite cannot hold them."""

    def __init__(self, heroes: list[Hero], items: list[Item]):
        self.rows = {Hero: heroes, Item: items}

    async def execute(self, statement):
        rows = self.rows[statement.column_descriptions[0]["entity"]]

        class Result:
            def scalars(self):
                return self

            def all(self):
                return rows

        return Result()


@pytest.fixture
def seeded_session():
    return Rows(
        heroes=[Hero(id=1, name="Fanny", role=["Assassin"]), Hero(id=2, name="Chou", role=["Fighter"])],
        items=[
            Item(id=1, name="Blade of Despair", category="Attack", price=3010),
            Item(id=2, name="Immortality", category="Defense", price=2120),
        ],
    )


@pytest.mark.asyncio
async def test_cache_warm(seeded_session):
    store = CacheStore()
    await store.warm(seeded_session)

    assert len(store.all_heroes()) == 2
    assert len(store.all_items()) == 2


@pytest.mark.asyncio
async def test_cache_lookup_by_name(seeded_session):
    store = CacheStore()
    await store.warm(seeded_session)

    hero = store.get_hero_by_name("fanny")
    assert hero is not None
    assert hero.name == "Fanny"

    hero_upper = store.get_hero_by_name("CHOU")
    assert hero_upper is not None
    assert hero_upper.name == "Chou"

    assert store.get_hero_by_name("nonexistent") is None


@pytest.mark.asyncio
async def test_cache_lookup_by_id(seeded_session):
    store = CacheStore()
    await store.warm(seeded_session)

    heroes = store.all_heroes()
    for h in heroes:
        assert store.get_hero_by_id(h.id) is h


@pytest.mark.asyncio
async def test_cache_search_heroes(seeded_session):
    store = CacheStore()
    await store.warm(seeded_session)

    results = store.search_heroes("fan")
    assert len(results) == 1
    assert results[0].name == "Fanny"

    results_all = store.search_heroes("")
    assert len(results_all) == 2


@pytest.mark.asyncio
async def test_cache_item_lookup(seeded_session):
    store = CacheStore()
    await store.warm(seeded_session)

    item = store.get_item_by_name("blade of despair")
    assert item is not None
    assert item.price == 3010

    assert store.get_item_by_name("fake item") is None


@pytest.mark.asyncio
async def test_cache_invalidate(seeded_session):
    store = CacheStore()
    await store.warm(seeded_session)
    assert len(store.all_heroes()) == 2

    store.invalidate()
    assert len(store.all_heroes()) == 0
    assert not store._ready.is_set()
