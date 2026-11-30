"""Explicit dependency container. Services are constructed once at startup."""

from dataclasses import dataclass

from verity.config import Settings
from verity.db import Database, create_database
from verity.observability import Telemetry, setup_telemetry


@dataclass(frozen=True)
class Container:
    settings: Settings
    db: Database
    telemetry: Telemetry

    @classmethod
    def build(cls, settings: Settings) -> "Container":
        return cls(
            settings=settings,
            db=create_database(settings.database),
            telemetry=setup_telemetry(settings.telemetry),
        )

    async def aclose(self) -> None:
        await self.db.dispose()
        self.telemetry.shutdown()
