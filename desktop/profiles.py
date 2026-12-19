"""Explicit role allocations shared by reproducible desktop profiles."""

from __future__ import annotations

DEEPSEEK_BALANCED_ROLES = frozenset(
    {
        "Market Analyst",
        "News Analyst",
        "Neutral Analyst",
        "Bull Researcher",
        "Bear Researcher",
        "Memory Log",
    }
)
BALANCED_BUDGET = {
    "enabled": True,
    "deepseek_max_requests": 18,
    "deepseek_max_output_tokens": 4096,
    "deepseek_in_backtest": True,
}


def trio_routes():
    """Keep manager decisions on Codex and separate the three risk opinions."""
    routes = balanced_routes()
    for role, spec in routes.items():
        if role in {"News Analyst", "Sentiment Analyst", "Aggressive Analyst"}:
            routes[role] = {"provider": "agy_cli", "model": "gemini-4-neon-high", "effort": "high"}
        elif spec["provider"] == "codex_cli":
            spec.update(model="gpt-6.2-sol", effort="high")
    return routes


def codex_route(role):
    return {
        "provider": "codex_cli",
        "model": "gpt-6.1-sol",
        "effort": "high"
        if role == "Portfolio Manager"
        else "medium"
        if role in ("Research Manager", "Trader", "Conservative Analyst")
        else "low",
    }


def balanced_routes(include_antigravity=False, role_names=None):
    if role_names is None:
        from desktop.model_routing import ROLE_NAMES

        role_names = ROLE_NAMES
    routes = {}
    for role in role_names:
        if role in DEEPSEEK_BALANCED_ROLES:
            routes[role] = {
                "provider": "deepseek",
                "model": "deepseek-flash",
                # Vietnamese analyst/debate reports hit 2048 even at low
                # effort in installed acceptance. Keep memory inexpensive,
                # without forcing truncated analysis through the quality gate.
                "max_tokens": 2048 if role == "Memory Log" else 4096,
                "effort": "low",
            }
        elif role == "Sentiment Analyst" and include_antigravity:
            routes[role] = {"provider": "agy_cli", "model": "gemini-3.8-flash-high"}
        else:
            routes[role] = codex_route(role)
    return routes
