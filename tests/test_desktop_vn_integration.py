"""Behavioral checks for VN grounding and consent-gated virtual execution."""

import csv
import hashlib
import hmac
import io
import json

import pytest
from langchain_core.messages import AIMessage
from pydantic import ValidationError

from desktop import vietnam
from desktop.paper import Store, replay, validate_order
from desktop.runtime_models import ExecutionIntent, Runtime


def bars():
    return [
        {"date": day, "open": 50000, "high": 51000, "low": 49000, "close": 50000, "volume": 100000}
        for day in ["2026-10-26", "2026-10-27", "2026-10-28", "2026-10-29", "2026-10-30"]
    ]


def bundle():
    return {
        "ticker": "FPT.VN",
        "analysis_date": "2026-10-26",
        "fingerprint": "fixture-only",
        "prices": bars()[:1],
        "metrics": {
            k: {"value": 1}
            for k in ["close", "adv20", "volatility20_annual", "historical_var95_1d"]
        },
    }


def intent(quantity=100):
    return {
        "execution": {
            "action": "Buy",
            "quantity": quantity,
            "limit_price": 50000,
            "rationale": "Isolated test account only",
            "data_gaps": [],
        }
    }


def approve(store, proposal, monkeypatch):
    monkeypatch.setenv("TRADINGAGENTS_PAPER_APPROVAL_KEY", "isolated-test-key")
    now = 123456
    signature = hmac.new(
        b"isolated-test-key",
        f"{proposal['id']}|{proposal['preview_hash']}|{now}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return store.approve(
        proposal["id"],
        proposal["preview_hash"],
        {"timestamp": now, "signature": signature},
        now=now,
    )


def test_proposal_does_not_spend_or_submit(tmp_path):
    s = Store(tmp_path)
    p = s.proposal("r1", intent(), bundle(), "HOSE")
    assert p["status"] == "PROPOSED"
    book = s.snapshot()
    assert book["cash"] == 100_000_000 and not book["positions"]
    assert book["orders"][0]["approved_at"] is None
    with pytest.raises(ValueError, match="xác nhận"):
        s.approve(p["id"], p["preview_hash"], {})


def test_human_signature_is_required_and_no_duplicate_approval(tmp_path, monkeypatch):
    s = Store(tmp_path)
    p = s.proposal("r1", intent(), bundle(), "HOSE")
    monkeypatch.setenv("TRADINGAGENTS_PAPER_APPROVAL_KEY", "isolated-test-key")
    with pytest.raises(ValueError):
        s.approve(
            p["id"], p["preview_hash"], {"timestamp": 123456, "signature": "forged"}, now=123456
        )
    approve(s, p, monkeypatch)
    with pytest.raises(ValueError, match="xử lý"):
        approve(s, p, monkeypatch)
    assert s.snapshot()["available_cash"] == 94_992_500
    assert not s.snapshot()["positions"]


def test_pending_buys_count_towards_position_limit(tmp_path, monkeypatch):
    s = Store(tmp_path)
    p = s.proposal("r1", intent(400), bundle(), "HOSE")
    approve(s, p, monkeypatch)
    with pytest.raises(ValueError, match="tỷ trọng"):
        s.proposal("r2", intent(), bundle(), "HOSE")


def test_stale_preview_cannot_be_approved(tmp_path, monkeypatch):
    s = Store(tmp_path)
    p = s.proposal("r1", intent(), bundle(), "HOSE")
    q = s.proposal("r2", intent(), bundle(), "HOSE")
    approve(s, q, monkeypatch)
    with pytest.raises(ValueError, match="thay đổi"):
        approve(s, p, monkeypatch)


