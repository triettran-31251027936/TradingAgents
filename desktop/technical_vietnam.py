"""Original stockstats indicators on the canonical VN completed-candle series."""

import json
import math
from datetime import date, datetime, time, timedelta
from urllib.parse import urlencode

import pandas as pd
from stockstats import wrap

from tradingagents.dataflows.errors import NoMarketDataError
from tradingagents.dataflows.vendors.yahoo.ohlcv import _assert_ohlcv_not_stale

INDICATORS = (
    "close_50_sma", "close_200_sma", "close_10_ema", "macd", "macds", "macdh",
    "rsi", "boll", "boll_ub", "boll_lb", "atr", "vwma", "mfi",
)


_PRICE_HISTORY = "https://cafef.vn/du-lieu/Ajax/PageNew/DataHistory/PriceHistory.ashx"
_DNSE_CHART = "https://api.dnse.com.vn/chart-api/v2/ohlcs/stock"
_SOURCE_BASIS = "Vietcap prices on the provider's current adjustment basis. Historical closes may differ from actual session prices."
OHLC = ("open", "high", "low", "close")


def dnse_candle(ticker, day, fetch, source_name, *, now=None):
    from desktop.vietnam import TZ, normalize_prices

    start = datetime.combine(day, time.min, TZ)
    end = datetime.combine(day, time.max, TZ)
    query = urlencode({
        "symbol": ticker, "resolution": "1D",
        "from": int(start.timestamp()), "to": int(end.timestamp()),
    })
    url = f"{_DNSE_CHART}?{query}"
    raw = fetch(f"{source_name} {day}", url)
    payload = raw[0] if isinstance(raw, list) and raw else raw
    if not isinstance(payload, dict) or payload.get("symbol", ticker) != ticker:
        raise ValueError("DNSE response does not identify the requested instrument")
    secondary, = normalize_prices(raw, day.isoformat(), start=day.isoformat(), now=now)
    return url, {key: secondary[key] * 1000 for key in OHLC}, secondary["volume"]


def reconcile_candle(ticker, primary, fetch):
    """Use a dated DNSE observation only when both price-scale anchors agree."""
    day = date.fromisoformat(primary["date"])
    try:
        url, prices, volume = dnse_candle(ticker, day, fetch, "DNSE OHLC reconciliation")
        # The chart projects prices in increments of 0.01 thousand VND.
        if any(
            abs(prices[key] - primary[key]) > min(10.001, 0.001 * primary[key])
            for key in ("open", "close")
        ):
            return None
    except (ValueError, TypeError, OverflowError):
        return None
    repaired = {**primary, **prices}
    return repaired, {
        "date": primary["date"],
        "source": "DNSE public chart",
        "url": url,
        "method": "DNSE OHLC converted from thousand VND; opening and close agree within one displayed increment and 0.1%. Vietcap volume is retained.",
        "vietcap_ohlc": {key: primary[key] for key in OHLC},
        "dnse_ohlc_vnd": prices,
        "vietcap_volume": primary["volume"],
        "dnse_volume": volume,
    }


def anchor_history(rows, ticker, fetch):
    """Convert a historical adjusted series to the last completed session's price scale."""
    anchor = rows[-1]
    day = date.fromisoformat(anchor["date"])
    query = urlencode({
        "Symbol": ticker, "StartDate": day.strftime("%m/%d/%Y"),
        "EndDate": day.strftime("%m/%d/%Y"), "PageIndex": 1, "PageSize": 1,
    })
    url = f"{_PRICE_HISTORY}?{query}"
    raw = fetch("CafeF historical price anchor", url)
    unavailable = not raw or (isinstance(raw, dict) and raw.get("Success") is False) or (
        isinstance(raw, dict) and raw.get("Success") is True
        and isinstance(data := raw.get("Data"), dict) and data.get("TotalCount") == 0 and data.get("Data") == []
    )
    if unavailable:
        return rows, {"status": "unverified", "reason": "source_unavailable", "description": _SOURCE_BASIS}
    try:
        if raw["Success"] is not True or raw["Data"]["TotalCount"] != 1:
            raise ValueError("Expected one session")
        item, = raw["Data"]["Data"]
        if item["Symbol"] != ticker or item["Ngay"] != day.strftime("%d/%m/%Y"):
            raise ValueError("Mismatched ticker or session")
        fields = ("GiaMoCua", "GiaCaoNhat", "GiaThapNhat", "GiaDongCua", "GiaDieuChinh")
        values = [item[k] for k in fields]
        if any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in values):
            raise ValueError("Invalid CafeF prices")
        opening, high, low, close, adjusted = [v * 1000 for v in values]
        if not low <= min(opening, close) <= max(opening, close) <= high:
            raise ValueError("Invalid CafeF high/low")
        # CafeF displays adjusted closes at 0.01 thousand VND precision.
        # Require same-session alignment before inferring any scale factor.
        if not math.isclose(adjusted, anchor["close"], rel_tol=0, abs_tol=5.001):
            raise ValueError("Sources disagree on adjusted close")
        factor = close / anchor["close"]
        if any(
            not math.isclose(anchor[key] * factor, observed, rel_tol=0, abs_tol=10)
            for key, observed in zip(OHLC, (opening, high, low, close), strict=True)
        ):
            raise ValueError("Sources disagree on candle shape")
    except (KeyError, TypeError, ValueError, OverflowError):
        return rows, {"status": "unverified", "reason": "source_rejected", "description": _SOURCE_BASIS}
    return [
        {**r, **{key: r[key] / anchor["close"] * close for key in OHLC}} for r in rows
    ], {
        "status": "anchored",
        "date": anchor["date"],
        "observed_close_vnd": close,
        "vietcap_adjusted_close_vnd": anchor["close"],
        "cafef_adjusted_close_vnd": adjusted,
        "scale_factor": factor,
        "source": "CafeF",
        "source_url": url,
        "description": (
            f"Vietcap OHLC rescaled to the CafeF actual close on {anchor['date']}. "
            "Earlier bars remain adjusted on that session's price scale. Volume is unchanged. "
            "This is not an archived vintage or a certified total-return series."
        ),
    }


