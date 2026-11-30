from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, IPvAnyAddress

from verity.events import DomainEvent

DeviceKind = Literal["android", "cli", "script"]


class User(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: UUID
    email: str
    display_name: str
    role: str
    timezone: str
    status: str
    created_at: datetime


class Device(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: UUID
    name: str
    kind: DeviceKind
    token_prefix: str
    user_agent: str | None
    last_ip: IPvAnyAddress | None
    last_used_at: datetime | None
    created_at: datetime
    revoked_at: datetime | None


class DeviceInfo(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    kind: DeviceKind
    user_agent: str | None = Field(default=None, max_length=300)


class DeviceLogin(BaseModel):
    """Returned once at login. ``token`` is never retrievable again."""

    user: User
    device: Device
    token: str


class Principal(BaseModel):
    """The authenticated caller of a request."""

    model_config = ConfigDict(frozen=True)

    user: User
    device_id: UUID

    @property
    def actor(self) -> str:
        return f"device:{self.device_id}"


# ---- domain events
class UserCreated(DomainEvent):
    event_type = "user.created"


class DeviceRegistered(DomainEvent):
    event_type = "device.registered"
    device_id: UUID
    kind: DeviceKind


class DeviceRevoked(DomainEvent):
    event_type = "device.revoked"
    device_id: UUID