def test_actual_backbroker_next_bar_and_settlement(tmp_path, monkeypatch):
    s = Store(tmp_path)
    p = s.proposal("r1", intent(), bundle(), "HOSE")
    approve(s, p, monkeypatch)
    initial = s.advance("2026-10-26", {"FPT.VN": bars()})
    assert not initial["positions"]
    filled = s.advance("2026-10-27", {"FPT.VN": bars()})
    assert filled["orders"][0]["status"] == "FILLED"
    assert filled["orders"][0]["result"]["fill_date"] == "2026-10-27"
    assert filled["positions"]["FPT.VN"]["available_quantity"] == 0
    settled = s.advance("2026-10-29", {"FPT.VN": bars()})
    assert settled["positions"]["FPT.VN"]["available_quantity"] == 100
    assert settled["cash"] == 94_992_500


def test_revised_consumed_bars_do_not_rewrite_trades(tmp_path, monkeypatch):
    s = Store(tmp_path)
    p = s.proposal("r1", intent(), bundle(), "HOSE")
    approve(s, p, monkeypatch)
    before = s.advance("2026-10-27", {"FPT.VN": bars()})
    revised = bars()
    revised[0]["close"] = 50050
    with pytest.raises(ValueError, match="thay đổi"):
        s.advance("2026-10-28", {"FPT.VN": revised})
    assert s.snapshot()["version"] == before["version"]


def test_limit_not_crossed_expires_without_fabricated_fill():
    order = {
        "id": "test",
        "ticker": "FPT.VN",
        "asof": "2026-10-26",
        "side": "Buy",
        "quantity": 100,
        "limit_price": 48000,
    }
    r = replay([order], {"FPT.VN": bars()}, 100_000_000, "2026-10-28")
    assert r["orders"]["test"]["state"] == "EXPIRED" and r["orders"]["test"]["filled_quantity"] == 0
    assert r["cash"] == 100_000_000


def test_low_volume_partial_expires():
    order = {
        "id": "test",
        "ticker": "FPT.VN",
        "asof": "2026-10-26",
        "side": "Buy",
        "quantity": 300,
        "limit_price": 50000,
    }
    rows = bars()
    rows[1]["volume"] = 10000
    r = replay([order], {"FPT.VN": rows}, 100_000_000, "2026-10-29")
    assert r["orders"]["test"]["state"] == "PARTIAL_EXPIRED"
    assert r["orders"]["test"]["filled_quantity"] == 100


def test_halt_does_not_fill():
    order = {
        "id": "test",
        "ticker": "FPT.VN",
        "asof": "2026-10-26",
        "side": "Buy",
        "quantity": 100,
        "limit_price": 50000,
    }
    rows = bars()
    rows[1]["volume"] = 0
    r = replay([order], {"FPT.VN": rows}, 100_000_000, "2026-10-28")
    assert r["orders"]["test"]["filled_quantity"] == 0


@pytest.mark.parametrize("quantity", [True, 100.2, "100"])
def test_execution_requires_actual_integer(quantity):
    with pytest.raises(ValidationError):
        ExecutionIntent(
            action="Buy", quantity=quantity, limit_price=50000, rationale="test", data_gaps=[]
        )


def test_no_short_selling_or_invalid_tick():
    book = {
        "positions": {},
        "available_cash": 100_000_000,
        "nav": 100_000_000,
        "max_position_fraction": 0.2,
        "commission": 0.0015,
    }
    o = {
        "ticker": "FPT.VN",
        "side": "Sell",
        "quantity": 100,
        "exchange": "HOSE",
        "limit_price": 50000,
    }
    with pytest.raises(ValueError, match="Không đủ cổ phiếu"):
        validate_order(o, book)
    o.update(side="Buy", limit_price=50010)
    with pytest.raises(ValueError, match="bước giá"):
        validate_order(o, book)


def test_news_excludes_future_and_undated_and_duplicates():
    raw = {
        "data": {
            "content": [
                {"newsId": 1, "publicDate": "2026-10-29", "newsTitle": "Known"},
                {"newsId": 1, "publicDate": "2026-10-29", "newsTitle": "Duplicate"},
                {"newsId": 2, "publicDate": "2026-11-01", "newsTitle": "Future"},
                {"newsId": 3, "newsTitle": "Unknown date"},
            ]
        }
    }
    assert [
        x["headline"]
        for x in vietnam.normalize_news(
            raw, "2026-10-23", "2026-10-30", "https://example.test/source"
        )
    ] == ["Known"]


