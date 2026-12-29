"""Observability helpers for request logging."""

from __future__ import annotations

import logging
import time
import uuid

from fastapi import Request
from sentry_sdk.types import Event, Hint
from starlette.middleware.base import BaseHTTPMiddleware


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, logger: logging.Logger) -> None:
        super().__init__(app)
        self.logger = logger

    async def dispatch(self, request: Request, call_next):
        request_id = request.headers.get("x-request-id", str(uuid.uuid4()))
        request.state.request_id = request_id
        start = time.perf_counter()
        response = await call_next(request)
        duration_ms = (time.perf_counter() - start) * 1000
        self.logger.info(
            "request complete",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": round(duration_ms, 2),
            },
        )
        response.headers["X-Request-ID"] = request_id
        return response


def remove_private_data(event: Event, hint: Hint) -> Event:
    """Keep only the method and address of the request in a Sentry report."""
    request = event.get("request", {})
    event["request"] = {k: request[k] for k in ("method", "url") if k in request}
    for error in event.get("exception", {}).get("values", []):
        # PostgreSQL repeats the row's values on its DETAIL line
        error["value"] = str(error.get("value", "")).split("\nDETAIL:")[0]
    return event
