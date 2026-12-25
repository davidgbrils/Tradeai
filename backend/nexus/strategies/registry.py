"""Canonical strategy registry managing all 15 NEXUS strategies and live-eligibility gating."""

from __future__ import annotations

from typing import Any

from nexus.schemas.common import StrategyStatus
from nexus.strategies.base import BaseStrategy, StrategyMetadata
from nexus.strategies.ema_trend import EMATrendFollowingStrategy
from nexus.strategies.ict_2022 import ICT2022ModelStrategy
from nexus.strategies.ict_smc_suite import ICT_SMC_SUITE_CLASSES
from nexus.strategies.ml_hybrid import MLHybridStrategy
from nexus.strategies.price_action_suite import PRICE_ACTION_SUITE_CLASSES

ALL_BUILTIN_STRATEGIES: tuple[type[BaseStrategy], ...] = (
    EMATrendFollowingStrategy,
    ICT2022ModelStrategy,
    *ICT_SMC_SUITE_CLASSES,
    *PRICE_ACTION_SUITE_CLASSES,
    MLHybridStrategy,
)


class StrategyRegistry:
    """Thread-safe catalog of deterministic NEXUS strategies."""

    def __init__(self, *, load_builtins: bool = True) -> None:
        self._strategies: dict[str, type[BaseStrategy]] = {}
        if load_builtins:
            for cls in ALL_BUILTIN_STRATEGIES:
                self.register(cls)

    def register(self, strategy_cls: type[BaseStrategy], *, replace: bool = False) -> None:
        """Register a ``BaseStrategy`` subclass keyed by ``strategy_id``."""
        if not isinstance(strategy_cls, type) or not issubclass(strategy_cls, BaseStrategy):
            raise TypeError(f"Expected BaseStrategy subclass, got {strategy_cls!r}")
        sid = getattr(strategy_cls, "strategy_id", "").strip()
        if not sid:
            raise ValueError(f"Strategy class {strategy_cls.__name__} must define non-empty strategy_id.")
        if sid in self._strategies and not replace:
            raise ValueError(f"Strategy {sid!r} is already registered.")
        self._strategies[sid] = strategy_cls

    def unregister(self, strategy_id: str) -> None:
        """Remove a strategy from the registry if present."""
        self._strategies.pop(strategy_id.strip(), None)

    def __contains__(self, strategy_id: object) -> bool:
        return isinstance(strategy_id, str) and strategy_id.strip() in self._strategies

    def __len__(self) -> int:
        return len(self._strategies)

    def list_ids(self) -> list[str]:
        """Return all registered strategy IDs (validated baselines first, then alphabetical)."""
        return [meta.strategy_id for meta in self.list_strategies()]

    def list_strategies(self) -> list[StrategyMetadata]:
        """Return ``StrategyMetadata`` for all registered strategies."""
        metas = [cls().metadata for cls in self._strategies.values()]
        return sorted(
            metas,
            key=lambda m: (0 if m.status == StrategyStatus.BASELINE_VALIDATED else 1, m.strategy_id),
        )

    def get_class(self, strategy_id: str) -> type[BaseStrategy]:
        """Return the registered ``BaseStrategy`` subclass for ``strategy_id``."""
        key = strategy_id.strip()
        if key not in self._strategies:
            raise KeyError(f"Unknown strategy_id {strategy_id!r}. Registered: {sorted(self._strategies)}")
        return self._strategies[key]

    def get(self, strategy_id: str) -> StrategyMetadata:
        """Return ``StrategyMetadata`` for ``strategy_id``."""
        return self.get_class(strategy_id)().metadata

    def instantiate(self, strategy_id: str, params: dict[str, Any] | None = None) -> BaseStrategy:
        """Instantiate ``strategy_id`` with optional validated parameter overrides."""
        cls = self.get_class(strategy_id)
        return cls(params=params)

    def list_live_eligible(self) -> list[StrategyMetadata]:
        """Return ONLY strategies with ``StrategyStatus.BASELINE_VALIDATED``."""
        return [
            meta
            for meta in self.list_strategies()
            if meta.status == StrategyStatus.BASELINE_VALIDATED
        ]


_DEFAULT_REGISTRY: StrategyRegistry | None = None


def get_default_registry() -> StrategyRegistry:
    """Return singleton default ``StrategyRegistry`` populated with all 15 built-in strategies."""
    global _DEFAULT_REGISTRY
    if _DEFAULT_REGISTRY is None:
        _DEFAULT_REGISTRY = StrategyRegistry(load_builtins=True)
    return _DEFAULT_REGISTRY