def test_exact_request_cache_distinguishes_model_and_preserves_tool_calls(tmp_path):
    class Backend:
        calls = 0

        def invoke(self, value, config):
            self.calls += 1
            return AIMessage(
                content="", tool_calls=[{"id": "call-1", "name": "get_stock_data", "args": {}}]
            )

    backend = Backend()
    r = Runtime({"data_cache_dir": str(tmp_path)})
    spec = {"provider": "test", "model": "a"}
    value = r.prompt("Evidence", "Market Analyst")
    a = r.invoke("Market Analyst", spec, backend, value, {})
    b = r.invoke("Market Analyst", spec, backend, value, {})
    assert a.tool_calls == b.tool_calls and backend.calls == 1
    r.invoke("Market Analyst", {**spec, "model": "b"}, backend, value, {})
    assert backend.calls == 2


def test_settlement_vn_prices_and_original_foreign_path(monkeypatch, tmp_path):
    from tradingagents.memory import settlement

    calls = []
    monkeypatch.setattr(vietnam, "load", lambda ticker, asof, cache_dir, **kw: {"prices": bars()})
    monkeypatch.setattr(settlement, "get_closes", lambda *args: calls.append(args) or "foreign")
    original = settlement.get_closes
    with vietnam.settlement_scope(
        {"data_cache_dir": str(tmp_path), "desktop_vietnam": {"enabled": True}}
    ):
        series = settlement.get_closes("FPT.VN", "2026-10-26", "2026-10-28")
        assert len(series) == 2 and list(series) == [50000, 50000]
        assert settlement.get_closes("AAPL", "2026-10-26", "2026-10-28") == "foreign"
    assert settlement.get_closes is original


def test_backtest_uses_separate_dated_bundle_and_restores_factory(tmp_path, monkeypatch):
    from desktop import integration
    from tradingagents import backtest

    observed = []

    class Original:
        def __init__(self, config):
            self.config = config
            self.resolve_instrument_context = lambda *a: "Original identity"

        def run_settings(self):
            return {}

        def propagate(self, ticker, asof, asset_type="stock", portfolio=None):
            from tradingagents.dataflows import router

            observed.append(
                (
                    asof,
                    self.config["desktop_quant_fingerprint"],
                    self.resolve_instrument_context(ticker),
                )
            )
            assert "50000" in router.VENDOR_METHODS["get_stock_data"]["vietnam"](ticker, asof, asof)
            return {}, "Hold"

    def source(ticker, asof, *args, **kw):
        assert kw["report_dir"] == str(tmp_path / "results")
        q = bundle()
        q.update(
            analysis_date=asof,
            company_name="FPT",
            exchange="HOSE",
            currency="VND",
            provider="Isolated test source",
            fingerprint=asof,
            missing=[],
            warnings=[],
            basis=[],
            sources=[],
        )
        q["prices"] = [dict(bars()[0], date=asof)]
        return q

    monkeypatch.setattr(backtest, "TradingAgentsGraph", Original)
    monkeypatch.setattr(vietnam, "load", source)
    monkeypatch.setattr(integration, "apply_role_models", lambda *a, **kw: None)
    # This fixture isolates dated transport; actual report export and resume
    # are exercised with the native graph in test_desktop_export_resume.py.
    monkeypatch.setattr(integration, "backtest_report", lambda *a, **kw: None)
    cfg = {
        "desktop_vietnam": {"enabled": True},
        "data_cache_dir": str(tmp_path / "cache"),
        "results_dir": str(tmp_path / "results"),
    }
    run_dir = tmp_path / "results/backtest/run"
    with integration.backtest_scope(cfg, lambda *a: None):
        graph = backtest.TradingAgentsGraph(config={**cfg, "results_dir": str(run_dir)})
        graph.propagate("FPT.VN", "2026-10-26")
        graph.propagate("FPT.VN", "2026-10-27")
    assert backtest.TradingAgentsGraph is Original
    assert [(d, f) for d, f, _ in observed] == [
        ("2026-10-26", "2026-10-26"),
        ("2026-10-27", "2026-10-27"),
    ]
    assert (run_dir / "evidence/FPT.VN/2026-10-26/integration.json").exists()


