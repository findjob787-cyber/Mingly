"""
Uniform API responses + global error handling.

Every error leaves the API in one shape, with a proper HTTP status:

    {"success": false, "code": "VALIDATION_FAILED", "message": "Enter a valid email address."}

- AppError (expected business errors)  -> its own status + friendly message
- Request validation (422)              -> first field error, human-readable
- 404 / 405 from routing                -> short friendly message
- ANY unexpected exception (500)        -> generic "Something went wrong..."
  The real exception is logged server-side with a reference id and is NEVER
  sent to the client (no stack traces, SQL, provider errors, keys).

Successful actions can use ok(message, **data) to return
{"success": true, "message": "...", ...data}.
"""
import logging
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.core.exceptions import AppError

log = logging.getLogger("mingly")

GENERIC_ERROR = "We couldn't complete your request right now. Please try again in a moment."

_STATUS_MESSAGES = {
    400: ("BAD_REQUEST", "That request couldn't be processed. Please check and try again."),
    401: ("UNAUTHORIZED", "Your session has expired. Please log in again."),
    403: ("FORBIDDEN", "You don't have access to this."),
    404: ("NOT_FOUND", "We couldn't find what you were looking for."),
    405: ("METHOD_NOT_ALLOWED", "This action isn't allowed."),
    413: ("TOO_LARGE", "That file is too large."),
    429: ("TOO_MANY_REQUESTS", "Too many attempts. Please wait a moment and try again."),
}


def error_body(code: str, message: str) -> dict:
    return {"success": False, "code": code, "message": message}


def ok(message: str, **data) -> dict:
    return {"success": True, "message": message, **data}


def _friendly_field(loc) -> str:
    parts = [str(p) for p in loc if p not in ("body", "query", "path")]
    return parts[-1].replace("_", " ") if parts else "input"


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError):
        detail = exc.detail if isinstance(exc.detail, dict) else {"code": "ERROR", "message": str(exc.detail)}
        return JSONResponse(
            status_code=exc.status_code,
            content=error_body(detail.get("code", "ERROR"), detail.get("message", GENERIC_ERROR)),
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        errors = exc.errors()
        message = "Please check your details and try again."
        if errors:
            first = errors[0]
            raw = str(first.get("msg", ""))
            # pydantic prefixes custom ValueErrors with "Value error, "
            raw = raw.removeprefix("Value error, ")
            field = _friendly_field(first.get("loc", ()))
            if first.get("type") == "missing":
                message = f"Please fill in {field}."
            elif raw:
                message = raw if first.get("type") == "value_error" else f"{field.capitalize()}: {raw}"
        return JSONResponse(status_code=422, content=error_body("VALIDATION_FAILED", message))

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        if isinstance(exc.detail, dict) and "message" in exc.detail:
            return JSONResponse(
                status_code=exc.status_code,
                content=error_body(exc.detail.get("code", "ERROR"), exc.detail["message"]),
            )
        code, message = _STATUS_MESSAGES.get(exc.status_code, ("ERROR", GENERIC_ERROR))
        return JSONResponse(status_code=exc.status_code, content=error_body(code, message))

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        ref = uuid.uuid4().hex[:10]
        # Logged with a reference id for debugging; the client only ever
        # sees the generic message + the reference.
        log.exception("Unhandled error ref=%s path=%s", ref, request.url.path)
        return JSONResponse(
            status_code=500,
            content={**error_body("INTERNAL_ERROR", GENERIC_ERROR), "ref": ref},
        )
