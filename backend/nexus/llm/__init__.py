"""NEXUS LLM gateway, direct adapter, and versioned prompt registry exports."""

from nexus.llm.direct_adapter import (
    DirectOpenAICompatibleAdapter,
    create_default_gateway,
    create_direct_adapter,
)
from nexus.llm.gateway import (
    CircuitBreakerState,
    LLMBudgetExceededError,
    LLMCircuitOpenError,
    LLMError,
    LLMResponse,
    LLMUnavailableError,
    ModelCapabilities,
    NineRouterGateway,
)
from nexus.llm.prompts import (
    PROMPT_REGISTRY,
    PromptTemplate,
    build_prompt_messages,
    get_prompt,
    list_prompts,
    strip_thinking_tags,
)

__all__ = [
    "CircuitBreakerState",
    "DirectOpenAICompatibleAdapter",
    "LLMBudgetExceededError",
    "LLMCircuitOpenError",
    "LLMError",
    "LLMResponse",
    "LLMUnavailableError",
    "ModelCapabilities",
    "NineRouterGateway",
    "PROMPT_REGISTRY",
    "PromptTemplate",
    "build_prompt_messages",
    "create_default_gateway",
    "create_direct_adapter",
    "get_prompt",
    "list_prompts",
    "strip_thinking_tags",
]
