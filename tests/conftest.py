import asyncio

import pytest

# Every model, so that SQLAlchemy can set up the mappers of the ones a test builds.
from app.db.models import *


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()
