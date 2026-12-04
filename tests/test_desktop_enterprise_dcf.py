import json

import pytest

from desktop.enterprise_dcf import dcf_of, inputs, make_tool, report, wacc_of


@pytest.fixture
def company():
    period = "2026-Q3 public:2026-10-30"
    source = "fixture statement"
    metrics = {
        name: {"value": value, "status": "available", "asof": period, "source": source}
        for name, value in (
            ("fcf_ttm", 10e9), ("interest_paid_signed_ttm", -3e9), ("net_borrowings", 12e9),
            ("gross_borrowings", 20e9), ("equity", 70e9), ("equity_parent_end_ttm", 65e9),
        )
    }
    metrics["market_cap_at_canonical_close"] = {"value": 30e9, "asof": "2026-12-04"}
    metrics["close"] = {"value": 30_000, "asof": "2026-12-04"}
    return {"ticker": "VHM.VN", "analysis_date": "2026-12-04", "metrics": metrics}


def test_native_formulas_and_grid_use_terminal_end_year():
    wacc = wacc_of(4.5, 1.2, 6.5, 9, 20, 80e9, 20e9)
    assert wacc["wacc_pct"] == 11.28
    exact = dcf_of(discount_pct=10, terminal_growth_pct=3, net_debt=20, flows=[-10, 20, 30],
                   mid_year=True, shares=10, market_cap=300)
    assert exact["flows"][0]["discount_factor"] == pytest.approx(1 / 1.1**0.5, abs=1e-6)
    assert exact["present_value_of_terminal"] == pytest.approx(30 * 1.03 / 0.07 / 1.1**3, abs=0.5)
    assert exact["grid"]["equity_values"][1][1] == exact["equity_value"]
    assert exact["equity_value"] == exact["enterprise_value"] - 20
    near = dcf_of(discount_pct=2, terminal_growth_pct=1.8, net_debt=0, flows=[1, 2])
    assert near["grid"]["equity_values"][1][-1] is None
    assert dcf_of(discount_pct=10, terminal_growth_pct=3, net_debt=0, flows=[0])["terminal_share_pct"] is None
    for invalid in (dict(flows=[]), dict(base=-5, stages=[{"years": 3, "growth_pct": 5}])):
        with pytest.raises(ValueError):
            dcf_of(discount_pct=10, terminal_growth_pct=3, net_debt=0, **invalid)


def test_uses_explicit_projection_and_distinguishes_book_debt_proxy(company):
    data = inputs(company)
    assert data["implied_common_shares_at_close"] == 1_000_000
    assert data["noncontrolling_interest_book_value"]["value"] == 5e9
    assert data["historical_base_ready_with_explicit_tax_rate"]
    tool = make_tool(data)
    args = {
        "terminal_growth_pct": 3,
        "wacc": {"risk_free_pct": 4.5, "beta": 1.2, "equity_risk_premium_pct": 6.5,
                 "cost_of_debt_pct": 9, "tax_rate_pct": 20},
        "use_historical_base": True, "stages": [{"years": 2, "growth_pct": 5}],
        "equity_bridge_adjustment_vnd": 5e9,
    }
    with pytest.raises(ValueError, match="debt weight"):
        tool.invoke(args)
    args["wacc"]["use_reported_debt_as_proxy"] = True
    valuation = json.loads(tool.invoke(args))
    assert valuation["dcf"]["flows"][0]["flow"] == 13_020_000_000
    assert "proxy" in valuation["source_basis"]["wacc_debt_weight"]
    assert valuation["dcf"]["equity_value"] == valuation["dcf"]["enterprise_value"] - 17e9
    assert "Đầu vào định giá" in report(data)


def test_missing_tax_or_unaligned_interest_prevents_automatic_cash_flow_base(company):
    args = {"terminal_growth_pct": 2, "discount_pct": 10, "use_historical_base": True,
            "stages": [{"years": 2, "growth_pct": 5}]}
    with pytest.raises(ValueError, match="explicit tax"):
        make_tool(inputs(company)).invoke(args)
    company["metrics"]["interest_paid_signed_ttm"]["asof"] = "2026-Q2 public:2026-07-30"
    with pytest.raises(ValueError, match="paid interest"):
        make_tool(inputs(company)).invoke({**args, "historical_cash_tax_pct": 20})
    company["metrics"]["fcf_ttm"]["status"] = "not_applicable"
    assert inputs(company) is None
