from collections import OrderedDict, deque
import logging
from math import ceil
from time import monotonic
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

logger = logging.getLogger("codeatlas.http")


def error_response(request: Request, status: int, code: str, message: str, detail=None, headers=None):
    return JSONResponse({
        "detail": message if detail is None else detail,
        "error": {"code": code, "message": message, "request_id": request.state.request_id},
    }, status_code=status, headers=headers)


class ApiOperationsMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, limit: int, max_clients: int):
        super().__init__(app)
        self.limit = limit
        self.max_clients = max_clients
        self.clients: OrderedDict[str, deque[float]] = OrderedDict()

    def retry_after(self, ip: str) -> int | None:
        now = monotonic()
        bucket = self.clients.get(ip)
        if bucket is None:
            if len(self.clients) >= self.max_clients:
                self.clients.popitem(last=False)
            bucket = self.clients[ip] = deque()
        self.clients.move_to_end(ip)
        while bucket and now - bucket[0] >= 60:
            bucket.popleft()
        if len(bucket) >= self.limit:
            return max(1, ceil(60 - (now - bucket[0])))
        bucket.append(now)
        return None

    async def dispatch(self, request: Request, call_next):
        request.state.request_id = uuid4().hex
        retry = self.retry_after(request.client.host if request.client else "unknown") if (
            request.url.path.startswith("/api/") and request.method != "OPTIONS"
        ) else None
        if retry:
            response = error_response(request, 429, "rate_limited", "Too many requests",
                                      headers={"Retry-After": str(retry)})
        else:
            try:
                response = await call_next(request)
            except Exception:
                logger.exception("Request %s failed", request.state.request_id)
                response = error_response(request, 500, "internal_error", "An internal error occurred")
        response.headers["X-Request-ID"] = request.state.request_id
        return response


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exception: HTTPException):
        message = exception.detail if isinstance(exception.detail, str) else "Request failed"
        return error_response(request, exception.status_code, f"http_{exception.status_code}", message,
                              exception.detail, exception.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exception: RequestValidationError):
        fields = [{key: issue[key] for key in ("loc", "msg", "type")} for issue in exception.errors()]
        return error_response(request, 422, "invalid_request", "Check the request fields", fields)
