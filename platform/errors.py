"""Typed errors for the platform layer. Messages never contain secrets."""
from __future__ import annotations


class PlatformError(Exception):
    """An expected, user-safe platform failure.

    ``code`` is stable for API clients; ``status`` is the suggested HTTP
    status. ``message`` must be safe to show to the caller.
    """

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status

    def to_dict(self) -> dict:
        return {"error": {"code": self.code, "message": self.message}}


def bad_request(message: str, code: str = "bad_request") -> PlatformError:
    return PlatformError(code, message, 400)


def not_found(what: str = "Resource") -> PlatformError:
    return PlatformError("not_found", f"{what} not found.", 404)


def forbidden(message: str, code: str = "forbidden") -> PlatformError:
    return PlatformError(code, message, 403)


def conflict(message: str, code: str = "conflict") -> PlatformError:
    return PlatformError(code, message, 409)


def unauthorized(message: str = "Authentication required.") -> PlatformError:
    return PlatformError("unauthorized", message, 401)
