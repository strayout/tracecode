"""Exception classes for microhttp."""


class HTTPRouterError(Exception):
    """Base error for routing and path handling."""


class BadRouteError(HTTPRouterError):
    """Raised when a route pattern is invalid."""


class NotFoundError(HTTPRouterError):
    """Raised when no route matches the request path."""


class MethodNotAllowedError(HTTPRouterError):
    """Raised when a path matches routes but not for the requested HTTP method."""

    def __init__(self, allowed_methods: set[str]):
        self.allowed_methods = sorted(allowed_methods)
        super().__init__(f"Method not allowed; allowed: {', '.join(self.allowed_methods)}")
