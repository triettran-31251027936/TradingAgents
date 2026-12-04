"""Vietnam enterprise valuation, adapted from Tauric Research (Apache-2.0)."""

import json
from decimal import Decimal, ROUND_HALF_UP
from math import isfinite

from langchain_core.tools import tool
from pydantic import BaseModel, ConfigDict, Field

UPSTREAM = (
    "https://github.com/tauricresearch/TradingAgents/blob/"
    "121265d18d467ac717f7af99cb0d669c15d2e73c/src/compute/valuation.ts"
)
SCOPE = (
    "Discounted enterprise cash flows in VND with explicit forward FCFF, a net-debt bridge "
    "and an end-year terminal perpetuity. Rates are annual percentages. Per-share equity value "
    "uses the specified common share count and any explicit adjustments outside reported net debt."
)


def _round(value, digits=0):
    if abs(value) >= 1e21:
        return float(value)
    return float(Decimal(value).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP))


def _number(value, *, bound=1e20):
    if type(value) not in (int, float) or not isfinite(value) or abs(value) > bound:
        raise ValueError("Use finite numeric inputs in stated VND or percentage units.")
    return float(value)


def wacc_of(risk_free_pct, beta, equity_risk_premium_pct, cost_of_debt_pct, tax_rate_pct, equity_value, debt_value):
    rates = [risk_free_pct, equity_risk_premium_pct, cost_of_debt_pct, tax_rate_pct]
    if any(not -50 <= _number(rate) <= 100 for rate in rates) or not -1 <= _number(beta) <= 5:
        raise ValueError("Use annual percentages between -50 and 100 and beta between -1 and 5.")
    if not 0 <= tax_rate_pct <= 100 or _number(equity_value) <= 0 or _number(debt_value) < 0:
        raise ValueError("WACC requires positive equity, nonnegative debt and tax from 0 to 100%.")
    cost_of_equity = risk_free_pct + beta * equity_risk_premium_pct
    after_tax = cost_of_debt_pct * (1 - tax_rate_pct / 100)
    equity_weight = equity_value / (equity_value + debt_value)
    return {
        "cost_of_equity_pct": _round(cost_of_equity, 2), "after_tax_cost_of_debt_pct": _round(after_tax, 2),
        "equity_weight": _round(equity_weight, 4), "debt_weight": _round(1 - equity_weight, 4),
        "wacc_pct": _round(equity_weight * cost_of_equity + (1 - equity_weight) * after_tax, 4),
    }


def _project(flows, base, stages):
    if flows is not None:
        if not 1 <= len(flows) <= 15 or base is not None or stages:
            raise ValueError("Provide 1–15 annual FCFF values or a base with growth stages.")
        return [_number(value) for value in flows]
    if base is None or _number(base) <= 0 or not 1 <= len(stages) <= 2:
        raise ValueError("Growth stages need a positive base FCFF. Use explicit flows for a nonpositive base.")
    projected = []
    for stage in stages:
        years, growth = stage["years"], _number(stage["growth_pct"])
        if type(years) is not int or not 1 <= years <= 10 or not -50 <= growth <= 100:
            raise ValueError("Each growth stage needs 1–10 years and growth from -50 to 100%.")
        for _ in range(years):
            base *= 1 + growth / 100
            projected.append(base)
    return projected


def _value(flows, discount_pct, growth_pct, net_debt, mid_year):
    rate, growth = discount_pct / 100, growth_pct / 100
    factors = [1 / (1 + rate) ** (i + 1 - (0.5 if mid_year else 0)) for i in range(len(flows))]
    cash = [flow * factor for flow, factor in zip(flows, factors, strict=True)]
    pv_flows = sum(cash)
    terminal = flows[-1] * (1 + growth) / (rate - growth)
    pv_terminal = terminal / (1 + rate) ** len(flows)
    enterprise = pv_flows + pv_terminal
    return {
        "flows": [
            {"year": i, "flow": _round(flow), "discount_factor": _round(factor, 6), "present_value": _round(pv)}
            for i, (flow, factor, pv) in enumerate(zip(flows, factors, cash, strict=True), 1)
        ],
        "present_value_of_flows": pv_flows, "terminal_value": terminal, "present_value_of_terminal": pv_terminal,
        "enterprise_value": enterprise, "equity_value": enterprise - net_debt,
    }


