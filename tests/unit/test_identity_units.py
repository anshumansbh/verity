from datetime import UTC, datetime

from verity.audit.service import GENESIS_HASH, compute_hash
from verity.config import AuthSettings
from verity.identity import passwords, tokens
from verity.identity.service import login_delay_s


def test_login_delay_grows_and_caps() -> None:
    settings = AuthSettings(login_free_attempts=5, login_max_delay_s=900)
    assert [login_delay_s(n, settings) for n in (0, 4)] == [0, 0]
    assert [login_delay_s(n, settings) for n in (5, 6, 7, 10)] == [1, 2, 4, 32]
    assert login_delay_s(50, settings) == 900


def test_device_tokens_are_random_prefixed_and_hashed() -> None:
    token, digest = tokens.new_device_token()
    other, _ = tokens.new_device_token()
    assert token.startswith("vrt_") and token != other
    assert tokens.is_well_formed(token)
    assert digest == tokens.hash_token(token) and len(digest) == 32
    assert not tokens.is_well_formed("vrt_short")
    assert not tokens.is_well_formed(token + "x")
    assert tokens.display_prefix(token) == token[:10]


def test_password_hashing() -> None:
    hashed = passwords.hash_password("a long enough password")
    assert hashed.startswith("$argon2id$")
    assert passwords.verify_password(hashed, "a long enough password")
    assert not passwords.verify_password(hashed, "wrong")
    assert not passwords.verify_password("not-a-hash", "anything")


def test_audit_hash_is_deterministic_and_content_sensitive() -> None:
    at = datetime(2026, 12, 1, tzinfo=UTC)
    base = {"at": at, "actor": "system", "action": "x", "target": None, "outcome": "success"}
    a = compute_hash(GENESIS_HASH, **base, details={"b": 1, "a": 2})
    assert a == compute_hash(GENESIS_HASH, **base, details={"a": 2, "b": 1})
    assert a != compute_hash(GENESIS_HASH, **base, details={"a": 2, "b": 2})
    assert a != compute_hash(a, **base, details={"a": 2, "b": 1})
