"""Model gateway: canonical messages, the Anthropic adapter, routing with fallback,
usage/cost tracking and local embeddings (ADR-0005, ADR-0015)."""

from verity.llm.catalog import DEFAULT_MODELS, ModelCatalog, ModelInfo, Price
from verity.llm.errors import (
    BudgetExceededError,
    ModelConfigurationError,
    ModelError,
    ModelNotFoundError,
    ModelOutputError,
    ModelRefusalError,
    ModelRequestError,
    ModelUnavailableError,
)
from verity.llm.gateway import ModelGateway, Structured
from verity.llm.router import CircuitBreakers, ModelRouter
from verity.llm.types import (
    ChatRequest,
    ChatResponse,
    Completed,
    ImagePart,
    Message,
    ProviderPart,
    StreamEvent,
    TextDelta,
    TextPart,
    ToolCallPart,
    ToolResultPart,
    ToolSpec,
    Usage,
)
from verity.llm.untrusted import UNTRUSTED_NOTICE, untrusted_block
from verity.llm.usage import UsageRecorder, UsageSummary

__all__ = [
    "DEFAULT_MODELS",
    "UNTRUSTED_NOTICE",
    "BudgetExceededError",
    "ChatRequest",
    "ChatResponse",
    "CircuitBreakers",
    "Completed",
    "ImagePart",
    "Message",
    "ModelCatalog",
    "ModelConfigurationError",
    "ModelError",
    "ModelGateway",
    "ModelInfo",
    "ModelNotFoundError",
    "ModelOutputError",
    "ModelRefusalError",
    "ModelRequestError",
    "ModelRouter",
    "ModelUnavailableError",
    "Price",
    "ProviderPart",
    "StreamEvent",
    "Structured",
    "TextDelta",
    "TextPart",
    "ToolCallPart",
    "ToolResultPart",
    "ToolSpec",
    "Usage",
    "UsageRecorder",
    "UsageSummary",
    "untrusted_block",
]
