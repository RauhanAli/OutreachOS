from fastapi import HTTPException, status


class AppError(Exception):
    """Domain error that maps to an HTTP response. Services raise these; routers don't need try/except."""

    status_code = status.HTTP_400_BAD_REQUEST
    code = "bad_request"

    def __init__(self, message: str, *, code: str | None = None, details: dict | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        self.details = details or {}


class NotFound(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"


class Forbidden(AppError):
    status_code = status.HTTP_403_FORBIDDEN
    code = "forbidden"


class Conflict(AppError):
    status_code = status.HTTP_409_CONFLICT
    code = "conflict"


class LimitExceeded(AppError):
    status_code = status.HTTP_402_PAYMENT_REQUIRED
    code = "plan_limit_exceeded"


class NotConfigured(AppError):
    status_code = status.HTTP_412_PRECONDITION_FAILED
    code = "integration_not_configured"


class RateLimited(AppError):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    code = "rate_limited"


def unauthorized(msg: str = "Not authenticated") -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "unauthorized", "message": msg})