def anchor_dnse_close(rows, ticker, exchange, observed_at, fetch):
    """Cross-check the just-closed session without inferring a historical price scale."""
    from desktop.market_calendar import latest_completed_session, trading_day
    from desktop.vietnam import TZ

    if observed_at.tzinfo is None:
        raise ValueError("DNSE closing-price observation requires a timezone")
    observed_at = observed_at.astimezone(TZ)
    anchor = rows[-1]
    day = date.fromisoformat(anchor["date"])
    if (
        exchange not in {"HOSE", "HNX", "UPCOM"} or day != observed_at.date()
        or not trading_day(day, exchange) or anchor["date"] != latest_completed_session(observed_at)
    ):
        return None
    try:
        url, prices, volume = dnse_candle(ticker, day, fetch, "DNSE completed-session price anchor", now=observed_at)
        if any(not math.isclose(anchor[key], prices[key], rel_tol=0, abs_tol=0.005) for key in OHLC):
            return None
    except (ValueError, TypeError, OverflowError):
        return None
    return {
        "status": "anchored",
        "date": anchor["date"],
        "observed_close_vnd": anchor["close"],
        "vietcap_ohlc_vnd": {key: anchor[key] for key in OHLC},
        "dnse_ohlc_vnd": prices,
        "vietcap_volume": anchor["volume"],
        "dnse_volume": volume,
        "source": "DNSE",
        "source_url": url,
        "scale_factor": 1,
        "description": (
            f"The Vietcap and DNSE daily OHLC agree for the completed {exchange} session on {day}. "
            "No rescaling was applied. Earlier bars retain the provider's adjustment basis. "
            "Vietcap volume is retained; trading-volume scopes can differ."
        ),
    }


def anchor_hnx_history(rows, observed):
    anchor = rows[-1]
    prices = observed["ohlc_vnd"]
    opening, high, low, close = (prices[key] for key in OHLC)
    if observed["date"] != anchor["date"] or not 0 < low <= min(opening, close) <= max(opening, close) <= high:
        raise ValueError("Invalid HNX session anchor")
    factor = close / anchor["close"]
    if any(abs(anchor[key] * factor - prices[key]) > 10 for key in OHLC):
        raise ValueError("HNX and Vietcap disagree on candle shape")
    scaled = rows if factor == 1 else [
        {**row, **{key: row[key] / anchor["close"] * close for key in OHLC}} for row in rows
    ]
    return scaled, {
        "status": "anchored",
        "date": anchor["date"],
        "observed_close_vnd": close,
        "vietcap_adjusted_close_vnd": anchor["close"],
        "scale_factor": factor,
        "source": "HNX",
        "source_url": observed.get("url"),
        "description": (
            f"Vietcap OHLC anchored to the HNX published closing price on {anchor['date']}. "
            "Earlier bars remain adjusted on that session's price scale. Volume is unchanged. "
            "This is not an archived vintage or a certified total-return series."
        ),
    }


def check_freshness(rows, ticker, asof):
    if not rows:
        raise NoMarketDataError(ticker, detail="No completed candles in requested range")
    frame = pd.DataFrame(rows).rename(columns={"date": "Date"})
    _assert_ohlcv_not_stale(frame, asof, ticker)


def prices(bundle, start, end):
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    if first > last:
        raise ValueError("Price start date is after end date")
    if last > date.fromisoformat(bundle["analysis_date"]):
        raise ValueError("Price end date is after the canonical analysis snapshot")
    rows = [r for r in bundle["prices"] if start <= r["date"] <= end]
    check_freshness(rows, bundle["ticker"], end)
    earliest = min(r["date"] for r in bundle["prices"])
    coverage = (
        "Requested start precedes the earliest snapshot candle; returned rows are "
        "only the bounded overlap, not verified full history.\n"
        if start < earliest else ""
    )
    basis = bundle.get("price_basis", {}).get("description", _SOURCE_BASIS)
    return (
        f"# Stock data for {bundle['ticker']} from {start} to {end}\n"
        f"# Total records: {len(rows)}\n"
        "Source: Vietcap; prices VND/share, volume shares; completed candles only.\n"
        + basis + "\n"
        + coverage
        + pd.DataFrame(rows).to_csv(index=False)
    )


