import os
from collections.abc import Iterator
from typing import Any

import pytest

from verity.config import Settings, load_settings

UNREACHABLE_DB_URL = "postgresql+psycopg://verity:not-a-real-password@127.0.0.1:1/verity"


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Tests never pick up VERITY_* variables from the developer's shell."""
    for key in list(os.environ):
        if key.startswith("VERITY_"):
            monkeypatch.delenv(key)
    yield


def make_settings(database_url: str = UNREACHABLE_DB_URL, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "environment": "test",
        "database": {"url": database_url, "connect_timeout_s": 2},
        "server": {"readiness_timeout_s": 3},
        "logging": {"level": "INFO", "format": "json"},
        "telemetry": {"enabled": True, "exporter": "none"},
    }
    values.update(overrides)
    return load_settings(**values)
