"""Domain error hierarchy.

Errors carry a stable machine-readable ``code`` and the HTTP status the API edge maps
them to (RFC 9457 problem details). Messages must never contain secrets.
"""

from typing import Any, ClassVar


class VerityError(Exception):
    """Base class for all expected (handled) errors."""

    code: ClassVar[str] = "internal_error"
    status: ClassVar[int] = 500
    title: ClassVar[str] = "Internal error"

    def __init__(self, detail: str, **extra: Any) -> None:
        super().__init__(detail)
        self.detail = detail
        self.extra = extra

    def headers(self) -> dict[str, str]:
        """HTTP headers the API edge should add to the error response."""
        return {}


class ConfigurationError(VerityError):
    code = "configuration_error"
    status = 500
    title = "Invalid configuration"


class NotFoundError(VerityError):
    code = "not_found"
    status = 404
    title = "Not found"


class ValidationFailedError(VerityError):
    code = "validation_failed"
    status = 422
    title = "Validation failed"


class DependencyUnavailableError(VerityError):
    code = "dependency_unavailable"
    status = 503
    title = "Dependency unavailable"


class AuthenticationError(VerityError):
    code = "unauthenticated"
    status = 401
    title = "Authentication required"

    def headers(self) -> dict[str, str]:
        return {"WWW-Authenticate": "Bearer"}


class PermissionDeniedError(VerityError):
    code = "permission_denied"
    status = 403
    title = "Permission denied"


class ConflictError(VerityError):
    code = "conflict"
    status = 409
    title = "Conflict"


class RateLimitedError(VerityError):
    code = "rate_limited"
    status = 429
    title = "Too many requests"

    def __init__(self, detail: str, *, retry_after_s: int) -> None:
        super().__init__(detail, retry_after_s=retry_after_s)
        self.retry_after_s = retry_after_s

    def headers(self) -> dict[str, str]:
        return {"Retry-After": str(self.retry_after_s)}
