"""Explicit dependency container. Services are constructed once at startup."""

from dataclasses import dataclass

from verity.audit import AuditLog
from verity.config import Settings
from verity.conversations import ConversationService
from verity.credentials import CredentialVault, Keyring
from verity.db import Database, create_database
from verity.events import EventBus, OutboxRelay
from verity.execution import RunEventHub, RunFunction, RunService, Worker
from verity.identity import IdentityService
from verity.kernel.errors import NotFoundError
from verity.llm import (
    CircuitBreakers,
    ModelCatalog,
    ModelConfigurationError,
    ModelGateway,
    ModelRouter,
    UsageRecorder,
)
from verity.llm.embeddings import FastEmbedEmbedder
from verity.llm.providers.anthropic import AnthropicProvider
from verity.observability.tracing import Telemetry, setup_telemetry
from verity.orchestration import ChatOrchestrator
from verity.permissions import PermissionService, PolicyEngine
from verity.tools import (
    Calculate,
    TestRecordSideEffect,
    TestUntrustedText,
    TimeNow,
    ToolExecutor,
    ToolRegistry,
)

# Where the Anthropic API key lives in the credential vault.
ANTHROPIC_KEY_REF = ("provider:anthropic", "api_key")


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
    llm: ModelGateway
    conversations: ConversationService
    runs: RunService
    permissions: PermissionService
    tools: ToolExecutor
    chat: ChatOrchestrator

    @classmethod
    def build(cls, settings: Settings) -> "Container":
        db = create_database(settings.database)
        audit = AuditLog()
        events = EventBus()
        active_key_id, keys = settings.vault.keyring()
        vault = CredentialVault(Keyring(active_key_id, keys), audit)

        async def load_anthropic_key() -> str:
            owner_ref, kind = ANTHROPIC_KEY_REF
            try:
                async with (
                    db.transaction() as session,
                    vault.use(session, owner_ref=owner_ref, kind=kind, actor="llm") as secret,
                ):
                    return secret.decode()
            except NotFoundError:
                raise ModelConfigurationError(
                    "No Anthropic API key stored. Run: verity-admin set-api-key anthropic"
                ) from None

        llm_settings = settings.llm
        catalog = ModelCatalog()
        gateway = ModelGateway(
            provider=AnthropicProvider(
                load_anthropic_key,
                timeout_s=llm_settings.request_timeout_s,
                max_retries=llm_settings.max_retries,
                base_url=llm_settings.anthropic_base_url,
            ),
            router=ModelRouter(
                llm_settings.profiles,
                llm_settings.default_profile,
                catalog,
                CircuitBreakers(llm_settings.breaker_failures, llm_settings.breaker_cooldown_s),
            ),
            catalog=catalog,
            usage=UsageRecorder(db),
            settings=llm_settings,
            embedder=(
                FastEmbedEmbedder(llm_settings.embedding)
                if llm_settings.embedding.enabled
                else None
            ),
        )
        conversations = ConversationService(db)
        runs = RunService(db, RunEventHub())
        permissions = PermissionService(db, runs, audit, settings.execution)
        tools = ToolExecutor(
            db, build_registry(settings), PolicyEngine(), permissions, audit, settings.tools
        )
        return cls(
            settings=settings,
            db=db,
            telemetry=setup_telemetry(settings.telemetry),
            audit=audit,
            events=events,
            relay=OutboxRelay(db, events, batch_size=settings.events.relay_batch_size),
            vault=vault,
            identity=IdentityService(db, audit, events, settings.auth),
            llm=gateway,
            conversations=conversations,
            runs=runs,
            permissions=permissions,
            tools=tools,
            chat=ChatOrchestrator(
                db,
                conversations,
                runs,
                gateway,
                tools,
                settings.chat,
                settings.agent,
                settings.execution,
            ),
        )

    def handlers(self) -> dict[str, RunFunction]:
        """What the worker runs, per trigger kind."""
        return {"chat": self.chat.run_turn}

    def worker(self, *, worker_id: str | None = None) -> Worker:
        return Worker(
            self.runs,
            self.handlers(),
            self.settings.execution,
            maintenance=self._maintenance,
            worker_id=worker_id,
        )

    async def _maintenance(self) -> None:
        await self.permissions.expire_due()

    async def aclose(self) -> None:
        await self.llm.aclose()
        await self.db.dispose()
        self.telemetry.shutdown()


def build_registry(settings: Settings) -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(TimeNow())
    registry.register(Calculate())
    if settings.tools.enable_test_tools:
        registry.register(TestRecordSideEffect(settings.tools.test_side_effect_path))
        registry.register(TestUntrustedText())
    return registry
