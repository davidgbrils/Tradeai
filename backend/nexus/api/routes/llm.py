"""NineRouter / OpenAI-compatible LLM gateway config, discovery, probe, usage, and playground routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from nexus.api.deps import LLM_API_KEY_SECRET_KEY, NexusRuntime, get_runtime, require_auth
from nexus.schemas.llm import LLMPromptTestRequest
from nexus.security.secrets import redact_dict

router = APIRouter(prefix="/llm", tags=["llm"])


class LLMConfigUpdateRequest(BaseModel):
    provider: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    enabled: bool | None = None
    default_model: str | None = None
    orchestrator_model: str | None = None
    reasoning_model: str | None = None
    fast_model: str | None = None
    sentiment_model: str | None = None
    evaluation_model: str | None = None
    fallback_model: str | None = None
    timeout_seconds: float | None = Field(default=None, gt=0.0, le=600.0)
    max_retries: int | None = Field(default=None, ge=0, le=10)
    max_concurrency: int | None = Field(default=None, ge=1, le=32)
    daily_budget_usd: float | None = Field(default=None, ge=0.0)


class AgentRoutingUpdateRequest(BaseModel):
    overrides: dict[str, str | None]


def _masked_config(runtime: NexusRuntime) -> dict[str, Any]:
    # NineRouterGateway.get_config() masks api_key via mask_secret() and never includes raw secret.
    return runtime.llm_gateway.get_config().model_dump(mode="json")


@router.get("/config")
def get_llm_config(runtime: NexusRuntime = Depends(get_runtime)) -> dict[str, Any]:
    return _masked_config(runtime)


async def _update_llm_config(
    body: LLMConfigUpdateRequest,
    actor: str,
    runtime: NexusRuntime,
) -> dict[str, Any]:
    gw = runtime.llm_gateway
    current = gw.get_config()
    updates = body.model_dump(exclude_none=True)
    raw_api_key = updates.pop("api_key", None)

    if raw_api_key is not None:
        cleaned = raw_api_key.strip()
        if cleaned:
            runtime.secret_store.set_secret(LLM_API_KEY_SECRET_KEY, cleaned)
            gw.set_api_key(cleaned, persist=True)
        else:
            runtime.secret_store.delete_secret(LLM_API_KEY_SECRET_KEY)
            gw.set_api_key(None, persist=True)

    base_url_changed = "base_url" in updates and updates["base_url"] != current.base_url
    next_cfg = current.model_copy(update=updates)
    gw._config = gw._config.model_copy(update=updates)
    if base_url_changed and gw._client is not None and gw._owns_client:
        old_client = gw._client
        gw._client = None
        await old_client.aclose()
    if "max_concurrency" in updates:
        import asyncio

        gw._semaphore = asyncio.Semaphore(max(1, int(updates["max_concurrency"])))
    if updates.get("enabled") is False:
        gw._config = gw._config.model_copy(update={"status": "DISABLED"})
    runtime.persist_llm_config(gw.get_config())

    runtime.audit.log(
        actor=actor,
        action="llm.config_updated",
        resource_type="llm_config",
        resource_id="ninerouter",
        details=redact_dict({**updates, "api_key_updated": raw_api_key is not None}),
    )
    return _masked_config(runtime)


@router.put("/config")
async def put_llm_config(
    body: LLMConfigUpdateRequest,
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    return await _update_llm_config(body, actor, runtime)


@router.patch("/config")
async def patch_llm_config(
    body: LLMConfigUpdateRequest,
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    return await _update_llm_config(body, actor, runtime)


@router.get("/health")
def get_llm_health(runtime: NexusRuntime = Depends(get_runtime)) -> dict[str, Any]:
    return redact_dict(runtime.llm_gateway.get_health())


@router.post("/test")
async def test_llm_connection_alias(
    _actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    return redact_dict(await runtime.llm_gateway.test_connection())


@router.post("/test-connection")
async def test_llm_connection(
    _actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    return redact_dict(await runtime.llm_gateway.test_connection())


@router.get("/models")
async def list_llm_models(
    refresh: bool = Query(default=False),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    if refresh:
        models = await runtime.llm_gateway.discover_models(raise_on_error=False)
    else:
        models = runtime.llm_gateway.get_known_models()
    return [m.model_dump(mode="json") for m in models]


@router.post("/models/{model_id:path}/probe")
async def probe_llm_model(
    model_id: str,
    _actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    caps = await runtime.llm_gateway.probe_capabilities(model_id)
    return caps.model_dump(mode="json")


@router.get("/usage")
def get_llm_usage(
    period_label: str = Query(default="24h"),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    return runtime.llm_gateway.get_usage_summary(period_label=period_label).model_dump(mode="json")


@router.get("/requests")
def get_llm_requests(
    limit: int = Query(default=50, ge=1, le=500),
    agent_id: str | None = Query(default=None),
    model_id: str | None = Query(default=None),
    runtime: NexusRuntime = Depends(get_runtime),
) -> list[dict[str, Any]]:
    logs = runtime.llm_gateway.list_request_logs(limit=limit, agent_id=agent_id, model_id=model_id)
    return [redact_dict(item.model_dump(mode="json")) for item in logs]


@router.post("/test-prompt")
async def test_llm_prompt(
    body: dict[str, Any],
    _actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    # Accept both frontend {model, prompt} and schema {model_id, prompt}.
    prompt_text = str(body.get("prompt") or "").strip()
    if not prompt_text:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="prompt is required.")
    req = LLMPromptTestRequest(
        prompt=prompt_text,
        system_prompt=str(body.get("system_prompt") or "You are a concise quantitative trading assistant. Respond clearly."),
        model_id=body.get("model_id") or body.get("model") or None,
        llm_role=str(body.get("llm_role") or "fast"),
        temperature=float(body.get("temperature", 0.1)),
        max_tokens=int(body.get("max_tokens", 256)),
    )
    resp = await runtime.llm_gateway.test_prompt(req)
    return resp.model_dump(mode="json")


@router.get("/agent-routing")
def get_agent_routing(runtime: NexusRuntime = Depends(get_runtime)) -> dict[str, Any]:
    llm_agents = ["M00_ATLAS", "A04_MACRO", "A05_PULSE", "E02_METRIC", "E03_SCRIBE"]
    cfg = runtime.llm_gateway.get_config()
    overrides = dict(getattr(runtime.llm_gateway, "_agent_model_overrides", {}))
    routing = {
        aid: {
            "override": overrides.get(aid),
            "resolved_model": runtime.llm_gateway.resolve_model(agent_id=aid),
        }
        for aid in llm_agents
    }
    return {
        "role_slots": {
            "default": cfg.default_model,
            "orchestrator": cfg.orchestrator_model,
            "reasoning": cfg.reasoning_model,
            "fast": cfg.fast_model,
            "sentiment": cfg.sentiment_model,
            "evaluation": cfg.evaluation_model,
            "fallback": cfg.fallback_model,
        },
        "agent_routing": routing,
        "overrides": overrides,
    }


@router.put("/agent-routing")
def update_agent_routing(
    body: AgentRoutingUpdateRequest,
    actor: str = Depends(require_auth),
    runtime: NexusRuntime = Depends(get_runtime),
) -> dict[str, Any]:
    for aid, model_id in body.overrides.items():
        runtime.llm_gateway.set_agent_model_override(aid, model_id or None)
    overrides = dict(getattr(runtime.llm_gateway, "_agent_model_overrides", {}))
    runtime.persist_llm_config(runtime.llm_gateway.get_config(), routing=overrides)
    runtime.audit.log(
        actor=actor,
        action="llm.agent_routing_updated",
        resource_type="llm_routing",
        resource_id="ninerouter",
        details={"overrides": overrides},
    )
    return get_agent_routing(runtime)
