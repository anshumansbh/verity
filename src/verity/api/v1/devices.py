from uuid import UUID

from fastapi import APIRouter, Response, status
from pydantic import BaseModel

from verity.api.auth import CurrentPrincipal
from verity.api.deps import ContainerDep
from verity.identity import Device

router = APIRouter(tags=["devices"])


class DeviceView(Device):
    current: bool


class DeviceList(BaseModel):
    items: list[DeviceView]


@router.get("/devices", response_model=DeviceList)
async def list_devices(principal: CurrentPrincipal, container: ContainerDep) -> DeviceList:
    devices = await container.identity.list_devices(principal.user.id)
    return DeviceList(
        items=[DeviceView(**d.model_dump(), current=d.id == principal.device_id) for d in devices]
    )


@router.delete("/devices/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_device(
    device_id: UUID, principal: CurrentPrincipal, container: ContainerDep
) -> Response:
    await container.identity.revoke_device(principal.user.id, device_id, actor=principal.actor)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
