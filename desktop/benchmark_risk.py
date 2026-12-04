"""Return and benchmark risk from the saved Vietnam close series.

Adapted from Tauric Research TradingAgents v1.0.1, src/compute/risk.ts
(Apache-2.0). The upstream equations run on Vietnam's existing market snapshot.
"""

from datetime import date
from math import ceil, isfinite, sqrt

import pandas as pd

UPSTREAM = "https://github.com/TauricResearch/TradingAgents/blob/121265d18d467ac717f7af99cb0d669c15d2e73c/src/compute/risk.ts"
SESSIONS_PER_YEAR = 252


def _closes(rows):
    return pd.Series(
        [row["close"] for row in rows], index=pd.Index([row["date"] for row in rows], dtype=str), dtype=float,
    ).sort_index()


def _windows(close):
    end = pd.Timestamp(close.index[-1])
    offsets = (
        ("1w", pd.Timedelta(days=7)), ("1m", pd.DateOffset(months=1)),
        ("3m", pd.DateOffset(months=3)), ("6m", pd.DateOffset(months=6)),
        ("ytd", end - pd.Timestamp(year=end.year - 1, month=12, day=31)),
        ("1y", pd.DateOffset(years=1)),
    )
    windows = {}
    for label, offset in offsets:
        start = (end - offset).date().isoformat()
        eligible = close.loc[:start]
        if not eligible.empty:
            base = eligible.index[-1]
            windows[label] = (base, float(close.iloc[-1] / eligible.iloc[-1] - 1))
    return windows


def _drawdown(close):
    depth = close.divide(close.cummax()) - 1
    trough = depth.idxmin()
    if depth[trough] >= 0:
        return None
    peak = close.loc[:trough].idxmax()
    restored = close.loc[trough:][lambda rows: rows >= close[peak]]
    return {"depth": float(depth[trough]), "peak": peak, "trough": trough,
            "recovered": restored.index[0] if not restored.empty else None}


def _risk(close):
    daily = close.pct_change(fill_method=None).iloc[1:]
    end, start = date.fromisoformat(close.index[-1]), date.fromisoformat(close.index[0])
    span = (end - start).days
    growth = float(close.iloc[-1] / close.iloc[0])
    annual_return = growth ** (365 / span) - 1 if span >= 90 else None
    volatility = float(daily.std() * sqrt(SESSIONS_PER_YEAR)) if len(daily) >= 20 else None
    downside = sqrt(float(daily.clip(upper=0).pow(2).mean()) * SESSIONS_PER_YEAR)
    annual_mean = float(daily.mean() * SESSIONS_PER_YEAR)
    drawdown = _drawdown(close)
    tail = daily.nsmallest(ceil(0.05 * len(daily))) if len(daily) >= 100 else None
    return {
        "from": close.index[0], "to": close.index[-1], "returns": len(daily),
        "total_return": growth - 1, "annualized_return": annual_return,
        "annualized_volatility": volatility,
        "annualized_volatility_20d": float(daily.iloc[-20:].std() * sqrt(SESSIONS_PER_YEAR)) if len(daily) >= 20 else None,
        "windows": {label: {"from": base, "return": gain} for label, (base, gain) in _windows(close).items()},
        "max_drawdown": drawdown,
        "var_95_1d": float(-tail.iloc[-1]) if tail is not None else None,
        "expected_shortfall_95_1d": float(-tail.mean()) if tail is not None else None,
        "tail_count": len(tail) if tail is not None else 0,
        "best_day": {"date": daily.idxmax(), "return": float(daily.max())} if daily.max() > 0 else None,
        "worst_day": {"date": daily.idxmin(), "return": float(daily.min())} if daily.min() < 0 else None,
        "sharpe_at_zero": annual_mean / volatility if volatility and volatility > 0 else None,
        "sortino_at_zero": annual_mean / downside if volatility is not None and downside > 0 else None,
        "calmar": annual_return / -drawdown["depth"] if annual_return is not None and drawdown else None,
        "notes": (["Expected shortfall uses fewer than 250 daily returns."] if 100 <= len(daily) < 250 else [])
        + [f"Split-like return on {day}; verify the corporate action or candle." for day in daily.index[daily <= -0.45]],
    }


