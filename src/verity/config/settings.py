"""Typed, validated application settings.

Precedence (highest first): init kwargs → environment (``VERITY_`` prefix, ``__`` for
nesting, e.g. ``VERITY_DATABASE__URL``) → secrets directory (Docker secrets) → TOML file
(``VERITY_CONFIG_FILE``) → defaults.

Secrets (database password, future KEK) must come from the environment or secret files,
never from the TOML file checked into a deployment repository.
"""

import base64
import binascii
import os
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PostgresDsn,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

from verity.kernel.errors import ConfigurationError

CONFIG_FILE_ENV = "VERITY_CONFIG_FILE"
SECRETS_DIR_ENV = "VERITY_SECRETS_DIR"


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DatabaseSettings(_Section):
    url: SecretStr = Field(description="postgresql+psycopg://user:pass@host:port/db")
    pool_size: int = Field(default=5, ge=1, le=100)
    max_overflow: int = Field(default=5, ge=0, le=100)
    pool_timeout_s: float = Field(default=10.0, gt=0)
    connect_timeout_s: float = Field(default=5.0, gt=0)
    echo: bool = False

    @field_validator("url")
    @classmethod
    def _postgres_psycopg_only(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        try:
            PostgresDsn(raw)
        except ValidationError as exc:
            raise ValueError("database.url is not a valid PostgreSQL URL") from exc
        if not raw.startswith("postgresql+psycopg://"):
            raise ValueError("database.url must use the psycopg driver: postgresql+psycopg://…")
        return value


class LoggingSettings(_Section):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    format: Literal["json", "console"] = "json"
    log_content: bool = Field(
        default=False, description="Log message bodies. Off by default (privacy)."
    )


class ServerSettings(_Section):
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    readiness_timeout_s: float = Field(default=3.0, gt=0, le=30)
    forwarded_allow_ips: str = Field(
        default="127.0.0.1",
        description="Proxies trusted for X-Forwarded-* headers (the Caddy container in compose).",
    )


class TelemetrySettings(_Section):
    enabled: bool = True
    exporter: Literal["none", "console", "otlp"] = "none"
    otlp_endpoint: str | None = None
    service_name: str = "verity"


class SecretFilesSource(PydanticBaseSettingsSource):
    """Docker-secrets style source: one file per setting, named like its env variable.

    ``<dir>/VERITY_DATABASE__URL`` containing the raw value sets ``database.url``.
    Trailing newlines are stripped. Unrelated files are ignored.
    """

    def __init__(self, settings_cls: type[BaseSettings], secrets_dir: Path) -> None:
        super().__init__(settings_cls)
        self._dir = secrets_dir

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        raise NotImplementedError  # unused: __call__ is overridden

    def __call__(self) -> dict[str, Any]:
        if not self._dir.is_dir():
            raise ConfigurationError(f"{SECRETS_DIR_ENV} is not a directory: {self._dir}")
        values: dict[str, Any] = {}
        for path in sorted(self._dir.iterdir()):
            name = path.name.upper()
            if not path.is_file() or not name.startswith("VERITY_"):
                continue
            keys = name.removeprefix("VERITY_").lower().split("__")
            node = values
            for key in keys[:-1]:
                node = node.setdefault(key, {})
            node[keys[-1]] = path.read_text().rstrip("\n")
        return values


def _decode_key(encoded: str, label: str) -> bytes:
    try:
        raw = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"{label} is not valid base64") from exc
    if len(raw) != 32:
        raise ValueError(
            f"{label} must decode to 32 bytes (generate with: verity-admin generate-kek)"
        )
    return raw


class AuthSettings(_Section):
    login_free_attempts: int = Field(default=5, ge=1, le=100)
    login_max_delay_s: int = Field(default=900, ge=1, le=86_400)
    min_password_length: int = Field(default=12, ge=8, le=256)


