"""Aggregated API v1 routers for NEXUS Quantitative Trading Terminal."""

from __future__ import annotations

from nexus.api.routes import (
    accounts,
    agents,
    backtest,
    health,
    llm,
    market,
    ml,
    office,
    settings,
    strategies,
    trading,
    workflows,
)

ALL_V1_ROUTERS = (
    health.router,
    accounts.router,
    market.router,
    strategies.router,
    trading.router,
    backtest.router,
    ml.router,
    agents.router,
    workflows.router,
    llm.router,
    office.router,
    settings.router,
)

__all__ = ["ALL_V1_ROUTERS"]
