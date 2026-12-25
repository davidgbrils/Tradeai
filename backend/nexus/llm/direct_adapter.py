"""Optional direct OpenAI-compatible adapter keeping NineRouter as the default gateway."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
from pydantic import SecretStr
from sqlalchemy.orm import Session

from nexus.config import NexusSettings
from nexus.core.event_bus import EventBus
from nexus.llm.gateway import NineRouterGateway
from nexus.schemas.llm import LLMModelInfo, LLMProviderConfig
from nexus.security.secrets import SecretStore


class DirectOpenAICompatibleAdapter(NineRouterGateway):
    """Direct provider adapter without an intermediate NineRouter fallback proxy.

    Use this only when connecting directly to an OpenAI-compatible upstream provider;
    ``NineRouterGateway`` remains the default local-first gateway.
    """

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | SecretStr | None = None,
        default_model: str = "",
        fallback_model: str = "",
        config: LLMProviderConfig | None = None,
        settings: NexusSettings | None = None,
        secret_store: SecretStore | None = None,
        require_api_key: bool = True,
        http_client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        db_session_factory: Callable[[], Session] | None = None,
        event_bus: EventBus | None = None,
        manual_models: list[LLMModelInfo | str] | None = None,
        agent_model_overrides: dict[str, str] | None = None,
        pricing_table: dict[str, tuple[float, float]] | None = None,
        circuit_failure_threshold: int = 3,
        circuit_cooldown_seconds: float = 30.0,
        cache_ttl_seconds: float = 60.0,
        router_handles_fallback: bool = False,
        **kwargs: Any,
    ) -> None:
        if config is None:
            config = LLMProviderConfig(
                provider="direct_openai_compatible",
                base_url=base_url,
                default_model=default_model,
                fallback_model=fallback_model,
                enabled=True,
            )
        super().__init__(
            config=config,
            settings=settings,
            api_key=api_key,
            secret_store=secret_store,
            require_api_key=require_api_key,
            http_client=http_client,
            transport=transport,
            db_session_factory=db_session_factory,
            event_bus=event_bus,
            manual_models=manual_models,
            agent_model_overrides=agent_model_overrides,
            pricing_table=pricing_table,
            circuit_failure_threshold=circuit_failure_threshold,
            circuit_cooldown_seconds=circuit_cooldown_seconds,
            cache_ttl_seconds=cache_ttl_seconds,
            router_handles_fallback=router_handles_fallback,
            **kwargs,
        )


def create_default_gateway(**kwargs: Any) -> NineRouterGateway:
    """Factory returning the default NineRouter-backed gateway."""
    return NineRouterGateway(**kwargs)


def create_direct_adapter(
    base_url: str,
    *,
    api_key: str | SecretStr | None = None,
    default_model: str = "",
    fallback_model: str = "",
    **kwargs: Any,
) -> DirectOpenAICompatibleAdapter:
    """Factory returning an optional direct OpenAI-compatible provider adapter."""
    return DirectOpenAICompatibleAdapter(
        base_url=base_url,
        api_key=api_key,
        default_model=default_model,
        fallback_model=fallback_model,
        **kwargs,
    )
