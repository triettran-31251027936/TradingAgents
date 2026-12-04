from types import SimpleNamespace

import pandas as pd
import pytest
from langchain_core.messages import HumanMessage

from desktop import integration, portfolio_optimization, portfolio_risk, vietnam
from desktop.runtime_models import request_messages
from tradingagents.portfolio import PortfolioContext


def _bundle(ticker, changes):
    days = pd.bdate_range("2025-10-01", periods=len(changes) + 1)
    prices = [{"date": date.date().isoformat(), "close": 1000.0} for date in days]
    for previous, row, change in zip(prices[:-1], prices[1:], changes, strict=True):
        row["close"] = previous["close"] * (1 + change)
    return {
        "ticker": ticker, "analysis_date": prices[-1]["date"], "prices": prices,
        "exchange": "HOSE", "company_name": ticker, "missing": [], "sources": [],
        "warnings": [], "basis": [], "metrics": {"close": {"value": prices[-1]["close"]}},
        "fingerprint": ticker,
    }


def _positions(*tickers):
    return PortfolioContext(
        currency="VND", positions=[{"ticker": ticker, "quantity": 100} for ticker in tickers]
    )


def test_prepare_passes_aligned_portfolio_risk_only_to_decision_roles(tmp_path, monkeypatch):
    index = _bundle("VNINDEX.VN", [-0.01, 0.01] * 125)
    bid = _bundle("BID.VN", [-0.02, 0.02] * 125)
    vic = _bundle("VIC.VN", [-0.01, 0.01] * 125)
    bid["benchmark"] = index["prices"]
    calls = []

    def load(ticker, day, cache, **kwargs):
        calls.append((ticker, kwargs))
        return bid if ticker == "BID.VN" else vic

    monkeypatch.setattr(vietnam, "load", load)
    monkeypatch.setattr(integration, "apply_role_models", lambda *_args, **_kwargs: None)
    graph = SimpleNamespace(config={})
    cfg = {"desktop_vietnam": {"enabled": True}, "data_cache_dir": str(tmp_path)}
    _, runtime, _, _ = integration.prepare(
        graph, "BID.VN", bid["analysis_date"], _positions("BID.VN", "VIC.VN"),
        cfg, [], lambda *_: None,
    )
    assert calls[-1] == ("VIC.VN", {"prices_only": True, "price_history_limit": 320})
    proof = runtime.portfolio_risk
    assert graph.config["desktop_portfolio_risk_fingerprint"] == vietnam.digest(proof)
    assert proof["status"] == "available" and proof["risk"]["returns"] == 250
    assert proof["correlation"]["matrix"][0][1] == pytest.approx(1)
    bid_weight = bid["prices"][-1]["close"] / (bid["prices"][-1]["close"] + vic["prices"][-1]["close"])
    assert proof["benchmark"]["beta"] == pytest.approx(1 + bid_weight)
    assert proof["holdings"][0]["variance_share"] == pytest.approx(2 * bid_weight / (1 + bid_weight))
    assert sum(row["variance_share"] for row in proof["holdings"]) == pytest.approx(1)
    assert proof["risk"]["var_95_1d"] == pytest.approx(0.01 * (1 + bid_weight))
    assert "Tương quan" in portfolio_risk.report(proof)

    for role in ("Portfolio Manager", "Trader", "Neutral Analyst", "Sentiment Analyst"):
        messages = runtime.prompt([HumanMessage(content="Inspect the snapshot.")], role)
        receipt = runtime._verify_input(role, messages, str(request_messages(messages)))
        assert ("portfolio_risk" in receipt["evidence_section_sha256"]) == (role != "Sentiment Analyst")
    integration.prepare(
        graph, "BID.VN", bid["analysis_date"], None, cfg, [], lambda *_: None,
    )
    assert "desktop_portfolio_risk_fingerprint" not in graph.config


