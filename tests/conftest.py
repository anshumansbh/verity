import os
from collections.abc import Iterator
from typing import Any

import pytest

from verity.config import Settings, load_settings

UNREACHABLE_DB_URL = "postgresql+psycopg://verity:not-a-real-password@127.0.0.1:1/verity"
TEST_KEK = "pPF2qrK5U7uM4p1oQoFJ6m3w0tqvH9y1oMZr8m1vB9Q"  # 32 bytes, test only
OWNER_EMAIL = "owner@example.com"
OWNER_PASSWORD = "correct horse battery staple"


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
        "vault": {"key": TEST_KEK, "key_id": "k1"},
        "events": {"relay_enabled": False},
    }
    values.update(overrides)
    return load_settings(**values)
