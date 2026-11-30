"""Log redaction: secrets never reach log output.

Two layers:
1. Key-based: any event key whose name looks secret is replaced.
2. Value-based: token-shaped substrings and URL credentials inside string values are masked.
Content keys (message bodies) are dropped unless content logging is enabled.
"""

import re
from collections.abc import Mapping, MutableMapping
from typing import Any

REDACTED = "[REDACTED]"

_SECRET_KEY = re.compile(
    r"(pass(word|wd)?|secret|token|api[_-]?key|authorization|cookie|credential|private[_-]?key|kek|dek)",
    re.IGNORECASE,
)
_CONTENT_KEYS = frozenset({"content", "body", "message_body", "prompt", "completion", "text"})

_VALUE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # scheme://user:password@host → scheme://user:***@host
    (re.compile(r"(?P<pre>[a-zA-Z][a-zA-Z0-9+.-]*://[^:/@\s]+:)[^@\s]+(?=@)"), r"\g<pre>***"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer " + REDACTED),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), REDACTED),  # provider API keys
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+"), REDACTED),  # JWT
)


def redact_value(value: Any) -> Any:
    if isinstance(value, str):
        for pattern, replacement in _VALUE_PATTERNS:
            value = pattern.sub(replacement, value)
        return value
    if isinstance(value, Mapping):
        return {k: (REDACTED if _is_secret_key(k) else redact_value(v)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return type(value)(redact_value(v) for v in value)
    return value


def _is_secret_key(key: object) -> bool:
    return isinstance(key, str) and bool(_SECRET_KEY.search(key))


class RedactionProcessor:
    """structlog processor implementing the rules above."""

    def __init__(self, *, log_content: bool) -> None:
        self._log_content = log_content

    def __call__(
        self, _logger: Any, _method: str, event_dict: MutableMapping[str, Any]
    ) -> MutableMapping[str, Any]:
        for key in list(event_dict):
            if key == "event":
                event_dict[key] = redact_value(event_dict[key])
            elif _is_secret_key(key):
                event_dict[key] = REDACTED
            elif key in _CONTENT_KEYS and not self._log_content:
                event_dict[key] = "[omitted]"
            else:
                event_dict[key] = redact_value(event_dict[key])
        return event_dict
