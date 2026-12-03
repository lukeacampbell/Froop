"""WEB-T01: the FastAPI app, its error handling, and its request log."""
import json
import logging
import sys

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from .errors import ApiError, error_body
from .routes import router

logger = logging.getLogger("froop.api")
if not logger.handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


def _log(**fields):
    """One JSON line. Only the fields named here are ever logged (WEB-005, OPS-I04):
    never headers, query strings, bodies, or exception text."""
    logger.info(json.dumps({"component": "api", **fields}))


PREFLIGHT_PATH = "/{path:path}"


def _route_label(request: Request) -> str:
    """The route template for the log, never the path the client sent."""
    path = getattr(request.scope.get("route"), "path", None)
    if path is None:
        return "unmatched"
    if path == PREFLIGHT_PATH:
        # The preflight catch-all also half-matches any unknown path with another method.
        return "preflight" if request.method == "OPTIONS" else "unmatched"
    return path


def create_app() -> FastAPI:
    # No docs or schema routes: `GET /health` is the only route without sign-in.
    app = FastAPI(title="Froop API", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    def health():
        # Reads nothing: no table, no bucket, no secret.
        return {"status": "ok"}

    @app.options(PREFLIGHT_PATH, include_in_schema=False)
    def preflight():
        # A browser's CORS preflight carries no token (WEB-T03). API Gateway adds the
        # CORS headers; this only answers, and returns nothing about any route.
        return Response(status_code=204)

    app.include_router(router)

    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError):
        return JSONResponse(error_body(exc.code, exc.message), status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        # A fixed message: validation details can repeat what the client sent.
        return JSONResponse(
            error_body("invalid_request", "The request has a missing, unknown, or invalid field."),
            status_code=400,
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        if exc.status_code in (404, 405):
            return JSONResponse(error_body("not_found", "No such endpoint."), status_code=404)
        if 400 <= exc.status_code < 500:
            return JSONResponse(error_body("invalid_request", "The request is not valid."), status_code=400)
        return JSONResponse(error_body("internal_error", "Something went wrong."), status_code=500)

    @app.middleware("http")
    async def log_requests(request: Request, call_next):
        try:
            response = await call_next(request)
        except Exception as exc:  # noqa: BLE001 - the last line of defense
            _log(event="unhandled_exception", errorType=type(exc).__name__)
            response = JSONResponse(error_body("internal_error", "Something went wrong."), status_code=500)
        _log(
            method=request.method,
            route=_route_label(request),
            status=response.status_code,
            sub=getattr(request.state, "sub", None),
        )
        return response

    return app
