from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.observation import Observation


class ObservationRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def of_user(self, user_id: int, screens: Sequence[str]) -> Sequence[Observation]:
        """The user's observations of these screens, oldest first."""
        return (await self.session.execute(
            select(Observation)
            .where(Observation.user_id == user_id, Observation.screen.in_(screens))
            .order_by(Observation.created_at, Observation.id)
        )).scalars().all()