def dcf_of(*, discount_pct, terminal_growth_pct, net_debt, flows=None, base=None, stages=(),
           shares=None, market_cap=None, mid_year=False):
    if not 1 <= _number(discount_pct) <= 100 or not -50 <= _number(terminal_growth_pct) < discount_pct:
        raise ValueError("Discount must be at least 1% and exceed terminal growth.")
    if discount_pct / 100 <= terminal_growth_pct / 100:
        raise ValueError("Discount and growth need distinct rates at numeric precision.")
    net_debt = _number(net_debt)
    if shares is not None and _number(shares) <= 0 or market_cap is not None and _number(market_cap) <= 0:
        raise ValueError("Share count and market cap must be positive when supplied.")
    projected = _project(flows, base, stages)
    core = _value(projected, discount_pct, terminal_growth_pct, net_debt, mid_year)
    equity, enterprise = core["equity_value"], core["enterprise_value"]
    terminal_share = 100 * core["present_value_of_terminal"] / enterprise if enterprise else None
    discount_grid = [_round(discount_pct + step, 2) for step in (-1, 0, 1)]
    growth_grid = [_round(terminal_growth_pct + step, 2) for step in (-0.5, 0, 0.5)]
    notes = []
    if terminal_share is not None and terminal_share > 75:
        notes.append("Over 75% of enterprise value comes from terminal value.")
    if equity <= 0:
        notes.append("Enterprise value leaves no positive equity value after the debt bridge.")
    return {
        "flows": core.pop("flows"), **{key: _round(value) for key, value in core.items()},
        "terminal_share_pct": _round(terminal_share, 1) if terminal_share is not None else None,
        "per_share": _round(equity / shares, 2) if shares else None,
        "vs_market_cap_pct": _round((equity / market_cap - 1) * 100, 1) if market_cap else None,
        "grid": {
            "discount_pcts": discount_grid, "growth_pcts": growth_grid,
            "equity_values": [
                [_round(_value(projected, r, g, net_debt, mid_year)["equity_value"])
                 if 1 <= r and g / 100 < r / 100 else None for g in growth_grid]
                for r in discount_grid
            ],
        },
        "notes": notes,
    }


def inputs(bundle):
    metrics = bundle.get("metrics", {})
    if (
        metrics.get("fcf_ttm", {}).get("status") == "not_applicable"
        or bundle.get("bank_reconciliation")
        or not any(name in metrics for name in ("net_borrowings", "fcf_ttm"))
    ):
        return None
    names = (
        "close", "operating_cashflow_ttm", "capex_signed_ttm", "fcf_ttm", "interest_paid_signed_ttm",
        "cash_and_equivalents", "gross_borrowings", "net_borrowings", "market_cap_at_canonical_close",
        "cfo_payables_change_ttm", "cfo_receivables_change_ttm", "cfo_inventory_change_ttm",
    )
    snapshot = {name: metrics[name] for name in names if name in metrics and metrics[name].get("value") is not None}
    close, cap = (snapshot.get(name, {}) for name in ("close", "market_cap_at_canonical_close"))
    shares = None
    if close.get("value", 0) > 0 and cap.get("value", 0) > 0 and close["asof"] == cap["asof"]:
        implied = cap["value"] / close["value"]
        if isfinite(implied) and abs(implied - round(implied)) < 1e-3:
            shares = round(implied)
    historical = {
        key: snapshot.get(key) for key in ("fcf_ttm", "interest_paid_signed_ttm")
    }
    fcf, interest = historical.values()
    historical_ready = (
        fcf and interest and interest["value"] <= 0 and fcf["asof"] == interest["asof"]
        and fcf["value"] > 0
    )
    total_equity, parent_equity = (metrics.get(name) or {} for name in ("equity", "equity_parent_end_ttm"))
    minorities = None
    if (
        total_equity.get("asof") and total_equity["asof"] == parent_equity.get("asof")
        and all(type(item.get("value")) in (int, float) for item in (total_equity, parent_equity))
        and total_equity["value"] >= parent_equity["value"]
    ):
        minorities = {
            "value": total_equity["value"] - parent_equity["value"], "asof": total_equity["asof"],
            "basis": "Book value, consolidated equity less equity attributable to the parent.",
        }
    return {
        "ticker": bundle["ticker"], "asof": bundle["analysis_date"], "currency": "VND",
        "verified_inputs": snapshot, "implied_common_shares_at_close": shares,
        "historical_base_ready_with_explicit_tax_rate": bool(historical_ready),
        "noncontrolling_interest_book_value": minorities,
        "scope": SCOPE, "upstream_method": UPSTREAM,
    }