def _compare(stock, benchmark):
    aligned = pd.concat([stock.rename("asset"), benchmark.rename("index")], axis=1, join="inner")
    if aligned.empty or aligned.index[-1] != stock.index[-1]:
        return {"status": "unavailable", "reason": "Benchmark has no close on the asset's last completed session."}
    daily = aligned.pct_change(fill_method=None).iloc[1:]
    n = len(daily)
    if n < 60 or daily["index"].var() <= 0:
        return {"status": "unavailable", "returns": n, "reason": "At least 60 shared returns and a moving benchmark are needed."}
    centered = daily - daily.mean()
    beta = float(daily["asset"].cov(daily["index"]) / daily["index"].var())
    residual = centered["asset"] - beta * centered["index"]
    se = sqrt(float(residual.pow(2).sum()) / (n - 2) / float(centered["index"].pow(2).sum()))
    correlation = float(daily["asset"].corr(daily["index"])) if daily["asset"].var() > 0 else 0.0
    active = daily["asset"] - daily["index"]
    tracking = float(active.std() * sqrt(SESSIONS_PER_YEAR))
    windows = _windows(aligned["index"])
    relative_windows = {}
    for label, (base, index_gain) in windows.items():
        asset_gain = float(aligned["asset"].iloc[-1] / aligned["asset"][base] - 1)
        relative_windows[label] = {"from": base, "asset_return": asset_gain,
                                   "benchmark_return": index_gain, "excess": asset_gain - index_gain}
    return {
        "status": "available", "from": aligned.index[0], "to": aligned.index[-1], "returns": n,
        "unpaired_closes": len(stock.index.symmetric_difference(benchmark.index)),
        "beta": beta, "beta_se": se, "correlation": correlation, "r_squared": correlation**2,
        "annualized_alpha_at_zero": float((daily["asset"].mean() - beta * daily["index"].mean()) * SESSIONS_PER_YEAR),
        "annualized_tracking_error": tracking,
        "information_ratio": float(active.mean() * SESSIONS_PER_YEAR / tracking) if tracking > 0 else None,
        "windows": relative_windows,
    }


def evidence(prices, benchmark):
    """One-year calendar window, retaining the close on or before its start."""
    close = _closes(prices)
    if len(close) < 2:
        return {"status": "unavailable", "reason": "Fewer than two completed closes."}
    end = close.index[-1]
    start = (pd.Timestamp(end) - pd.DateOffset(years=1)).date().isoformat()
    reference = _closes(benchmark).loc[:end]
    paired = close.index.intersection(reference.index)
    earlier = close.loc[:start].index
    paired_earlier = paired[paired <= start]
    asset_start = earlier[-1] if len(earlier) else start
    shared_start = paired_earlier[-1] if len(paired_earlier) else start
    standalone = close.loc[asset_start:]
    if len(standalone) < 2 or not all(isfinite(value) and value > 0 for value in standalone):
        return {"status": "unavailable", "reason": "Insufficient positive completed closes in the requested window."}
    compare_stock, compare_index = close.loc[shared_start:], reference.loc[shared_start:]
    if all(isfinite(value) and value > 0 for side in (compare_stock, compare_index) for value in side):
        relative = _compare(compare_stock, compare_index)
    else:
        relative = {"status": "unavailable", "reason": "An invalid close prevents a return comparison."}
    return {
        "status": "available", "requested_start": start, "risk_free_rate_assumption": 0.0,
        "sessions_per_year": SESSIONS_PER_YEAR, "benchmark": "VNINDEX.VN", "upstream_method": UPSTREAM,
        "scope": "Vietcap close-series evidence. Historical rows may use vendor adjustments; this is not a verified dividend-reinvested total-return series or a forecast. Relative returns use only shared closes; a gap may span multiple market sessions. Zero is a risk-free convention, not a market rate. Ratios and returns use fractions except beta, correlation and other dimensionless ratios.",
        "absolute": _risk(standalone), "relative": relative,
    }


