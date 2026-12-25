"""Minimal WSGI adapter wrapping microhttp.Router."""

from __future__ import annotations

from typing import Any, Callable

from .errors import MethodNotAllowedError, NotFoundError
from .router import Router


class WSGIApp:
    """Dispatches WSGI environ dicts through a Router."""

    def __init__(self, router: Router) -> None:
        self.router = router

    def __call__(
        self,
        environ: dict[str, Any],
        start_response: Callable[[str, list[tuple[str, str]]], Any],
    ) -> list[bytes]:
        raw_path = environ.get("RAW_URI") or environ.get("PATH_INFO") or "/"
        method = environ.get("REQUEST_METHOD", "GET")
        try:
            match = self.router.match(raw_path, method=method)
        except NotFoundError:
            start_response("404 Not Found", [("Content-Type", "text/plain")])
            return [b"Not Found"]
        except MethodNotAllowedError as exc:
            headers = [
                ("Content-Type", "text/plain"),
                ("Allow", ", ".join(exc.allowed_methods)),
            ]
            start_response("405 Method Not Allowed", headers)
            return [b"Method Not Allowed"]

        body = match.route.handler(**match.params)
        payload = body.encode("utf-8") if isinstance(body, str) else bytes(body)
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [payload]
