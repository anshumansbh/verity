"""Model gateway errors. ``fallback`` says whether another model may be tried."""

from typing import ClassVar

from verity.kernel.errors import VerityError


class ModelError(VerityError):
    code = "model_error"
    status = 502
    title = "Model call failed"
    fallback: ClassVar[bool] = False


class ModelUnavailableError(ModelError):
    """Overloaded, rate limited, 5xx, timeout or network failure."""

    code = "model_unavailable"
    status = 503
    title = "Model temporarily unavailable"
    fallback = True


class ModelNotFoundError(ModelError):
    """Unknown or retired model id — a configuration problem, but another model may work."""

    code = "model_not_found"
    status = 503
    title = "Model not available"
    fallback = True


class ModelConfigurationError(ModelError):
    """Missing/invalid API key, no permission, billing problem. Retrying won't help."""

    code = "model_misconfigured"
    status = 503
    title = "Model provider is not configured"


class ModelRequestError(ModelError):
    """The provider rejected the request itself (bad parameters, prompt too long)."""

    code = "model_request_rejected"
    title = "Model request rejected"


class ModelRefusalError(ModelError):
    code = "model_refused"
    status = 422
    title = "The model declined the request"


class ModelOutputError(ModelError):
    """Output didn't match the requested schema, or was cut off."""

    code = "model_output_invalid"
    title = "Model output invalid"


class BudgetExceededError(VerityError):
    code = "budget_exceeded"
    status = 429
    title = "Model budget exceeded"
