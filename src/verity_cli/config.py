"""Client config: server URL and the persistent device token (~/.config/verity/client.json,
mode 0600). The token never expires; ``verity logout`` revokes it on the server."""

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

DEFAULT_SERVER = "http://127.0.0.1:8000"


def config_path() -> Path:
    explicit = os.environ.get("VERITY_CLIENT_CONFIG")
    if explicit:
        return Path(explicit)
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "verity" / "client.json"


@dataclass
class ClientConfig:
    server: str = DEFAULT_SERVER
    token: str | None = None
    device_id: str | None = None
    email: str | None = None

    @classmethod
    def load(cls) -> "ClientConfig":
        path = config_path()
        if not path.exists():
            return cls()
        data = json.loads(path.read_text())
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})

    def save(self) -> None:
        path = config_path()
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            json.dump(asdict(self), handle, indent=2)
        tmp.replace(path)