def test_cross_ticker_reflection_does_not_receive_current_ticker_quant(tmp_path):
    runtime = Runtime({"data_cache_dir": str(tmp_path)}, quant={"ticker": "FPT.VN"}, book=None)
    prompt = runtime.prompt("Reflect on another ticker only", "Memory Log")
    assert "FPT" not in str(prompt)
    assert "CANONICAL QUANTITATIVE" not in str(prompt)


def test_prompt_reuses_identical_vietnam_evidence_without_losing_tool_data(tmp_path):
    from langchain_core.messages import ToolMessage

    q = bundle()
    q["domestic_macro"] = {
        "official_releases": {
            "metrics": {
                "close": q["metrics"]["close"],
                "adv20": {"value": 1, "source": "Distinct source"},
                "new_observation": {"value": 2},
            }
        }
    }
    original = vietnam.capsule(q)
    compact = json.loads(vietnam.capsule(q, compact=True))
    release = compact["domestic_macro"]["official_releases"]
    assert release.pop("metric_keys_in_canonical_metrics") == ["close"]
    release["metrics"]["close"] = compact["metrics"]["close"]
    assert compact == json.loads(original)

    runtime = Runtime({"data_cache_dir": str(tmp_path)}, quant=q)
    result = ToolMessage(name="get_fundamentals", tool_call_id="same", content=original)
    different = ToolMessage(name="get_fundamentals", tool_call_id="different", content="Other data")
    error = ToolMessage(
        name="get_fundamentals", tool_call_id="error", content=original, status="error"
    )
    market = ToolMessage(
        name="get_verified_market_snapshot",
        tool_call_id="market",
        content=vietnam.VERIFIED_SNAPSHOT_PREFIX + original,
    )
    prompt = runtime.prompt([result, market, different, error], "Fundamentals Analyst")
    assert result.content == original
    assert "Successful get_fundamentals result" in prompt[1].content
    assert prompt[1].tool_call_id == result.tool_call_id
    assert "Successful get_verified_market_snapshot result" in prompt[2].content
    assert prompt[2].tool_call_id == market.tool_call_id
    assert prompt[3:] == [different, error]
    runtime._capture("Fundamentals Analyst", AIMessage(content="Report"), value=prompt)
    assert runtime.handoffs["Fundamentals Analyst"]["metric_count"] == len(q["metrics"])


def test_request_cache_ignores_graph_ids_but_preserves_evidence(tmp_path):
    from langchain_core.messages import HumanMessage

    class Backend:
        calls = 0

        def invoke(self, *a, **kw):
            self.calls += 1
            return AIMessage(content="Report")

    r = Runtime({"data_cache_dir": str(tmp_path)})
    m = Backend()
    r.invoke("Trader", {"model": "a"}, m, [HumanMessage(content="Same evidence", id="run-1")], {})
    r.invoke("Trader", {"model": "a"}, m, [HumanMessage(content="Same evidence", id="run-2")], {})
    assert m.calls == 1
    r.invoke(
        "Trader", {"model": "a"}, m, [HumanMessage(content="Changed evidence", id="run-2")], {}
    )
    assert m.calls == 2


