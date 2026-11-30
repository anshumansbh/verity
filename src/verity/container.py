"""Explicit dependency container. Services are constructed once at startup."""

from dataclasses import dataclass

from verity.audit import AuditLog
from verity.config import Settings
from verity.credentials import CredentialVault, Keyring
from verity.db import Database, create_database
from verity.events import EventBus, OutboxRelay
from verity.identity import IdentityService
from verity.observability.tracing import Telemetry, setup_telemetry


@dataclass(frozen=True)
class Container:
    settings: Settings
    db: Database
    telemetry: Telemetry
    audit: AuditLog
    events: EventBus
    relay: OutboxRelay
    vault: CredentialVault
    identity: IdentityService

    @classmethod
    def build(cls, settings: Settings) -> "Container":
        db = create_database(settings.database)
        audit = AuditLog()
        events = EventBus()
        active_key_id, keys = settings.vault.keyring()
        return cls(
            settings=settings,
            db=db,
            telemetry=setup_telemetry(settings.telemetry),
            audit=audit,
            events=events,
            relay=OutboxRelay(db, events, batch_size=settings.events.relay_batch_size),
            vault=CredentialVault(Keyring(active_key_id, keys), audit),
            identity=IdentityService(db, audit, events, settings.auth),
        )

    async def aclose(self) -> None:
        await self.db.dispose()
        self.telemetry.shutdown()