def report(data):
    def number(value, *, percent=False):
        if value is None:
            return "—"
        return (f"{value:.2%}" if percent else f"{value:.3f}").replace(".", ",")

    absolute, relative = data["absolute"], data["relative"]
    text = "\n### Lợi suất và rủi ro so với VN-Index\n\n"
    text += (
        f"Giá đóng cửa từ **{absolute['from']}** đến **{absolute['to']}**, "
        f"gồm {absolute['returns']} khoảng lợi suất. Dữ liệu giá lịch sử có thể được Vietcap điều chỉnh. "
        "Lợi suất ở đây tính theo chuỗi giá, chưa xác nhận tái đầu tư cổ tức.\n\n"
    )
    pairs = (
        ("Lợi suất cả kỳ", absolute["total_return"], True),
        ("Lợi suất năm hóa", absolute["annualized_return"], True),
        ("Biến động năm hóa", absolute["annualized_volatility"], True),
        ("VaR 95% một phiên", absolute["var_95_1d"], True),
        ("Mức lỗ bình quân trong đuôi 5%", absolute["expected_shortfall_95_1d"], True),
        ("Sharpe với giả định lãi phi rủi ro 0%", absolute["sharpe_at_zero"], False),
        ("Sortino với giả định lãi phi rủi ro 0%", absolute["sortino_at_zero"], False),
        ("Calmar", absolute["calmar"], False),
    )
    text += "| Chỉ tiêu | Giá trị |\n|---|---:|\n"
    for label, value, percent in pairs:
        text += f"| {label} | {number(value, percent=percent)} |\n"
    if absolute["tail_count"]:
        text += f"\nMức lỗ bình quân đuôi 5% dựa trên {absolute['tail_count']} khoảng lợi suất tệ nhất.\n"
    if drawdown := absolute["max_drawdown"]:
        recovered = f"hồi về đỉnh ngày {drawdown['recovered']}" if drawdown["recovered"] else "chưa hồi về đỉnh cuối kỳ"
        text += (
            f"\nSụt giảm lớn nhất **{number(drawdown['depth'], percent=True)}** "
            f"từ đỉnh ngày {drawdown['peak']} đến đáy ngày {drawdown['trough']}, {recovered}.\n"
        )
    if relative["status"] == "available":
        pp = relative["annualized_alpha_at_zero"]
        text += (
            f"\nHồi quy dùng **{relative['returns']} khoảng lợi suất cùng ngày có giá đóng cửa**. "
            f"Beta **{number(relative['beta'])}**, sai số chuẩn {number(relative['beta_se'])}, "
            f"tương quan {number(relative['correlation'])}, R² {number(relative['r_squared'])}. "
            f"Alpha năm hóa với lãi phi rủi ro giả định 0% là {number(pp, percent=True)}. "
            f"Sai lệch bám chỉ số năm hóa {number(relative['annualized_tracking_error'], percent=True)} "
            f"và information ratio {number(relative['information_ratio'])}.\n\n"
        )
        text += "| Kỳ | Bắt đầu | Cổ phiếu | VN-Index | Chênh lệch (điểm %) |\n|---|---|---:|---:|---:|\n"
        for period, window in relative["windows"].items():
            asset, index = (number(window[k], percent=True) for k in ("asset_return", "benchmark_return"))
            text += f"| {period} | {window['from']} | {asset} | {index} | {number(100 * window['excess'])} |\n"
    else:
        text += f"\nChưa đủ dữ liệu hồi quy so với VN-Index. {relative['reason']}\n"
    return text + f"\n[Phương pháp tính TradingAgents v1.0.1]({data['upstream_method']}).\n\n"