def test_statement_compaction_keeps_all_labelled_values_and_zero(monkeypatch):
    from tradingagents.dataflows import router

    q = bundle()
    q.update(
        analysis_date="2026-10-30",
        statements={
            "income": {
                "fields": {"sales": "Net sales", "cost": "Costs", "empty": "Missing"},
                "quarters": [
                    {
                        "yearReport": 2026,
                        "lengthReport": 3,
                        "publicDate": "2026-10-29",
                        "sales": 123,
                        "cost": 0,
                        "empty": None,
                        "unlabelled_null": None,
                    }
                ],
                "years": [],
            }
        },
        basis=[],
    )
    with vietnam.vendor_scope(q):
        text = router.VENDOR_METHODS["get_income_statement"]["vietnam"]("FPT.VN")
    rows = list(csv.DictReader(io.StringIO(text[text.index("Period / publication date"):])) )
    assert rows == [{
        "Period / publication date": "2026-Q3 public:2026-10-29",
        "Net sales [sales]": "123", "Costs [cost]": "0",
    }]
    assert "unlabelled_null" not in text and "Missing [empty]" not in text


@pytest.mark.parametrize(
    "source,timing",
    [
        (
            {
                "name": "Retrieved source",
                "url": "https://example.test/retrieved",
                "retrieved_at": "2026-10-30T08:00:00Z",
            },
            "retrieved 2026-10-30T08:00:00Z",
        ),
        (
            {
                "name": "Observed source",
                "url": "https://example.test/observed",
                "observed_at": "2026-10-30T08:00:00Z",
                "published": "2026-10-08",
            },
            "observed 2026-10-30T08:00:00Z",
        ),
        (
            {"name": "Undated source", "url": "https://example.test/undated"},
            "retrieval/observation time unavailable",
        ),
    ],
)
def test_saved_export_includes_evidence_and_no_execution_from_prose(tmp_path, source, timing):
    from desktop.integration import append_evidence
    from desktop.report_runtime import execution_details
    from tradingagents.reporting import write_report_tree

    state = {
        "trade_date": "2026-10-30",
        "final_rating": "Hold",
        "final_trade_decision": "**Rating**: Hold\nNo executable trade.",
    }
    path = write_report_tree(state, "FPT.VN", tmp_path, html=True)
    (tmp_path / "execution.json").write_text(
        json.dumps(
            execution_details(
                {"llm_provider": "test", "quick_think_llm": "test", "deep_think_llm": "test"}
            )
        )
    )
    result = {
        "quantitative": {
            "ticker": "FPT.VN",
            "quote_date": "2026-10-29",
            "metrics": {
                "close": {
                    "value": 52700,
                    "unit": "VND/share",
                    "asof": "2026-10-29",
                    "formula": "Completed close",
                    "source": "Test source",
                }
            },
            "basis": [],
            "warnings": [],
            "sources": [source],
        },
        "paper_proposal": {"status": "BLOCKED"},
    }
    append_evidence(path, "FPT.VN", state, None, result)
    assert "52700" in path.read_text()
    assert "52700" in path.with_suffix(".html").read_text()
    assert "BLOCKED" in (tmp_path / "7_evidence/evidence.md").read_text()
    assert timing in path.read_text()
    assert timing in path.with_suffix(".html").read_text()


@pytest.mark.parametrize("published", ["", "invalid", "2026-00-01", "2026-11-01", None])
def test_financials_without_valid_past_publication_are_withheld(published):
    assert not vietnam._published({"publicDate": published}, "2026-10-30")


def test_each_downstream_role_receives_same_snapshot_and_explicit_missing(tmp_path):
    from langchain_core.messages import HumanMessage

    quant = {
        "ticker": "FPT.VN",
        "company_name": "FPT",
        "exchange": "HOSE",
        "analysis_date": "2026-10-30",
        "currency": "VND",
        "provider": "Test source",
        "metrics": {"close": {"value": 52700}, "pe_ttm": {"value": None}},
        "missing": ["pe_ttm"],
        "warnings": [],
        "basis": [],
        "fingerprint": "shared-quant-test",
    }

    class Backend:
        def invoke(self, *args, **kwargs):
            return AIMessage(content="Evidence-based report")

    runtime = Runtime({"data_cache_dir": str(tmp_path)}, quant=quant)
    for role in [
        "Bull Researcher",
        "Bear Researcher",
        "Research Manager",
        "Trader",
        "Aggressive Analyst",
        "Conservative Analyst",
        "Neutral Analyst",
    ]:
        runtime.invoke(
            role,
            {"provider": "test", "model": "test"},
            Backend(),
            runtime.prompt([HumanMessage(content="Original role instructions")], role),
            {},
        )
    assert len(runtime.handoffs) == 7
    assert {r["snapshot_fingerprint"] for r in runtime.handoffs.values()} == {"shared-quant-test"}
    assert all(r["missing_metrics"] == ["pe_ttm"] for r in runtime.handoffs.values())


