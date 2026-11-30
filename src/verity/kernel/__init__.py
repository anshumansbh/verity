"""Foundation types shared by every module: ids, errors."""

from verity.kernel.errors import (
    AuthenticationError,
    ConfigurationError,
    ConflictError,
    DependencyUnavailableError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitedError,
    ValidationFailedError,
    VerityError,
)
from verity.kernel.ids import new_id, uuid7

__all__ = [
    "AuthenticationError",
    "ConfigurationError",
    "ConflictError",
    "DependencyUnavailableError",
    "NotFoundError",
    "PermissionDeniedError",
    "RateLimitedError",
    "ValidationFailedError",
    "VerityError",
    "new_id",
    "uuid7",
]