class GrowthStage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    years: int = Field(ge=1, le=10, strict=True)
    growth_pct: float


class CapitalAssumptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    risk_free_pct: float
    beta: float
    equity_risk_premium_pct: float
    cost_of_debt_pct: float
    tax_rate_pct: float
    debt_market_value_vnd: float | None = None
    equity_market_value_vnd: float | None = None
    use_reported_debt_as_proxy: bool = False


def make_tool(data):
    observed = data["verified_inputs"]

    def metric(name):
        return observed.get(name, {}).get("value")

    @tool
    def dcf(
        terminal_growth_pct: float,
        discount_pct: float | None = None,
        wacc: CapitalAssumptions | None = None,
        flows: list[float] | None = None,
        base_fcff: float | None = None,
        stages: list[GrowthStage] | None = None,
        use_historical_base: bool = False,
        historical_cash_tax_pct: float | None = None,
        net_debt: float | None = None,
        equity_bridge_adjustment_vnd: float = 0,
        shares: float | None = None,
        market_cap: float | None = None,
        mid_year: bool = False,
    ) -> str:
        """Compute a VND enterprise DCF using explicit assumptions, with a WACC option and sensitivity grid."""
        if (discount_pct is None) == (wacc is None):
            raise ValueError("Supply either a direct discount rate or WACC assumptions.")
        actual_cap = market_cap if market_cap is not None else metric("market_cap_at_canonical_close")
        actual_debt = net_debt if net_debt is not None else metric("net_borrowings")
        if actual_debt is None:
            raise ValueError("Supply net debt when the observed balance sheet cannot verify it.")
        discounted = None
        sources = {"net_debt": "assumption" if net_debt is not None else observed["net_borrowings"]["source"]}
        if wacc is not None:
            debt = wacc.debt_market_value_vnd
            if debt is None and wacc.use_reported_debt_as_proxy:
                debt = metric("gross_borrowings")
                if debt is not None:
                    sources["wacc_debt_weight"] = "reported gross borrowings used as a market-debt proxy"
            equity = wacc.equity_market_value_vnd if wacc.equity_market_value_vnd is not None else actual_cap
            if equity is None or debt is None:
                raise ValueError("WACC needs explicit or verified market equity and an explicit debt weight basis.")
            discounted = wacc_of(wacc.risk_free_pct, wacc.beta, wacc.equity_risk_premium_pct, wacc.cost_of_debt_pct,
                                 wacc.tax_rate_pct, equity, debt)
            discount_pct = discounted["wacc_pct"]
        if use_historical_base:
            if flows is not None or base_fcff is not None:
                raise ValueError("Select one cash-flow basis.")
            tax = historical_cash_tax_pct if historical_cash_tax_pct is not None else wacc.tax_rate_pct if wacc else None
            if not data["historical_base_ready_with_explicit_tax_rate"] or tax is None or not 0 <= _number(tax) <= 100:
                raise ValueError("A historical FCFF base needs aligned positive FCF, paid interest and explicit tax.")
            base_fcff = metric("fcf_ttm") - metric("interest_paid_signed_ttm") * (1 - tax / 100)
            sources["cash_flow_base"] = {
                "period": observed["fcf_ttm"]["asof"], "historic_fcf_vnd": metric("fcf_ttm"),
                "signed_paid_interest_vnd": metric("interest_paid_signed_ttm"), "tax_pct": tax,
                "formula": "Reported FCF proxy plus after-tax cash interest, then projected by explicit growth assumptions",
            }
        else:
            sources["cash_flow_base"] = "explicit future cash flows" if flows is not None else "explicit base FCFF"
        actual_shares = shares if shares is not None else data["implied_common_shares_at_close"]
        value = dcf_of(
            discount_pct=discount_pct, terminal_growth_pct=terminal_growth_pct,
            net_debt=actual_debt + _number(equity_bridge_adjustment_vnd),
            flows=flows, base=base_fcff, stages=tuple(stage.model_dump() for stage in stages or ()),
            shares=actual_shares, market_cap=actual_cap, mid_year=mid_year,
        )
        return json.dumps({
            "ticker": data["ticker"], "asof": data["asof"], "currency": "VND",
            "discount_pct": discount_pct, "terminal_growth_pct": terminal_growth_pct,
            "wacc": discounted, "mid_year": mid_year,
            "net_debt_vnd": actual_debt, "other_deductions_before_common_equity_vnd": equity_bridge_adjustment_vnd,
            "shares": actual_shares, "market_cap_vnd": actual_cap, "source_basis": sources,
            "observed_noncontrolling_interest_book_value": data["noncontrolling_interest_book_value"],
            "equity_bridge_scope": "Reported net debt and explicit other deductions; review leases, minority "
                                   "interests, preferred capital and non-operating assets on a consistent basis.",
            "scope": SCOPE, "dcf": value,
        }, ensure_ascii=False, allow_nan=False)

    return dcf