class VaultSettings(_Section):
    """Key-encryption keys for the credential vault (ADR-0009). Never put these in TOML."""

    key: SecretStr = Field(description="Active KEK, base64url-encoded 32 bytes")
    key_id: str = Field(default="k1", pattern=r"^[A-Za-z0-9_-]{1,32}$")
    previous_keys: SecretStr | None = Field(
        default=None, description="Retired KEKs still needed for decryption: 'id:key,id:key'"
    )

    @field_validator("key")
    @classmethod
    def _valid_key(cls, value: SecretStr) -> SecretStr:
        _decode_key(value.get_secret_value(), "vault.key")
        return value

    @field_validator("previous_keys")
    @classmethod
    def _valid_previous(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            for item in filter(None, value.get_secret_value().split(",")):
                key_id, sep, encoded = item.strip().partition(":")
                if not sep or not key_id:
                    raise ValueError("vault.previous_keys entries must look like 'id:key'")
                _decode_key(encoded, f"vault.previous_keys[{key_id}]")
        return value

    def keyring(self) -> tuple[str, dict[str, bytes]]:
        """(active key id, {key id: key bytes}) including retired keys."""
        keys = {self.key_id: _decode_key(self.key.get_secret_value(), "vault.key")}
        if self.previous_keys is not None:
            for item in filter(None, self.previous_keys.get_secret_value().split(",")):
                key_id, _, encoded = item.strip().partition(":")
                keys.setdefault(key_id, _decode_key(encoded, key_id))
        return self.key_id, keys


class EventSettings(_Section):
    relay_enabled: bool = True
    relay_interval_s: float = Field(default=2.0, gt=0, le=60)
    relay_batch_size: int = Field(default=100, ge=1, le=1000)


DEFAULT_MODEL_PROFILES: dict[str, list[str]] = {
    # Ordered preference lists; later entries are fallbacks on overload/outage (ADR-0015).
    "fast": ["claude-haiku-5-5", "claude-sonnet-5-5"],
    "balanced": ["claude-sonnet-5-5", "claude-haiku-5-5"],
    "deep": ["claude-opus-5-5", "claude-sonnet-5-5"],
}


class EmbeddingSettings(_Section):
    enabled: bool = True
    model: str = Field(default="BAAI/bge-small-en-v1.5", description="fastembed model name")
    cache_dir: Path = Field(default=Path("data/models"), description="Downloaded model files")
    threads: int = Field(default=2, ge=1, le=32, description="ONNX Runtime CPU threads")
    batch_size: int = Field(default=32, ge=1, le=512)


class LlmSettings(_Section):
    """Model gateway (ADR-0005, ADR-0015). The API key lives in the credential vault:
    ``verity-admin set-api-key anthropic``."""

    profiles: dict[str, list[str]] = Field(default_factory=lambda: dict(DEFAULT_MODEL_PROFILES))
    default_profile: str = "fast"
    default_max_tokens: int = Field(default=4096, ge=1, le=128_000)
    daily_cost_limit_usd: Decimal = Field(
        default=Decimal("1.00"),
        ge=0,
        description="Model calls are refused once today's (UTC) spend reaches this",
    )
    request_timeout_s: float = Field(default=120.0, gt=0, le=1800)
    max_retries: int = Field(
        default=2, ge=0, le=10, description="SDK retries per model before falling back"
    )
    breaker_failures: int = Field(default=3, ge=1, le=100)
    breaker_cooldown_s: float = Field(default=60.0, gt=0, le=3600)
    anthropic_base_url: str | None = Field(default=None, description="Only for tests/proxies")
    embedding: EmbeddingSettings = EmbeddingSettings()

    @model_validator(mode="after")
    def _profiles_valid(self) -> "LlmSettings":
        if not self.profiles or any(not models for models in self.profiles.values()):
            raise ValueError("llm.profiles must map each profile to at least one model")
        if self.default_profile not in self.profiles:
            raise ValueError(f"llm.default_profile {self.default_profile!r} is not a profile")
        return self


class AgentSettings(_Section):
    """The assistant's own identity."""

    name: str = Field(default="Verity", min_length=1, max_length=50)
    email: str | None = Field(
        default=None,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
        description="The agent's own mailbox (Microsoft account connected in M7); it sends "
        "reports and is their default recipient. Personal data: set it in .env, not in git.",
    )

    @field_validator("email", mode="before")
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        return None if value == "" else value


class ChatSettings(_Section):
    default_profile: str = Field(default="fast", description="llm profile for chat turns")
    context_token_budget: int = Field(
        default=30_000, ge=1_000, le=900_000, description="Estimated history tokens sent per turn"
    )
    max_output_tokens: int = Field(default=4096, ge=256, le=128_000)
    delta_flush_ms: int = Field(default=100, ge=10, le=2000, description="Coalesce stream deltas")
    sse_keepalive_s: float = Field(default=15.0, gt=0, le=120)


class ExecutionSettings(_Section):
    """Per-run budgets and worker behaviour (ADR-0006, ADR-0022)."""

    max_model_calls: int = Field(default=10, ge=1, le=200)
    max_tool_calls: int = Field(default=20, ge=0, le=500)
    max_run_cost_usd: Decimal = Field(default=Decimal("0.25"), ge=0)
    max_active_s: float = Field(default=600, gt=0, le=86_400, description="Excludes suspension")
    model_retries: int = Field(default=2, ge=0, le=10)
    retry_backoff_s: float = Field(default=5.0, ge=0, le=300)
    worker_concurrency: int = Field(default=4, ge=1, le=64)
    lease_s: float = Field(default=60.0, ge=5, le=3600)
    poll_interval_s: float = Field(default=2.0, gt=0, le=60)
    embedded_worker: bool = Field(
        default=False, description="Run a worker inside the API process (dev/tests)"
    )
    approval_ttl_s: int = Field(default=86_400, ge=60, le=30 * 86_400)
    grant_ttl_days: int = Field(default=30, ge=1, le=365)


class ToolSettings(_Section):
    enable_test_tools: bool = Field(
        default=False, description="Register test-only tools (never in production)"
    )
    test_side_effect_path: Path = Path("data/test-side-effects.log")
    default_timeout_s: float = Field(default=30.0, gt=0, le=600)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="VERITY_",
        env_nested_delimiter="__",
        extra="forbid",
        frozen=True,
    )

    environment: Environment = Environment.DEVELOPMENT
    database: DatabaseSettings
    server: ServerSettings = ServerSettings()
    logging: LoggingSettings = LoggingSettings()
    telemetry: TelemetrySettings = TelemetrySettings()
    auth: AuthSettings = AuthSettings()
    vault: VaultSettings
    events: EventSettings = EventSettings()
    llm: LlmSettings = LlmSettings()
    agent: AgentSettings = AgentSettings()
    chat: ChatSettings = ChatSettings()
    execution: ExecutionSettings = ExecutionSettings()
    tools: ToolSettings = ToolSettings()

    @model_validator(mode="after")
    def _chat_profile_exists(self) -> "Settings":
        if self.chat.default_profile not in self.llm.profiles:
            raise ValueError(
                f"chat.default_profile {self.chat.default_profile!r} is not an llm profile"
            )
        if self.tools.enable_test_tools and self.environment == Environment.PRODUCTION:
            raise ValueError("tools.enable_test_tools must be false in production")
        return self

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        sources: list[PydanticBaseSettingsSource] = [init_settings, env_settings]
        secrets_dir = os.environ.get(SECRETS_DIR_ENV)
        if secrets_dir:
            sources.append(SecretFilesSource(settings_cls, Path(secrets_dir)))
        config_file = os.environ.get(CONFIG_FILE_ENV)
        if config_file:
            sources.append(TomlConfigSettingsSource(settings_cls, toml_file=Path(config_file)))
        return tuple(sources)


