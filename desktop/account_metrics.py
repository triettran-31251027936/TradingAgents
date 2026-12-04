"""Deterministic virtual-account sizing context, never an order recommendation."""

from __future__ import annotations

import math

from desktop.odd_lot_quotes import valid_for
from desktop.paper import remaining_position_notional, tick


def evidence(bundle, book):
    if not book:
        return {
            "status": "unavailable",
            "reason": "No virtual account supplied; do not assume cash or holdings.",
        }
    metrics = bundle["metrics"]
    ticker = bundle["ticker"]
    position = book["positions"].get(ticker, {})

    def metric(name):
        return metrics.get(name, {}).get("value")

    close = metric("close")
    nav = book["nav"]
    quantity = position.get("quantity", 0)
    rows = {}

    def add(name, value, unit, formula):
        rows[name] = {
            "value": value,
            "unit": unit,
            "formula": formula,
            "quote_date": bundle["prices"][-1]["date"],
        }

    value = quantity * close if close is not None else None
    add(
        "current_ticker_exposure",
        value,
        "VND",
        "held quantity × canonical completed close; not total portfolio exposure",
    )
    add(
        "current_ticker_weight",
        value / nav if value is not None and nav > 0 else None,
        "fraction",
        "ticker exposure / virtual account NAV",
    )
    var = metric("historical_var95_1d")
    cvar = metric("historical_cvar95_1d")
    add(
        "current_ticker_historical_var95_vnd",
        value * var if value is not None and var is not None else None,
        "VND/day",
        "ticker exposure × historical single-stock VaR95; not portfolio VaR, forecast or guaranteed loss bound",
    )
    add(
        "current_ticker_historical_cvar95_vnd",
        value * cvar if value is not None and cvar is not None else None,
        "VND/day",
        "ticker exposure × historical single-stock CVaR95; no diversification or market-impact model",
    )
    cap = max(0, remaining_position_notional(book, ticker))
    add(
        "remaining_position_budget",
        cap,
        "VND",
        "NAV × configured position cap − ledger-marked exposure − approved pending buy notional",
    )
    affordable = None
    if close is not None and close > 0:
        affordable = max(
            0,
            math.floor(
                min(book["available_cash"] / (close * (1 + book["commission"])), cap / close) / 100
            )
            * 100,
        )
    add(
        "max_buy_quantity_at_reference",
        affordable,
        "shares",
        "floor(min(cash incl commission capacity, position-cap capacity) / 100) ×100; uses reference close only, NOT an executable recommendation or future fill price",
    )
    settled = position.get("available_quantity", 0)
    add(
        "settled_sell_quantity",
        settled,
        "shares",
        "Only settled/unreserved holdings supplied by the virtual account",
    )
    odd = book.get("odd_lot_quote")
    exchange = bundle.get("exchange")
    odd_allowed = (
        exchange == "HOSE" and book.get("odd_lot_enabled") is True
        and valid_for(odd, ticker, bundle.get("analysis_date"))
    )
    if odd_allowed and odd.get("best_ask_vnd"):
        ask = odd["best_ask_vnd"]
        odd_capacity = max(0, min(99, math.floor(min(
            book["available_cash"] / (ask * (1 + book["commission"])), cap / ask
        ))))
        rows["max_odd_lot_shares_at_observed_ask"] = {
            "value": odd_capacity, "unit": "shares", "quote_date": odd["observed_at"][:10],
            "formula": "Budget and commission capacity at the TVSI odd-lot ask, capped at 99. "
                       "Indicative only; an approved HOSE odd lot matches only reconciled subsequent TVSI data.",
        }
    return {
        "status": "available",
        "mode": book["mode"],
        "account_clock": book["clock"],
        "account_fingerprint": book["fingerprint"],
        "metrics": rows,
        "execution_terms": {
            "ticker": ticker,
            "quote_date": bundle["prices"][-1]["date"],
            "available_cash_vnd": book["available_cash"],
            "nav_vnd": nav,
            "commission_fraction": book["commission"],
            "sell_tax_fraction": book.get("sell_tax"),
            "reference_close_vnd": close,
            "tick_at_reference_vnd": tick(exchange, close) if exchange in {"HOSE", "HNX", "UPCOM"} and close else None,
            "board_lot_shares": 100,
            "max_board_lot_buy_at_close": affordable,
            "shares_held": quantity,
            "settled_unreserved_shares": settled,
            "max_board_lot_sell_shares": settled // 100 * 100,
            "max_odd_lot_sell_shares": min(99, settled) if odd_allowed else 0,
            "odd_lot_quote_eligible": odd_allowed,
            **({
                "odd_lot_observed_at": odd["observed_at"],
                "odd_lot_best_bid_vnd": odd.get("best_bid_vnd"),
                "odd_lot_best_ask_vnd": odd.get("best_ask_vnd"),
                "max_odd_lot_buy_at_ask": rows.get("max_odd_lot_shares_at_observed_ask", {}).get("value"),
            } if odd_allowed else {}),
        },
        **({"odd_lot_quote": odd} if odd else {}),
        "limitations": "Reference calculations only. Any proposed order must be checked again at its actual limit, fees, current book and human approval.",
    }