def test_missing_capsule_blocks_false_completion(tmp_path):
    class Backend:
        def invoke(self, *args, **kwargs):
            return AIMessage(content="A polished but ungrounded reply")

    quant = {
        "ticker": "FPT.VN",
        "analysis_date": "2026-10-30",
        "metrics": {"close": {"value": 52700}},
        "fingerprint": "required-context",
    }
    runtime = Runtime({"data_cache_dir": str(tmp_path)}, quant=quant)
    with pytest.raises(ValueError, match="handoff"):
        runtime.invoke("Trader", {}, Backend(), [], {})
    assert "Trader" not in runtime.handoffs


def test_news_prompt_keeps_full_tool_response_and_removes_only_identical_snapshot_rows(tmp_path):
    from langchain_core.messages import ToolMessage

    day = "2026-11-10"
    exact = {"id": "one", "excerpt": "First original excerpt"}
    changed = {"id": "two", "excerpt": "Second original excerpt"}
    untouched = {"id": "three", "excerpt": "Third original excerpt"}
    q = bundle()
    q["analysis_date"] = day
    q["market_news"] = {"records": [exact, changed, untouched], "status": "available"}
    company = {"headline": "Original company headline", "published": day,
               "url": "https://iq.vietcap.com.vn/sample"}
    q["news"] = [company]
    q["news_coverage"] = {"status": "available", "end_date": day}
    data = {"upstream": "International original", "vneconomy_rss": {
        "requested_dates": ["2026-11-03", day],
        "records": [exact, {**changed, "excerpt": "Changed tool excerpt"}],
    }}
    msg = ToolMessage(name="get_global_news", tool_call_id="news", content=json.dumps(data))
    runtime = Runtime({"data_cache_dir": str(tmp_path)}, quant=q)
    system, output = runtime.prompt([msg], "News Analyst")
    assert output == msg
    assert exact["excerpt"] not in system.content
    snapshot, _ = json.JSONDecoder().raw_decode("{" + system.content.split("\n{", 1)[1])
    assert snapshot["market_news"]["record_ids_in_get_global_news"] == ["one"]
    assert changed["excerpt"] in system.content and untouched["excerpt"] in system.content
    assert q["market_news"]["records"] == [exact, changed, untouched]
    for role in ("Market Analyst", "Research Manager", "Trader", "Neutral Analyst", "Portfolio Manager"):
        prompt = runtime.prompt([msg], role)
        assert exact["excerpt"] in prompt[0].content
        downstream, _ = json.JSONDecoder().raw_decode("{" + prompt[0].content.split("\n{", 1)[1])
        assert downstream["company_news"] == {"items": [company]}
        assert downstream["news_coverage"] == q["news_coverage"]
        receipt = runtime._verify_input(role, prompt, prompt[0].content)
        assert receipt["evidence_section_sha256"]["company_news"] == vietnam.digest(
            {"items": [company]}
        )
    failed = msg.model_copy(update={"status": "error"})
    assert exact["excerpt"] in runtime.prompt([failed], "News Analyst")[0].content

    initial = runtime.prompt([], "News Analyst")[0].content
    assert company["headline"] in initial and exact["excerpt"] in initial
    company_result = ToolMessage(
        name="get_news", tool_call_id="company",
        content=json.dumps({"snapshot_coverage": q["news_coverage"], "items": [company]}),
    )
    system, output = runtime.prompt([company_result], "News Analyst")
    result, _ = json.JSONDecoder().raw_decode("{" + system.content.split("\n{", 1)[1])
    assert company["headline"] not in system.content and output == company_result
    assert result["company_news"] == {"items": [], "items_in_get_news": 1}
    assert company["headline"] in runtime.prompt(
        [company_result.model_copy(update={"status": "error"})], "News Analyst"
    )[0].content