def _env_hint(loc: tuple[int | str, ...]) -> str:
    """Name the environment variable(s) that would fix an error at ``loc``."""
    base = "VERITY_" + "__".join(str(part).upper() for part in loc)
    field = Settings.model_fields.get(str(loc[0])) if len(loc) == 1 else None
    section = field.annotation if field is not None else None
    if isinstance(section, type) and issubclass(section, BaseModel):
        required = [n for n, f in section.model_fields.items() if f.is_required()]
        if required:
            return ", ".join(f"{base}__{name.upper()}" for name in required)
    return base


def _format_validation_error(exc: ValidationError) -> str:
    lines = []
    for err in exc.errors():
        location = ".".join(str(part) for part in err["loc"]) or "<root>"
        lines.append(f"  - {location}: {err['msg']} (env: {_env_hint(err['loc'])})")
    return "Invalid configuration:\n" + "\n".join(lines)


def load_settings(**overrides: object) -> Settings:
    """Load and validate settings, raising ConfigurationError with a readable summary."""
    config_file = os.environ.get(CONFIG_FILE_ENV)
    if config_file and not Path(config_file).is_file():
        raise ConfigurationError(f"{CONFIG_FILE_ENV} points to a missing file: {config_file}")
    try:
        return Settings(**overrides)  # type: ignore[arg-type]
    except ValidationError as exc:
        # Pydantic error messages don't echo SecretStr values; input values are excluded.
        raise ConfigurationError(_format_validation_error(exc)) from None
