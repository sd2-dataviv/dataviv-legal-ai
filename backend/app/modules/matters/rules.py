"""Matter rules the database enforces (migration 0019) turned into plain answers instead of a 500.

The API checks these rules first wherever it can, with the same words. The triggers are the backstop for code
paths that do not check yet: SQLSTATE DV409 = the matter is closed (409); DV422 = this person cannot hold that
place on a matter (422).
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError

from app.core.permissions import CLOSED_MATTER

RULES = {"DV409": (409, "Conflict"), "DV422": (422, "Cannot process")}


def _sqlstate(exc: DBAPIError) -> str | None:
    for err in (exc.orig, getattr(exc.orig, "__cause__", None)):
        code = getattr(err, "sqlstate", None) or getattr(err, "pgcode", None)
        if isinstance(code, str):
            return code
    return None


def _message(exc: DBAPIError, code: str) -> str:
    cause = getattr(exc.orig, "__cause__", None)
    text = getattr(cause, "message", None)
    if isinstance(text, str) and text:
        return text
    return CLOSED_MATTER if code == "DV409" else "This person cannot hold that place on a matter."


def install(app: FastAPI) -> None:
    @app.exception_handler(DBAPIError)
    async def _matter_rule(request: Request, exc: DBAPIError) -> JSONResponse:
        code = _sqlstate(exc)
        if code not in RULES:
            raise exc  # anything else stays a server error, logged as before
        status, title = RULES[code]
        return JSONResponse(
            status_code=status,
            media_type="application/problem+json",
            content={"type": "about:blank", "title": title, "status": status, "detail": _message(exc, code)},
        )
