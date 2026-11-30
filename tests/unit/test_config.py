from pathlib import Path

import pytest

from tests.conftest import TEST_KEK
from verity.config import Environment, load_settings
from verity.kernel import ConfigurationError

URL = "postgresql+psycopg://verity:s3cr3t-pass@db:5432/verity"


@pytest.fixture(autouse=True)
def _vault_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VERITY_VAULT__KEY", TEST_KEK)


def test_loads_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VERITY_DATABASE__URL", URL)
    monkeypatch.setenv("VERITY_ENVIRONMENT", "production")
    monkeypatch.setenv("VERITY_LOGGING__LEVEL", "WARNING")
    settings = load_settings()
    assert settings.environment is Environment.PRODUCTION
    assert settings.logging.level == "WARNING"
    assert settings.database.url.get_secret_value() == URL


def test_missing_database_url_fails_with_readable_message() -> None:
    with pytest.raises(ConfigurationError) as info:
        load_settings()
    message = info.value.detail
    assert message.startswith("Invalid configuration:")
    assert "database" in message
    assert "VERITY_DATABASE__URL" in message


def test_rejects_non_psycopg_driver_without_leaking_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VERITY_DATABASE__URL", "postgresql://verity:s3cr3t-pass@db/verity")
    with pytest.raises(ConfigurationError) as info:
        load_settings()
    assert "psycopg" in info.value.detail
    assert "s3cr3t-pass" not in info.value.detail


def test_rejects_unknown_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VERITY_DATABASE__URL", URL)
    with pytest.raises(ConfigurationError, match=r"logging\.colour"):
        load_settings(logging={"colour": True})


def test_toml_file_with_environment_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "verity.toml"
    config.write_text(
        '[database]\nurl = "postgresql+psycopg://u:p@h/db"\npool_size = 3\n'
        '[logging]\nlevel = "DEBUG"\n[server]\nport = 9000\n'
    )
    monkeypatch.setenv("VERITY_CONFIG_FILE", str(config))
    monkeypatch.setenv("VERITY_SERVER__PORT", "9100")
    settings = load_settings()
    assert settings.database.pool_size == 3
    assert settings.logging.level == "DEBUG"
    assert settings.server.port == 9100  # environment wins over file


def test_secrets_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VERITY_VAULT__KEY")
    (tmp_path / "VERITY_DATABASE__URL").write_text(URL + "\n")
    (tmp_path / "VERITY_VAULT__KEY").write_text(TEST_KEK + "\n")
    (tmp_path / "unrelated.txt").write_text("ignored")
    monkeypatch.setenv("VERITY_SECRETS_DIR", str(tmp_path))
    assert load_settings().database.url.get_secret_value() == URL


def test_missing_config_file_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VERITY_CONFIG_FILE", "/nonexistent/verity.toml")
    with pytest.raises(ConfigurationError, match="missing file"):
        load_settings()


def test_settings_repr_hides_database_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VERITY_DATABASE__URL", URL)
    assert "s3cr3t-pass" not in repr(load_settings())


@pytest.mark.parametrize(
    ("key", "message"),
    [("not base64 !!", "base64"), ("c2hvcnQ", "32 bytes")],
)
def test_invalid_vault_key_rejected(
    monkeypatch: pytest.MonkeyPatch, key: str, message: str
) -> None:
    monkeypatch.setenv("VERITY_DATABASE__URL", URL)
    monkeypatch.setenv("VERITY_VAULT__KEY", key)
    with pytest.raises(ConfigurationError, match=message) as info:
        load_settings()
    assert key not in info.value.detail or key == "c2hvcnQ"


def test_vault_keyring_includes_previous_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    from verity.credentials import generate_key

    old = generate_key()
    monkeypatch.setenv("VERITY_DATABASE__URL", URL)
    monkeypatch.setenv("VERITY_VAULT__KEY_ID", "k2")
    monkeypatch.setenv("VERITY_VAULT__PREVIOUS_KEYS", f"k1:{old}")
    active, keys = load_settings().vault.keyring()
    assert active == "k2"
    assert set(keys) == {"k1", "k2"}