def test_fifty_two_week_extrema_require_coverage_and_exclude_older_bars():
    empty = {"fields": {}, "quarters": [], "years": []}
    book = dict.fromkeys(("income", "cash", "balance"), empty)
    rows = [
        {**bars()[0], "date": "2025-10-01", "high": 80000, "low": 1000},
        {**bars()[0], "date": "2025-11-13", "high": 51000, "low": 49000},
        {**bars()[0], "date": "2026-01-02", "high": 63000, "low": 40000},
        {**bars()[0], "date": "2026-11-11", "high": 57000, "low": 45000},
    ]
    metrics, _ = vietnam.compute(rows, book)
    assert metrics["high_52w"]["value"] == 63000
    assert metrics["low_52w"]["value"] == 40000
    assert metrics["high_52w"]["asof"] == "2026-11-11"
    assert "3 observed sessions from 2025-11-12" in metrics["low_52w"]["formula"]
    short_history, _ = vietnam.compute(rows[1:], book)
    assert short_history["high_52w"]["value"] is None
    assert short_history["low_52w"]["value"] is None


def test_compact_capsule_shares_exact_repeated_metadata_without_changing_tool_output():
    q = bundle()
    q["metrics"] = {
        f"example_{n}": {
            "value": n, "unit": "fraction", "source": "A long shared financial source URL",
            "formula": "A long repeated reporting definition", "asof": "2026-Q1",
        }
        for n in range(4)
    }
    q["domestic_macro"] = {
        "series": {
            f"series_{n}": {"unit": "index", "source_url": "https://example.test/shared-long",
                            "latest": {"value": n}, "scope": "A repeated series scope"}
            for n in range(4)
        }
    }
    original = vietnam.capsule(q)
    compact = vietnam.capsule(q, compact=True)
    assert len(compact) < len(original)
    reconstructed = json.loads(compact)
    refs = reconstructed.pop("metric_metadata_refs")
    macro = reconstructed["domestic_macro"]
    series_refs = macro.pop("series_metadata_refs")
    for records, references in [(reconstructed["metrics"], refs), (macro["series"], series_refs)]:
        for record in records.values():
            for field, value in record.items():
                if isinstance(value, str) and value in references:
                    record[field] = references[value]
    assert reconstructed == json.loads(original)
    assert vietnam.capsule(q) == original


def test_verified_market_tool_returns_ohlcv_and_bounded_dated_closes():
    from tradingagents.agents.tools import get_verified_market_snapshot

    q = bundle()
    q["prices"] = [
        {**bars()[0], "date": "2026-10-29", "close": 24900},
        {**bars()[0], "date": "2026-10-30", "close": 25100},
        {**bars()[0], "date": "2026-11-02", "close": 99000},
    ]
    q["analysis_date"] = "2026-10-30"
    with vietnam.vendor_scope(q):
        response = get_verified_market_snapshot.func(
            symbol=q["ticker"], curr_date=q["analysis_date"], trade_date=q["analysis_date"], look_back_days=2
        )
    assert response.startswith(vietnam.VERIFIED_SNAPSHOT_PREFIX)
    snapshot = json.loads(response.removeprefix(vietnam.VERIFIED_SNAPSHOT_PREFIX))
    assert snapshot["latest_ohlcv"] == {k: q["prices"][1][k] for k in ("date", "open", "high", "low", "close", "volume")}
    assert snapshot["recent_closes"] == [
        {"date": "2026-10-29", "close": 24900}, {"date": "2026-10-30", "close": 25100},
    ]
    assert snapshot["snapshot_fingerprint"] == q["fingerprint"]
    assert "rsi" in snapshot["technical_indicators"]
    for name, item in snapshot["close_relationships"].items():
        difference = snapshot["latest_ohlcv"]["close"] - item["reference_vnd"]
        assert item["close_minus_reference_vnd"] == difference
        assert item["relationship"] == ("above" if difference > 0 else "below" if difference < 0 else "equal")
    assert "crossover" in snapshot["scope"]
    assert "99000" not in response


