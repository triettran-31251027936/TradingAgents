"""The balanced preset must remain equal across the source, UI metadata and budget."""

import copy
import json
from collections import Counter
from pathlib import Path

import pytest

from desktop.budget import PaidBudget, constrain, validate_config
from desktop.model_routing import ROLE_NAMES
from desktop.profiles import BALANCED_BUDGET, DEEPSEEK_BALANCED_ROLES, balanced_routes
from tradingagents.default_config import DEFAULT_CONFIG


def balanced_config():
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg.update(
        llm_provider="codex_cli",
        quick_think_llm="gpt-6-luna",
        deep_think_llm="gpt-6.1-sol",
        desktop_role_models=balanced_routes(),
        desktop_budget=dict(BALANCED_BUDGET),
        max_tool_rounds=6,
    )
    return cfg


def test_balanced_providers_cover_every_original_role_once():
    routes = balanced_routes()
    assert set(routes) == set(ROLE_NAMES)
    assert Counter(r["provider"] for r in routes.values()) == {
        "codex_cli": 7,
        "deepseek": 6,
    }
    assert {
        role for role, s in routes.items() if s["provider"] == "deepseek"
    } == DEEPSEEK_BALANCED_ROLES
    assert routes["Portfolio Manager"] == {
        "provider": "codex_cli",
        "model": "gpt-6.1-sol",
        "effort": "high",
    }
    assert routes["Sentiment Analyst"]["provider"] == "codex_cli"
    # The live acceptance measured three API turns per analyst, versus one
    # per risk role. Split tool-heavy analysts across both providers.
    assert routes["Fundamentals Analyst"]["provider"] == "codex_cli"
    assert routes["Neutral Analyst"]["provider"] == "deepseek"
    assert all(
        r["model"] == "deepseek-flash" for r in routes.values() if r["provider"] == "deepseek"
    )


def test_balanced_preset_is_not_blocked_by_retired_one_request_limit():
    cfg = balanced_config()
    validate_config(cfg)
    cfg["desktop_budget"]["deepseek_max_requests"] = 1
    with pytest.raises(ValueError, match="ngân sách"):
        validate_config(cfg)


def test_budget_allows_tool_loops_but_stops_after_explicit_cap():
    cfg = balanced_config()
    budget = PaidBudget(cfg)
    # Two analysts retain all six tool rounds and a final report. Add both
    # researchers, neutral risk and one Memory reflection.
    expected = 2 * (cfg["max_tool_rounds"] + 1) + 2 + 1 + 1
    assert expected == 18
    for _ in range(expected):
        budget.reserve("deepseek")
    with pytest.raises(ValueError):
        budget.reserve("deepseek")
    assert budget.summary()["deepseek_attempts"] == expected


def test_every_paid_role_is_capped_without_sdk_retry():
    cfg = balanced_config()
    for role, spec in cfg["desktop_role_models"].items():
        if spec["provider"] == "deepseek":
            kwargs = constrain(cfg, spec)
            assert kwargs["max_tokens"] == (2048 if role == "Memory Log" else 4096)
            assert kwargs["llm_max_retries"] == 0


def test_meta_exposes_same_balanced_preset_to_ui(monkeypatch, tmp_path):
    from desktop import bridge

    cfg = balanced_config()
    cfg["results_dir"] = str(tmp_path / "reports")
    monkeypatch.setattr(bridge, "config", lambda: cfg)
    meta = bridge.dispatch("meta", {})
    assert set(meta["routing_presets"]) == {"balanced_two", "balanced_three"}
    assert "agy_cli" in meta["providers"] and "agy_cli" in meta["models"]
    routes = meta["routing_presets"]["balanced_three"]["routes"]
    assert Counter(s["provider"] for s in routes.values()) == {"agy_cli": 3, "codex_cli": 5, "deepseek": 5}
    assert routes["Portfolio Manager"] == {"provider": "codex_cli", "model": "gpt-6.2-sol", "effort": "high"}
    assert routes["News Analyst"]["model"] == "gemini-4-neon-high"
    assert set(routes) == set(ROLE_NAMES)
    preset = meta["routing_presets"]["balanced_two"]
    assert preset["routes"] == balanced_routes()
    assert preset["budget"] == BALANCED_BUDGET


def test_desktop_migrates_retired_provider_without_increasing_api_allocation(monkeypatch, tmp_path):
    from desktop import bridge

    path = tmp_path / "desktop.json"
    monkeypatch.setattr(bridge, "CONFIG_FILE", path)
    original = {
        "llm_provider": "agy", "quick_think_provider": "antigravity",
        "deep_think_provider": "codex_cli", "deep_think_llm": "gpt-6-luna",
        "desktop_role_models": balanced_routes(include_antigravity=True),
    }
    path.write_text(json.dumps(original))
    config = bridge.config()
    assert config["llm_provider"] == config["quick_think_provider"] == "codex_cli"
    assert config["quick_think_llm"] == "gpt-6-luna"
    assert config["deep_think_llm"] == original["deep_think_llm"]
    assert config["desktop_role_models"] == balanced_routes()
    assert json.loads(path.read_text()) == original
    bridge.save_config(original)
    assert json.loads(path.read_text())["desktop_role_models"] == balanced_routes()
    with pytest.raises(ValueError, match="nhà cung cấp"):
        bridge.dispatch("test_provider", {"provider": "agy"})


def test_example_profile_reproduces_equal_allocation():
    example = json.loads(
        (Path(__file__).resolve().parents[1] / "config/desktop.example.json").read_text()
    )
    assert example["desktop_role_models"] == balanced_routes()
    assert example["desktop_budget"] == BALANCED_BUDGET
    validate_config({**DEFAULT_CONFIG, **example})