def report(data, receipts=()):
    text = "\n### Đầu vào định giá dòng tiền doanh nghiệp\n\n"
    labels = {
        "fcf_ttm": "Dòng tiền hoạt động sau chi mua tài sản · TTM",
        "interest_paid_signed_ttm": "Tiền lãi vay đã trả có dấu · TTM",
        "net_borrowings": "Nợ vay trừ tiền và tương đương tiền",
        "market_cap_at_canonical_close": "Vốn hóa theo phiên đã đối chiếu",
        "cfo_payables_change_ttm": "Điều chỉnh do biến động phải trả trong dòng tiền hoạt động · TTM",
    }
    for name, label in labels.items():
        if row := data["verified_inputs"].get(name):
            number = f"{row['value'] / 1e9:,.1f}".replace(",", " ").replace(".", ",")
            text += f"- {label} **{number} tỷ đồng** · {row['asof']}.\n"
    text += (
        "\nCông cụ DCF cần dòng tiền tương lai hoặc tốc độ tăng trưởng theo từng giai đoạn, "
        "chi phí vốn và mức tăng trưởng dài hạn. Đánh giá tính lặp lại của các khoản vốn lưu động "
        "và các điều chỉnh khi tính giá trị vốn của cổ đông công ty mẹ. "
        f"[Phương pháp TradingAgents]({data['upstream_method']})\n"
    )
    if receipts:
        text += "\n| Kịch bản đã tính | Tỷ lệ chiết khấu | Tăng trưởng dài hạn | Vốn chủ (tỷ đồng) | Giá hàm ý (đồng/cp) |\n"
        text += "|---|---:|---:|---:|---:|\n"
        for i, receipt in enumerate(receipts, 1):
            row = receipt["output"]
            value = row["dcf"]
            total = f"{value['equity_value'] / 1e9:,.1f}".replace(",", " ").replace(".", ",")
            price = f"{value['per_share']:,.0f}".replace(",", ".") if value["per_share"] is not None else "—"
            discount = f"{row['discount_pct']:.2f}%".replace(".", ",")
            growth = f"{row['terminal_growth_pct']:.2f}%".replace(".", ",")
            text += f"| {i} | {discount} | {growth} | {total} | {price} |\n"
    return text