def test_incomplete_prices_cannot_masquerade_as_whole_portfolio(tmp_path):
    bid = _bundle("BID.VN", [-0.01, 0.01] * 25)
    vic = _bundle("VIC.VN", [-0.02, 0.02] * 25)
    vic["prices"].pop()
    proof = portfolio_risk.evidence(
        bid, _positions("BID.VN", "VIC.VN"), tmp_path, load=lambda *_a, **_kw: vic,
    )
    assert proof["status"] == "unavailable" and "VIC.VN" in proof["failures"]
    assert "risk" not in proof
    assert portfolio_risk.evidence(bid, _positions(), tmp_path, load=None)["status"] == "no_equity_holdings"


def test_unmoving_holdings_have_no_defined_variance_contribution(tmp_path):
    bid = _bundle("BID.VN", [0.0] * 110)
    vic = _bundle("VIC.VN", [0.0] * 110)
    proof = portfolio_risk.evidence(
        bid, _positions("BID.VN", "VIC.VN"), tmp_path, load=lambda *_a, **_kw: vic,
    )
    assert proof["effective_holdings"] == {"by_weight": 2.0, "by_risk": None}
    assert proof["correlation"]["matrix"] == [[None, None], [None, None]]
    assert all(row["variance_share"] is None for row in proof["holdings"])


def test_candidate_has_no_weight_in_current_held_portfolio(tmp_path):
    bid = _bundle("BID.VN", [-0.01, 0.01] * 90)
    vic = _bundle("VIC.VN", [-0.02, 0.03] * 90)
    proof = portfolio_risk.evidence(
        bid, _positions("VIC.VN"), tmp_path, load=lambda *_a, **_kw: vic,
    )
    assert len(proof["holdings"]) == 1 and proof["holdings"][0]["ticker"] == "VIC.VN"
    optimization = proof["optimization"]
    assert optimization["candidate_ticker"] == "BID.VN"
    assert len(optimization["frontier"]) == 5
    parity = optimization["methods"]["risk_parity"]["variance_shares"]
    assert parity == pytest.approx({"VIC.VN": 0.5, "BID.VN": 0.5})
    assert "Kịch bản có thêm **BID.VN**" in portfolio_risk.report(proof)


def test_allocation_cap_applies_to_frontier_and_sharpe_not_risk_parity():
    days = pd.date_range("2026-01-02", periods=80).strftime("%Y-%m-%d")
    positive = pd.DataFrame({
        "BID.VN": [-0.02, 0.04, 0.01, 0.05] * 20,
        "VIC.VN": [0.001, -0.002, 0.001, -0.002] * 20,
        "VHM.VN": [-0.01, 0.01, 0.012, 0.018] * 20,
    }, index=days)
    answer = portfolio_optimization.scenarios(positive, opening_date="2026-01-01", max_weight=0.4)
    assert answer["status"] == "available"
    points = answer["frontier"] + [answer["methods"][name] for name in ("min_variance", "max_sharpe")]
    for point in points:
        assert sum(point["weights"].values()) == pytest.approx(1)
        assert all(0 <= weight <= 0.4 + 1e-12 for weight in point["weights"].values())
    assert all(value == pytest.approx(1 / 3) for value in answer["methods"]["risk_parity"]["variance_shares"].values())
    assert portfolio_optimization.scenarios(positive, opening_date="2026-01-01", max_weight=0.3)["status"] == "unavailable"
    evidence = portfolio_optimization.scenarios(positive - 0.03, opening_date="2026-01-01")
    assert evidence["status"] == "available" and "reason" in evidence["methods"]["max_sharpe"]
    limited = portfolio_optimization.scenarios(
        positive, opening_date="2026-01-01", risk_free_annual_pct=3.5, frontier_points=1,
    )
    assert limited["frontier"] == [limited["methods"]["min_variance"]]
    point = limited["methods"]["min_variance"]
    assert point["sharpe"] == pytest.approx((point["annualized_mean"] - 0.035) / point["annualized_volatility"])
