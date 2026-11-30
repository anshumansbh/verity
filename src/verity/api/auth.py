"""Bearer-token authentication dependency."""

from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from verity.api.deps import ContainerDep
from verity.identity import Principal
from verity.kernel.errors import AuthenticationError

_bearer = HTTPBearer(auto_error=False, description="Device token from POST /v1/auth/login")


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


async def current_principal(
    request: Request,
    container: ContainerDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError("A bearer token is required.")
    principal = await container.identity.authenticate(
        credentials.credentials, ip=client_ip(request)
    )
    request.state.principal = principal
    return principal


CurrentPrincipal = Annotated[Principal, Depends(current_principal)]