def verified_snapshot(bundle, asof, look_back_days=30, indicators=None):
    """Use canonical completed candles for the upstream snapshot contract."""
    from tradingagents.dataflows.vendors.yahoo.snapshot import DEFAULT_SNAPSHOT_INDICATORS

    from desktop.vietnam import VERIFIED_SNAPSHOT_PREFIX

    if asof != bundle["analysis_date"]:
        raise ValueError("Snapshot date must match the canonical analysis date")
    rows = [row for row in bundle["prices"] if row["date"] <= asof]
    check_freshness(rows, bundle["ticker"], asof)
    latest = rows[-1]
    names = tuple(indicators or DEFAULT_SNAPSHOT_INDICATORS)
    metrics = bundle.get("metrics", {})
    calculated = None
    values = {}
    for name in names:
        if name in metrics and metrics[name].get("asof") == latest["date"]:
            values[name] = metrics[name]["value"]
        elif name in INDICATORS:
            if calculated is None:
                calculated = wrap(pd.DataFrame(rows).set_index("date"))
            value = float(calculated[name].iloc[-1])
            values[name] = value if math.isfinite(value) else None
        else:
            values[name] = None
    comparisons = {}
    for name in ("close_10_ema", "close_50_sma", "close_200_sma", "vwma", "boll", "boll_lb", "boll_ub"):
        if name in values:
            reference = values[name]
        elif name == "vwma":
            if calculated is None:
                calculated = wrap(pd.DataFrame(rows).set_index("date"))
            reference = float(calculated[name].iloc[-1])
        else:
            continue
        if reference is None or not math.isfinite(reference):
            continue
        difference = latest["close"] - reference
        comparisons[name] = {
            "reference_vnd": reference,
            "close_minus_reference_vnd": difference,
            "relationship": "above" if difference > 0 else "below" if difference < 0 else "equal",
        }
    recent = rows[-max(1, min(int(look_back_days), 30)):]
    payload = {
        "ticker": bundle["ticker"], "analysis_date": asof,
        "snapshot_fingerprint": bundle["fingerprint"], "currency": "VND",
        "source": bundle.get("provider", "Vietcap completed OHLCV"),
        "price_basis": bundle.get("price_basis", {}).get("description", _SOURCE_BASIS),
        "latest_ohlcv": {key: latest[key] for key in ("date", *OHLC, "volume")},
        "technical_indicators": values,
        "close_relationships": comparisons,
        "recent_closes": [{"date": row["date"], "close": row["close"]} for row in recent],
        "scope": "Completed candles only. Use dated prices to verify exact claims. "
                 "Relationships compare values on the same row; they do not prove a crossover. "
                 "Missing sessions and null indicators are not zero. Price scale may reflect historical adjustments.",
    }
    return VERIFIED_SNAPSHOT_PREFIX + json.dumps(payload, ensure_ascii=False, allow_nan=False)


def indicator(bundle, name, asof, look_back_days=30):
    if name not in INDICATORS:
        raise ValueError("Unsupported indicator; choose from: " + ", ".join(INDICATORS))
    end = date.fromisoformat(asof)
    if end > date.fromisoformat(bundle["analysis_date"]):
        raise ValueError("Indicator date is after the canonical analysis snapshot")
    if type(look_back_days) is not int or look_back_days < 0:
        raise ValueError("look_back_days must be a nonnegative integer of calendar days")
    start = end - timedelta(days=look_back_days)
    rows = [r for r in bundle["prices"] if r["date"] <= asof]
    check_freshness(rows, bundle["ticker"], asof)
    # The upstream Yahoo implementation uses stockstats' own parameters and
    # formulas for every name, including its typical-price VWMA. Do not replace
    # one name with a close-price average having a different window.
    values = wrap(pd.DataFrame(rows).set_index("date"))[name]
    lines = []
    day = end
    while day >= start:
        key = day.isoformat()
        if key not in values.index:
            value = "N/A: No completed candle in snapshot (not proof of a market holiday)"
        else:
            number = values.loc[key]
            value = "N/A" if pd.isna(number) else str(number)
        lines.append(f"{key}: {value}")
        day -= timedelta(days=1)
    unit = (
        "fraction (0–1), not VND; stockstats raw MFI × 100 for conventional 80/20 thresholds"
        if name == "mfi"
        else "index (0–100), not VND" if name == "rsi" else "VND/share"
    )
    basis = bundle.get("price_basis", {}).get("description", _SOURCE_BASIS)
    return (
        f"## {name} values from {start.isoformat()} to {asof}:\n\n"
        "Source: Vietcap completed OHLCV; original stockstats formula/default window.\n"
        f"{basis}\n"
        f"Unit: {unit}. Window: inclusive calendar dates; no candle is not a zero.\n"
        + "\n".join(lines) + "\n"
    )
