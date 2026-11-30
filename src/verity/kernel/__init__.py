"""Foundation types shared by every module: ids, errors."""

from verity.kernel.errors import (
    ConfigurationError,
    DependencyUnavailableError,
    NotFoundError,
    ValidationFailedError,
    VerityError,
)
from verity.kernel.ids import new_id, uuid7

__all__ = [
    "ConfigurationError",
    "DependencyUnavailableError",
    "NotFoundError",
    "ValidationFailedError",
    "VerityError",
    "new_id",
    "uuid7",
]