def test_market_tool_receipt_only_captures_exact_canonical_data(tmp_path):
    from langchain_core.messages import AIMessage, ToolMessage
    from desktop.technical_vietnam import verified_snapshot

    q = bundle()
    q["prices"] = [{**bars()[0], "date": q["analysis_date"]}]
    runtime = Runtime({"data_cache_dir": str(tmp_path)}, quant=q)
    content = verified_snapshot(q, q["analysis_date"])
    message = ToolMessage(
        name="get_verified_market_snapshot", content=content, tool_call_id="tool"
    )
    wrong = message.model_copy(update={"content": content.replace(q["fingerprint"], "wrong")})
    prompt = runtime.prompt([wrong, message, message], "Market Analyst")
    runtime._capture("Market Analyst", AIMessage(content="Market report"), value=prompt)
    receipt, = runtime.market_tool_receipts.values()
    assert receipt["snapshot_fingerprint"] == q["fingerprint"]
    assert receipt["latest_ohlcv"]["close"] == q["prices"][0]["close"]
    assert receipt["recent_close_count"] == 1


def test_market_input_has_dated_ohlcv_before_the_first_model_call(tmp_path):
    q = bundle()
    q["analysis_date"] = "2026-10-30"
    q["prices"] = bars()
    runtime = Runtime({"data_cache_dir": str(tmp_path)}, quant=q)
    prompt = runtime.prompt([], "Market Analyst")
    snapshot, _ = json.JSONDecoder().raw_decode("{" + prompt[0].content.split("\n{", 1)[1])
    market = snapshot["market_snapshot"]
    assert market["latest_ohlcv"] == q["prices"][-1]
    assert market["recent_ohlcv"] == q["prices"]
    assert "close_50_sma" in market["technical_indicators"]
    runtime._capture("Market Analyst", AIMessage(content="checked"), value=prompt)
    assert runtime.handoffs["Market Analyst"]["evidence_section_sha256"]["market_snapshot"] == vietnam.digest(market)


@pytest.mark.parametrize("alter", ["number", "statement", "fingerprint_only"])
def test_preflight_rejects_altered_or_omitted_inputs_before_model_or_budget(tmp_path, alter):
    from langchain_core.messages import SystemMessage

    q = bundle()
    q["statements"] = {
        "income": {
            "fields": {"net": "Net income"},
            "quarters": [{"yearReport": 2026, "lengthReport": 2, "publicDate": "2026-08-01", "net": 827392}],
            "years": [],
        }
    }
    runtime = Runtime({"data_cache_dir": str(tmp_path)}, quant=q, preflight=True)
    valid, = runtime.prompt([], "Fundamentals Analyst")
    if alter == "number":
        wrong = valid.content.replace("827392.0", "827393.0")
    elif alter == "statement":
        wrong = valid.content.replace('"latest_financial_statements"', '"latest_financial_summary"', 1)
    else:
        wrong = q["fingerprint"] + " " + " ".join(q["metrics"])
    assert wrong != valid.content

    class NoBackend:
        def invoke(self, *args, **kwargs):
            pytest.fail("Attempted a model call with altered evidence")

    with pytest.raises(ValueError, match="handoff"):
        runtime.invoke("Fundamentals Analyst", {}, NoBackend(), [SystemMessage(content=wrong)], {})
    assert not runtime.stats and not runtime.handoffs
