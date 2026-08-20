"""Domain-level exception hierarchy.

Services raise these; the API and web layers translate them into HTTP
responses. Nothing below the presentation layer ever imports `abort`.
"""

from __future__ import annotations

from typing import Any


class ZamPredictError(Exception):
    """Base class for every recoverable application error."""

    status_code = 400
    code = "application_error"

    def __init__(self, message: str, *, details: Any = None, code: str | None = None):
        super().__init__(message)
        self.message = message
        self.details = details
        if code:
            self.code = code

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"error": {"code": self.code, "message": self.message}}
        if self.details is not None:
            payload["error"]["details"] = self.details
        return payload


class ValidationError(ZamPredictError):
    status_code = 422
    code = "validation_error"


class NotFoundError(ZamPredictError):
    status_code = 404
    code = "not_found"


class AuthorizationError(ZamPredictError):
    status_code = 403
    code = "forbidden"


class AuthenticationError(ZamPredictError):
    status_code = 401
    code = "unauthenticated"


class ConflictError(ZamPredictError):
    status_code = 409
    code = "conflict"


class RateLimitError(ZamPredictError):
    status_code = 429
    code = "rate_limited"


class InsufficientDataError(ZamPredictError):
    """Raised when an analytical routine cannot run on the available history."""

    status_code = 422
    code = "insufficient_data"

    def __init__(self, message: str, *, required: int = 0, available: int = 0):
        super().__init__(message, details={"required": required, "available": available})
        self.required = required
        self.available = available


class IngestionError(ZamPredictError):
    status_code = 422
    code = "ingestion_error"


class PaymentValidationError(ZamPredictError):
    """The payment request itself is wrong — a bad phone number, wrong network.

    Separate from :class:`ValidationError` so the checkout form can surface the
    message against the offending field instead of as a page-level failure.
    """

    status_code = 422
    code = "payment_validation_error"

    def __init__(self, message: str, *, field: str | None = None, details: Any = None):
        super().__init__(message, details=details)
        self.field = field


class PaymentProviderError(ZamPredictError):
    """The mobile-money provider was unreachable or answered unusably.

    502 rather than 500: the fault is upstream, and the user's own request was
    perfectly valid, so the page tells them to try again rather than apologising
    for a bug.
    """

    status_code = 502
    code = "payment_provider_error"

    def __init__(self, message: str, *, details: Any = None, cause: Exception | None = None):
        super().__init__(message, details=details)
        self.cause = cause


class ModelTrainingError(ZamPredictError):
    status_code = 500
    code = "model_training_error"


class ReportGenerationError(ZamPredictError):
    status_code = 500
    code = "report_generation_error"
