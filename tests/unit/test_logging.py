import io
import json
import logging

import structlog

from verity.config import LoggingSettings
from verity.observability import configure_logging, get_logger
from verity.observability.redaction import REDACTED

SECRETS = [
    "hunter2-db-password",
    "sk-ant-api03-AAAAAAAAAAAAAAAAAAAAAAAA",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.c2lnbmF0dXJlLXZhbHVl",
    "ya29.oauth-access-token-value",
]


def _capture(log_content: bool = False) -> io.StringIO:
    stream = io.StringIO()
    configure_logging(LoggingSettings(format="json", log_content=log_content), stream=stream)
    return stream


def _lines(stream: io.StringIO) -> list[dict[str, object]]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line]


def test_secrets_never_reach_output() -> None:
    stream = _capture()
    log = get_logger("test")
    log.info(
        "connecting to postgresql+psycopg://verity:hunter2-db-password@db/verity",
        password=SECRETS[0],
        api_key=SECRETS[1],
        headers={"Authorization": f"Bearer {SECRETS[2]}", "Accept": "json"},
        note=f"key={SECRETS[1]} jwt={SECRETS[2]}",
        access_token=SECRETS[3],
    )
    logging.getLogger("stdlib").warning("dsn postgresql://u:hunter2-db-password@h/db")
    output = stream.getvalue()
    for secret in SECRETS:
        assert secret not in output
    event = _lines(stream)[0]
    assert event["password"] == REDACTED
    assert event["headers"] == {"Authorization": REDACTED, "Accept": "json"}
    assert "verity:***@db" in str(event["event"])


def test_json_lines_carry_context_and_level() -> None:
    stream = _capture()
    with structlog.contextvars.bound_contextvars(request_id="req-123"):
        get_logger("test").info("hello", count=2)
    event = _lines(stream)[0]
    assert event["event"] == "hello"
    assert event["request_id"] == "req-123"
    assert event["level"] == "info"
    assert event["count"] == 2
    assert "timestamp" in event


def test_message_content_is_omitted_by_default() -> None:
    stream = _capture()
    get_logger("test").info("message.received", content="private message body")
    assert "private message body" not in stream.getvalue()


def test_message_content_logged_when_enabled() -> None:
    stream = _capture(log_content=True)
    get_logger("test").info("message.received", content="private message body")
    assert "private message body" in stream.getvalue()
