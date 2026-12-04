import json
from datetime import datetime

import pytest
from langchain_core.messages import HumanMessage

from desktop import account_metrics, integration, paper, practice, vietnam
from desktop.runtime_models import ExecutablePortfolioDecision, Runtime, SIZING_INPUT_PROMPT, TokenUsage
from desktop.stock_actions import BID_NOTICE
from tests.test_desktop_practice import sign


def snapshot(day, last_date=None, close=29_900):
    return {
        "ticker": "BID.VN", "analysis_date": day, "exchange": "HOSE",
        "prices": [{"date": last_date or day, "close": close}],
        "fingerprint": "isolated-bid-fixture",
        "metrics": {
            name: {"value": value, "asof": last_date or day}
            for name, value in (("close", close), ("adv20", 100_000),
                                ("volatility20_annual", 0.2), ("historical_var95_1d", 0.03))
        },
        "stock_actions": {"status": "available", "records": [BID_NOTICE]},
        "missing": [], "warnings": [], "basis": [], "sources": [],
    }


def board(day, close=29_900, sessions=()):
    times = [datetime.fromisoformat(day + f"T09:{minute}:00+07:00") for minute in range(15, 21)]
    return {"BID.VN": {
        "status": "recent", "exchange": "HOSE", "completed_sessions": list(sessions),
        "quote": {"price": close, "time": int(times[-1].timestamp())},
        "candles": [{
            "time": int(stamp.timestamp()), "open": close, "high": close,
            "low": close, "close": close, "volume": 100_000, "complete": True,
        } for stamp in times],
    }}


def decision(action, size, limit):
    return ExecutablePortfolioDecision(
        rating="Underweight", executive_summary="Synthetic position test", investment_thesis="Isolated",
        execution={"action": action, "quantity": size, "limit_price": limit,
                   "rationale": "Synthetic position test", "data_gaps": []},
    )


def set_clock(monkeypatch, value):
    class TestClock(datetime):
        @classmethod
        def now(cls, tz=None):
            stamp = datetime.fromisoformat(value[0])
            return stamp.astimezone(tz) if tz else stamp.replace(tzinfo=None)

    monkeypatch.setattr(practice, "datetime", TestClock)
    monkeypatch.setattr(paper, "_utc", lambda: value[0])


def test_bid_sizing_and_sale_report_require_separate_approval(tmp_path, monkeypatch):
    clock = ["2026-12-01T09:16:30+07:00"]
    set_clock(monkeypatch, clock)
    store = practice.PracticeStore(tmp_path)
    first = snapshot("2026-12-01", "2026-11-30", 29_800)
    seed = store.proposal("synthetic-seed", decision("Buy", 100, 29_800).model_dump(), first, "HOSE")
    assert sign(store, seed, monkeypatch)["status"] == "APPROVED"
    bought = store.sync(board("2026-12-01", 29_800), now=datetime.fromisoformat("2026-12-01T09:22:00+07:00"))
    assert bought["positions"]["BID.VN"]["available_quantity"] == 0

    clock[0] = "2026-12-04T16:30:00+07:00"
    settled = store.sync(
        board("2026-12-01", 29_800, sessions=("2026-12-01", "2026-12-02", "2026-12-03")),
        now=datetime.fromisoformat(clock[0]),
    )
    assert settled["positions"]["BID.VN"]["available_quantity"] == 100
    quote = snapshot("2026-12-04")
    quote["price_basis"] = {"status": "anchored", "date": "2026-12-04", "observed_close_vnd": 29_900}
    runtime = Runtime({"data_cache_dir": str(tmp_path)}, quant=quote, book=settled)
    prompt = runtime.prompt([HumanMessage(content="Synthetic BID execution check")], "Portfolio Manager")
    account = json.loads(prompt[0].content.partition(SIZING_INPUT_PROMPT)[2].splitlines()[0])
    assert account["execution_terms"]["max_board_lot_sell_shares"] == 100
    assert account["execution_terms"]["max_odd_lot_sell_shares"] == 0
    assert seed["id"] not in prompt[0].content
    assert SIZING_INPUT_PROMPT not in runtime.prompt([], "News Analyst")[0].content
    runtime._capture("Portfolio Manager", decision("Sell", 100, 29_900), value=prompt)
    assert runtime.handoffs["Portfolio Manager"]["execution_sizing_sha256"] == vietnam.digest(account)
    changed = [prompt[0].model_copy(update={"content": prompt[0].content.replace(
        '"max_board_lot_sell_shares": 100', '"max_board_lot_sell_shares": 200',
    )}), *prompt[1:]]
    with pytest.raises(ValueError, match="sizing handoff"):
        runtime._verify_input("Portfolio Manager", changed, "")
    folder = tmp_path / "report"
    folder.mkdir()
    proposal = integration.artifacts(folder, quote, runtime, TokenUsage(), store, "BID synthetic sale")["paper_proposal"]
    assert proposal["status"] == "PROPOSED"
    assert proposal["order"]["side"] == "Sell" and proposal["order"]["quantity"] == 100
    assert proposal["order"]["announced_ex_dates"] == ["2026-12-08"]
    assert proposal["human_approval_required"]
    with pytest.raises(ValueError, match="(?i)xác nhận"):
        store.approve(proposal["id"], proposal["preview_hash"], {})
    final = store.snapshot()
    assert final["cash"] == settled["cash"] and final["positions"] == settled["positions"]
    assert final["orders"][-1]["approved_at"] is None


