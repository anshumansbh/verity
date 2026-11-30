"""argon2id password hashing (argon2-cffi defaults follow RFC 9106 recommendations)."""

from functools import cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


@cache
def _dummy_hash() -> str:
    return _hasher.hash("verity-dummy-password-for-constant-time-login")


def burn_verification_time(password: str) -> None:
    """Spend the same time as a real check, so unknown emails aren't detectable by timing."""
    verify_password(_dummy_hash(), password)
