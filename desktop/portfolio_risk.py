"""Vietnam equity portfolio risk adapted from Tauric Research (Apache-2.0)."""

from math import isfinite

import pandas as pd
import requests

from desktop import benchmark_risk, portfolio_optimization, vietnam
from tradingagents.dataflows.errors import NoMarketDataError

UPSTREAM = "https://github.com/TauricResearch/TradingAgents/blob/121265d18d467ac717f7af99cb0d669c15d2e73c/src/compute/portfolio.ts"
SCOPE = (
    "Historical risk of the equity holdings rebalanced daily at current close-value weights, using "
    "shared sessions over the trailing year. Excludes cash, fees and market impact. The result "
    "is neither historical account P&L nor a forecast. Returns and variance shares are fractions. "
    "A variance contribution can be negative when the position offsets other holdings' risk. "
    "Provider history may use adjusted closes; a gap can span more than one session."
)
DECISION_ROLES = frozenset({
    "Bull Researcher", "Bear Researcher", "Research Manager", "Trader",
    "Aggressive Analyst", "Conservative Analyst", "Neutral Analyst", "Portfolio Manager",
})


def evidence(bundle, portfolio, cache_dir, *, load):
    """Read only public price data and value each holding on one common date."""
    if portfolio is None:
        return None
    end = bundle["prices"][-1]["date"]
    base = {"quote_date": end, "upstream_method": UPSTREAM, "scope": SCOPE}

    def unavailable(reason, **details):
        return {**base, "status": "unavailable", "reason": reason, **details}

    positions = [p for p in portfolio.positions if p.quantity]
    if not positions:
        return {**base, "status": "no_equity_holdings", "reason": "Danh mục chưa có vị thế cổ phiếu."}
    if portfolio.currency not in (None, "VND") or any(not vietnam.is_vietnam(p.ticker) for p in positions):
        return unavailable("Cần các vị thế cùng thị trường Việt Nam và đồng tiền VND.")
    if any(p.quantity < 0 for p in positions):
        return unavailable("Phương pháp này chỉ áp dụng cho vị thế mua.")
    quantities = {}
    for position in positions:
        try:
            ticker = vietnam.symbol(position.ticker) + ".VN"
        except ValueError:
            return unavailable("Danh mục chứa mã chứng khoán Việt Nam không hợp lệ.")
        quantities[ticker] = quantities.get(ticker, 0) + position.quantity
    if len(quantities) > 20:
        return unavailable("Tối đa 20 mã cho một phép đo rủi ro danh mục.")

    start = (pd.Timestamp(end) - pd.DateOffset(years=1)).date().isoformat()
    holdings, failures, receipts = {}, {}, {}
    for ticker in sorted(quantities):
        try:
            snapshot = bundle if ticker == bundle["ticker"] else load(
                ticker, bundle["analysis_date"], cache_dir, prices_only=True, price_history_limit=320,
            )
            if snapshot["ticker"] != ticker or snapshot["analysis_date"] != bundle["analysis_date"]:
                raise ValueError("Mã hoặc ngày phân tích của dữ liệu giá không khớp.")
            close = benchmark_risk._closes(snapshot["prices"]).loc[:end]
            if close.empty or close.index[-1] != end:
                raise ValueError("Thiếu giá đóng cửa cùng phiên.")
            if close.index.has_duplicates or not all(isfinite(value) and value > 0 for value in close):
                raise ValueError("Giá đóng cửa có điểm trùng hoặc không hợp lệ.")
        except (ValueError, RuntimeError, OSError, requests.RequestException, NoMarketDataError) as exc:
            failures[ticker] = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        else:
            holdings[ticker] = close
            receipts[ticker] = next(
                (row for row in snapshot.get("sources", ()) if row.get("name") == "prices"),
                {},
            )
    if failures:
        return unavailable("Thiếu giá của ít nhất một mã. Chưa đủ dữ liệu để tính rủi ro cả danh mục.", failures=failures)

    closes = pd.concat(holdings, axis=1, join="inner")
    start_anchor = closes.loc[:start].index
    closes = closes.loc[start_anchor[-1] if len(start_anchor) else start:]
    daily = closes.pct_change(fill_method=None).iloc[1:]
    if len(daily) < 20:
        return unavailable("Cần ít nhất 20 lợi suất từ các phiên chung.", shared_returns=len(daily))
    marked = closes.iloc[-1] * pd.Series(quantities)
    weights = marked / marked.sum()
    values = (1 + daily.mul(weights).sum(axis=1)).cumprod() * 100
    values = pd.concat([pd.Series([100.0], index=closes.index[:1]), values])
    if not all(isfinite(value) and value > 0 for value in values) or not all(map(isfinite, weights)):
        return unavailable("Không thể chuẩn hóa tỷ trọng hoặc dựng chuỗi giá trị danh mục.")

    cov = daily.cov()
    marginal = cov.dot(weights)
    variance = float(weights.dot(marginal))
    uncorrelated = float(weights.pow(2).dot(cov.to_numpy().diagonal()))
    shares = weights.mul(marginal) / variance if variance > 1e-12 * uncorrelated else None
    correlation = daily.corr().clip(-1, 1)
    benchmark = benchmark_risk._closes(bundle.get("benchmark", ())).loc[closes.index[0]:end]
    risk = benchmark_risk._risk(values)
    return {
        **base, "status": "available", "requested_start": start,
        "risk_free_rate_assumption": 0.0, "benchmark_name": "VNINDEX.VN",
        "risk": risk, "benchmark": benchmark_risk._compare(values, benchmark),
        "holdings": [
            {
                "ticker": ticker, "weight": float(weights[ticker]), "close": float(closes[ticker].iloc[-1]),
                "variance_share": float(shares[ticker]) if shares is not None else None,
            }
            for ticker in weights.index
        ],
        "correlation": {
            "labels": list(correlation.columns),
            "matrix": [[float(v) if isfinite(v) else None for v in row] for row in correlation.to_numpy()],
        },
        "effective_holdings": {
            "by_weight": float(1 / weights.pow(2).sum()),
            "by_risk": float(1 / shares.pow(2).sum()) if shares is not None else None,
        },
        "optimization": allocation_scenarios(closes, bundle),
        "sources": {
            **receipts,
            "VNINDEX.VN": next((row for row in bundle.get("sources", ()) if row.get("name") == "benchmark"), {}),
        },
    }


