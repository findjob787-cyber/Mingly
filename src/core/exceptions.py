"""
Shared application exceptions. Routers catch these and translate them into
clean HTTP responses instead of leaking stack traces to the client.
"""
from fastapi import HTTPException, status


class AppError(HTTPException):
    """Base class for all expected/handled application errors."""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(status_code=status_code, detail={"code": code, "message": message})


class InvalidOTPError(AppError):
    def __init__(self, message: str = "The OTP is invalid or has expired."):
        super().__init__(status.HTTP_400_BAD_REQUEST, "INVALID_OTP", message)


class OTPAttemptsExceededError(AppError):
    def __init__(self, message: str = "Too many incorrect attempts. Request a new OTP."):
        super().__init__(status.HTTP_429_TOO_MANY_REQUESTS, "OTP_ATTEMPTS_EXCEEDED", message)


class OTPRateLimitedError(AppError):
    def __init__(self, message: str = "Please wait before requesting another OTP."):
        super().__init__(status.HTTP_429_TOO_MANY_REQUESTS, "OTP_RATE_LIMITED", message)


class OTPRequestLimitExceededError(AppError):
    def __init__(self, message: str = "Too many OTP requests. Try again later."):
        super().__init__(status.HTTP_429_TOO_MANY_REQUESTS, "OTP_REQUEST_LIMIT", message)


class NotFoundError(AppError):
    def __init__(self, message: str = "Resource not found."):
        super().__init__(status.HTTP_404_NOT_FOUND, "NOT_FOUND", message)


class UnauthorizedError(AppError):
    def __init__(self, message: str = "Authentication required."):
        super().__init__(status.HTTP_401_UNAUTHORIZED, "UNAUTHORIZED", message)


class ForbiddenError(AppError):
    def __init__(self, message: str = "You are not allowed to do this."):
        super().__init__(status.HTTP_403_FORBIDDEN, "FORBIDDEN", message)


class ValidationFailedError(AppError):
    def __init__(self, message: str):
        super().__init__(status.HTTP_422_UNPROCESSABLE_ENTITY, "VALIDATION_FAILED", message)


class SubscriptionRequiredError(AppError):
    """
    402 Payment Required. The frontend should treat this code specifically
    as "open the paywall popup", not as a generic error toast.
    """

    def __init__(self, message: str = "Subscribe to keep going."):
        super().__init__(status.HTTP_402_PAYMENT_REQUIRED, "SUBSCRIPTION_REQUIRED", message)
