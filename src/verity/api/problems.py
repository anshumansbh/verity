"""RFC 9457 problem details for every error response."""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from verity.kernel.errors import VerityError
from verity.observability import get_logger

PROBLEM_JSON = "application/problem+json"
log = get_logger("verity.api")


def problem(
    request: Request, *, status: int, code: str, title: str, detail: str | None, **extra: Any
) -> JSONResponse:
    body: dict[str, Any] = {
        "type": f"urn:verity:problem:{code}",
        "title": title,
        "status": status,
        "code": code,
        "instance": request.url.path,
        "request_id": getattr(request.state, "request_id", None),
    }
    if detail:
        body["detail"] = detail
    body.update(extra)
    return JSONResponse(jsonable_encoder(body), status_code=status, media_type=PROBLEM_JSON)


async def _verity_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, VerityError)
    if exc.status >= 500:
        log.error("request.failed", code=exc.code, detail=exc.detail)
    response = problem(
        request, status=exc.status, code=exc.code, title=exc.title, detail=exc.detail, **exc.extra
    )
    response.headers.update(exc.headers())
    return response


async def _validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    errors = [
        {"loc": list(err.get("loc", ())), "msg": err.get("msg"), "type": err.get("type")}
        for err in exc.errors()
    ]
    return problem(
        request,
        status=422,
        code="validation_failed",
        title="Validation failed",
        detail="The request is invalid.",
        errors=errors,
    )


async def _http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
    response = problem(
        request,
        status=exc.status_code,
        code=code,
        title=str(exc.detail) if exc.status_code < 500 else "Server error",
        detail=None,
    )
    if exc.headers:
        response.headers.update(exc.headers)
    return response


async def _unhandled_error(request: Request, exc: Exception) -> JSONResponse:
    log.exception("request.unhandled_exception", error_type=type(exc).__name__)
    return problem(
        request,
        status=500,
        code="internal_error",
        title="Internal error",
        detail="An unexpected error occurred.",
    )


def install_problem_handlers(app: FastAPI) -> None:
    app.add_exception_handler(VerityError, _verity_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(Exception, _unhandled_error)