def allocation_scenarios(closes, bundle):
    ticker = bundle["ticker"]
    candidate = None
    if ticker not in closes:
        quote = benchmark_risk._closes(bundle["prices"]).loc[closes.index[0]:closes.index[-1]]
        if quote.empty or quote.index[-1] != closes.index[-1] or quote.index.has_duplicates or not all(
            isfinite(value) and value > 0 for value in quote
        ):
            return {"status": "unavailable", "reason": "Thiếu chuỗi giá hợp lệ của mã đang cân nhắc."}
        closes = closes.join(quote.rename(ticker), how="inner")
        candidate = ticker
    daily = closes.pct_change(fill_method=None).iloc[1:]
    return {
        **portfolio_optimization.scenarios(daily, opening_date=closes.index[0]),
        "candidate_ticker": candidate,
    }


def report(result):
    heading = "\n### Rủi ro của danh mục cổ phiếu\n\n"
    if result["status"] != "available":
        reasons = [result["reason"], *(f"{ticker} · {why}" for ticker, why in result.get("failures", {}).items())]
        return heading + "\n\n".join(reasons) + "\n\n"

    def percent(value):
        return f"{value:.2%}".replace(".", ",") if value is not None else "—"

    risk = result["risk"]
    text = heading + (
        f"Từ **{risk['from']}** đến **{risk['to']}**, trên **{risk['returns']} lợi suất chung**. "
        "Tỷ trọng cổ phiếu được cố định theo giá đóng cửa cuối kỳ. Phép đo lịch sử chưa tính tiền mặt hoặc phí.\n\n"
        f"- Biến động năm hóa **{percent(risk['annualized_volatility'])}**\n"
        f"- Sụt giảm lớn nhất **{percent((risk['max_drawdown'] or {}).get('depth', 0))}**\n"
        f"- VaR 95% một ngày **{percent(risk['var_95_1d'])}**, tổn thất trung bình ở đuôi **{percent(risk['expected_shortfall_95_1d'])}**\n"
    )
    if result["benchmark"]["status"] == "available":
        text += f"- Beta so với VN-Index **{result['benchmark']['beta']:.2f}**\n"
    effective = result["effective_holdings"]
    by_risk = effective["by_risk"]
    by_risk_label = f"{by_risk:.2f}" if by_risk is not None else "chưa xác định"
    text += f"- Số vị thế hiệu dụng **{effective['by_weight']:.2f}** theo tỷ trọng, **{by_risk_label}** theo rủi ro\n"
    text += "\n| Mã | Tỷ trọng cổ phiếu | Phần đóng góp vào phương sai |\n|---|---:|---:|\n"
    for row in result["holdings"]:
        text += f"| {row['ticker']} | {percent(row['weight'])} | {percent(row['variance_share'])} |\n"
    correlation = result["correlation"]
    labels = correlation["labels"]
    text += "\n| Tương quan | " + " | ".join(labels) + " |\n|---|" + "---:|" * len(labels) + "\n"
    for ticker, row in zip(labels, correlation["matrix"], strict=True):
        cells = ["—" if value is None else f"{value:.3f}" for value in row]
        text += f"| {ticker} | " + " | ".join(cells) + " |\n"
    text += f"\n[Phương pháp TradingAgents]({result['upstream_method']})\n\n"
    if (optimization := result.get("optimization")) is None:
        return text
    text += "\n#### Kịch bản phân bổ theo dữ liệu lịch sử\n\n"
    if optimization["status"] != "available":
        return text + optimization["reason"] + "\n\n"
    if candidate := optimization["candidate_ticker"]:
        text += f"Kịch bản có thêm **{candidate}** để đánh giá khả năng đưa vào danh mục.\n\n"
    text += (
        f"Ước tính trên **{optimization['returns']} lợi suất chung** đến **{optimization['to']}**. "
        "Sharpe và đường biên hiệu quả phụ thuộc vào lợi suất trung bình của giai đoạn này. "
        f"Giả định lãi suất phi rủi ro **{percent(optimization['risk_free_annual_pct'] / 100)} mỗi năm**. "
        "Các tỷ trọng chỉ dùng để so sánh, chưa tính tiền mặt, phí hay quy cách đặt lệnh.\n\n"
        "| Phương pháp | Tỷ trọng giả định | Lợi suất năm hóa | Biến động năm hóa | Sharpe |\n"
        "|---|---|---:|---:|---:|\n"
    )

    def scenario_row(label, entry):
        if "reason" in entry:
            return f"| {label} | {entry['reason']} | — | — | — |\n"
        weights = ", ".join(f"{ticker} {percent(weight)}" for ticker, weight in entry["weights"].items())
        sharpe = entry["sharpe"]
        sharpe_text = f"{sharpe:.3f}" if sharpe is not None else "—"
        return f"| {label} | {weights} | {percent(entry['annualized_mean'])} | {percent(entry['annualized_volatility'])} | {sharpe_text} |\n"

    for method, entry in optimization["methods"].items():
        text += scenario_row(portfolio_optimization.LABELS[method], entry)
    for idx, entry in enumerate(optimization["frontier"], 1):
        text += scenario_row(f"Đường biên {idx}", entry)
    return text + f"\n[Thuật toán tối ưu TradingAgents]({optimization['upstream_method']})\n\n"
