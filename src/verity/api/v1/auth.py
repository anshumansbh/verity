"""Device login and logout (ADR-0021)."""

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, Field

from verity.api.auth import CurrentPrincipal, client_ip
from verity.api.deps import ContainerDep
from verity.identity import Device, DeviceInfo, DeviceKind, User

public_router = APIRouter(tags=["auth"])
router = APIRouter(tags=["auth"])


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024)
    device_name: str = Field(min_length=1, max_length=100)
    device_kind: DeviceKind


class LoginResponse(BaseModel):
    token: str = Field(description="Shown once. Does not expire; revoke the device to end it.")
    token_type: str = "bearer"  # noqa: S105 - OAuth token type name
    device: Device
    user: User


@public_router.post("/auth/login", response_model=LoginResponse, status_code=201)
async def login(body: LoginRequest, request: Request, container: ContainerDep) -> LoginResponse:
    result = await container.identity.login(
        email=body.email,
        password=body.password,
        device=DeviceInfo(
            name=body.device_name,
            kind=body.device_kind,
            user_agent=(request.headers.get("user-agent") or "")[:300] or None,
        ),
        ip=client_ip(request),
    )
    return LoginResponse(token=result.token, device=result.device, user=result.user)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(principal: CurrentPrincipal, container: ContainerDep) -> Response:
    """Revoke the calling device's token."""
    await container.identity.revoke_device(
        principal.user.id, principal.device_id, actor=principal.actor
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