def test_bid_post_rights_candles_cannot_fill_a_pre_rights_proposal(tmp_path, monkeypatch):
    clock = ["2026-12-07T09:16:30+07:00"]
    set_clock(monkeypatch, clock)
    store = practice.PracticeStore(tmp_path)
    quote = snapshot("2026-12-07", "2026-12-04")
    proposal = store.proposal("ex-date-boundary", decision("Buy", 100, 29_900).model_dump(), quote, "HOSE")
    assert sign(store, proposal, monkeypatch)["status"] == "APPROVED"
    clock[0] = "2026-12-08T09:22:00+07:00"
    after = store.sync(board("2026-12-08", 25_300), now=datetime.fromisoformat(clock[0]))
    row, = after["orders"]
    assert row["status"] == "EXPIRED" and row["result"]["expired_for_ex_date"] == "2026-12-08"
    assert row["result"]["filled_quantity"] == 0 and after["cash"] == 3_000_000
    later = store.sync(board("2026-12-07", 29_800), now=datetime.fromisoformat(clock[0]))
    assert later["orders"][0]["result"] == row["result"]
    assert not later["positions"]


def test_sizing_for_broker_uses_marked_nav_and_matching_odd_lot_quote():
    quote = snapshot("2026-12-04")
    book = {
        "mode": "local_backtrader_live_minutes", "clock": "2026-12-04",
        "fingerprint": "test", "available_cash": 1_000_000, "nav": 3_500_000,
        "max_position_fraction": 0.9, "commission": 0.0015, "odd_lot_enabled": True,
        "positions": {"BID.VN": {"market_value": 2_650_000, "quantity": 92, "available_quantity": 78}},
        "reserved_buy_value": {"BID.VN": 50_000},
        "odd_lot_quote": {"status": "observed", "ticker": "VIC.VN",
                          "observed_at": "2026-12-04T10:00:00+07:00", "best_ask_vnd": 29_900},
    }
    result = account_metrics.evidence(quote, book)
    assert result["metrics"]["remaining_position_budget"]["value"] == 450_000
    assert result["execution_terms"]["max_odd_lot_sell_shares"] == 0
    book["odd_lot_quote"]["ticker"] = "BID.VN"
    result = account_metrics.evidence(quote, book)
    assert result["execution_terms"]["max_odd_lot_sell_shares"] == 78
    assert result["execution_terms"]["max_odd_lot_buy_at_ask"] == 15
