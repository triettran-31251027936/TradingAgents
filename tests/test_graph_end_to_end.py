"""The whole graph, end to end, with scripted models and no network.

Every tool-using analyst calls each of its tools once through the vendor router,
the debates and managers run, and the decision is parsed and logged. This pins
the wiring: a restructure that drops a node, a tool or an edge fails here.
"""

from __future__ import annotations

import copy
import time

import pandas as pd
import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
from pydantic import Field

from tradingagents.agents import context, schemas
from tradingagents.agents.analysts import sentiment_analyst
from tradingagents.dataflows import router
from tradingagents.dataflows.vendors.yahoo import market as yahoo_market, snapshot
from tradingagents.default_config import DEFAULT_CONFIG
from tradingagents.graph import trading_graph

TRADE_DATE = "2026-01-09"

# Enough for every free-text reader: the PM's labelled rating and the trader's
# closing proposal line.
TEXT = "Report.\n\n**Rating**: Overweight\n\nFINAL TRANSACTION PROPOSAL: **BUY**"

STRUCTURED = {
    schemas.ResearchPlan: schemas.ResearchPlan(
        recommendation=schemas.PortfolioRating.OVERWEIGHT, rationale="r", strategic_actions="a"),
    schemas.TraderProposal: schemas.TraderProposal(action=schemas.TraderAction.BUY, reasoning="r"),
    # The thesis quotes another party's rating; the decision is still the PM's own.
    schemas.PortfolioDecision: schemas.PortfolioDecision(
        rating=schemas.PortfolioRating.OVERWEIGHT, executive_summary="s",
        investment_thesis="Street consensus rating: Buy (28 of 35 analysts)."),
    schemas.SentimentReport: schemas.SentimentReport(
        overall_band=schemas.SentimentBand.NEUTRAL, overall_score=5.0, confidence="low", narrative="n"),
}

ARGS = {"symbol": "NVDA", "ticker": "NVDA", "curr_date": TRADE_DATE, "start_date": "2026-01-02",
        "end_date": TRADE_DATE, "indicator": "rsi", "topic": "Fed rate cut", "freq": "quarterly"}


class ScriptedModel(BaseChatModel):
    """Calls every bound tool once, then answers with TEXT."""

    structured: bool = False
    tools: tuple = ()
    calls: list = Field(default_factory=list)   # shared across bound copies
    threads: set = Field(default_factory=set)   # threads that served a tool-bound call
    fail_at: int | None = None                  # raise on this call, once

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **kwargs):
        return self.model_copy(update={"tools": tuple(tools)})

    def with_structured_output(self, schema, **kwargs):
        if not self.structured:
            raise NotImplementedError
        return RunnableLambda(lambda _: self._count() or STRUCTURED[schema])

    def _count(self) -> None:
        self.calls.append(1)
        if len(self.calls) == self.fail_at:
            raise RuntimeError("provider unavailable")

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        self._count()
        if self.tools:
            import threading
            import time
            self.threads.add(threading.current_thread().name)
            time.sleep(0.05)   # long enough for concurrent analysts to overlap
        if self.tools and not isinstance(messages[-1], ToolMessage):
            calls = [{"name": t.name, "id": f"call_{i}",
                      "args": {k: v for k, v in ARGS.items()
                               if k in t.tool_call_schema.model_json_schema()["properties"]}}
                     for i, t in enumerate(self.tools)]
            message = AIMessage(content="", tool_calls=calls)
        else:
            message = AIMessage(content=TEXT)
        return ChatResult(generations=[ChatGeneration(message=message)])


class _Client:
    def __init__(self, model):
        self.model = model

    def get_llm(self):
        return self.model


@pytest.fixture
def offline(monkeypatch, tmp_path):
    """Every vendor answers offline; returns the set of router methods called."""
    called: set[str] = set()
    for method, vendors in router.VENDOR_METHODS.items():
        for vendor in vendors:
            monkeypatch.setitem(vendors, vendor,
                                lambda *a, _m=method, **k: called.add(_m) or f"{_m} data")
    prices = pd.DataFrame({
        "Date": pd.bdate_range(end=TRADE_DATE, periods=60),
        "Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.5, "Volume": 1_000_000,
    })
    monkeypatch.setattr(snapshot, "load_ohlcv",
                        lambda *a, **k: called.add("ohlcv") or prices.copy())
    monkeypatch.setattr(sentiment_analyst, "fetch_stocktwits_messages", lambda *a, **k: "no posts")
    monkeypatch.setattr(sentiment_analyst, "fetch_reddit_posts", lambda *a, **k: "no posts")
    monkeypatch.setattr(yahoo_market.yf, "Ticker", lambda s: type("T", (), {"info": {"longName": "NVIDIA"}})())
    context._identity.cache_clear()
    return called


def _graph(tmp_path, monkeypatch, model, debug=False, **config):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg.update(results_dir=str(tmp_path / "results"), data_cache_dir=str(tmp_path / "cache"),
               memory_log_path=str(tmp_path / "log.md"), **config)
    monkeypatch.setattr(trading_graph, "create_tier_client", lambda config, tier, **k: _Client(model))
    return trading_graph.TradingAgentsGraph(config=cfg, debug=debug)


@pytest.mark.unit
@pytest.mark.parametrize("structured", [False, True], ids=["free-text", "structured"])
def test_a_full_run_reaches_a_logged_decision(tmp_path, monkeypatch, offline, structured):
    graph = _graph(tmp_path, monkeypatch, ScriptedModel(structured=structured))

    state, signal = graph.propagate("NVDA", TRADE_DATE)

    assert signal == state["final_rating"] == "Overweight"
    for key in ("market_report", "sentiment_report", "news_report", "fundamentals_report",
                "investment_plan", "trader_investment_plan", "final_trade_decision"):
        assert state[key].strip(), key
    tool_methods = {"get_stock_data", "get_indicators", "get_news", "get_global_news",
                    "get_macro_indicators", "get_prediction_markets", "get_fundamentals",
                    "get_balance_sheet", "get_cashflow", "get_income_statement",
                    "get_insider_transactions", "ohlcv"}
    assert offline == tool_methods
    assert [e["rating"] for e in graph.memory_log.load_entries()] == ["Overweight"]


@pytest.mark.unit
def test_cli_adapter_preserves_the_entire_graph(tmp_path, monkeypatch, offline):
    """Use the new chat adapter through every original role and tool boundary."""
    import json

    from tradingagents.llm_clients.cli_client import CLIChatModel

    def respond(self, prompt, schema):
        for kind, answer in STRUCTURED.items():
            if set(schema["properties"]) == set(kind.model_json_schema()["properties"]):
                return answer.model_dump(mode="json")
        tools_text, history_text = prompt.split("AVAILABLE_TRADINGAGENTS_TOOLS:\n", 1)[1].split(
            "\nCONVERSATION:\n", 1)
        tools, history = json.loads(tools_text), json.loads(history_text)
        calls = []
        if tools and history[-1]["role"] != "tool":
            for spec in tools:
                function = spec["function"]
                args = {k: v for k, v in ARGS.items() if k in function["parameters"]["properties"]}
                calls.append({"name": function["name"], "arguments": json.dumps(args)})
        return {"content": "" if calls else TEXT, "tool_calls": calls}

    monkeypatch.setattr(CLIChatModel, "_execute", respond)
    model = CLIChatModel(provider="codex_cli", executable="unused", runtime_dir=str(tmp_path))
    graph = _graph(tmp_path, monkeypatch, model, checkpoint_enabled=True)
    state, rating = graph.propagate("NVDA", TRADE_DATE)
    assert rating == "Overweight"
    for key in ("market_report", "sentiment_report", "news_report", "fundamentals_report",
                "investment_plan", "trader_investment_plan", "final_trade_decision"):
        assert state[key].strip(), key
    assert state["investment_debate_state"]["bull_history"]
    assert state["investment_debate_state"]["bear_history"]
    assert state["risk_debate_state"]["aggressive_history"]
    assert state["risk_debate_state"]["conservative_history"]
    assert state["risk_debate_state"]["neutral_history"]
    assert graph.memory_log.load_entries()
    reports = graph.save_reports(state, "NVDA")
    assert reports.with_suffix(".html").is_file()
    assert {"get_stock_data", "get_indicators", "get_news", "get_fundamentals"} <= offline


@pytest.mark.unit
def test_an_interrupted_run_resumes_from_its_checkpoint(tmp_path, monkeypatch, offline):
    model = ScriptedModel(fail_at=12)            # past the analysts, before the decision
    graph = _graph(tmp_path, monkeypatch, model, checkpoint_enabled=True)
    with pytest.raises(RuntimeError, match="provider unavailable"):
        graph.propagate("NVDA", TRADE_DATE)
    calls_before = len(model.calls)

    _, signal = graph.propagate("NVDA", TRADE_DATE)

    assert signal == "Overweight"
    resumed_calls = len(model.calls) - calls_before
    full_run = ScriptedModel()
    _graph(tmp_path / "fresh", monkeypatch, full_run).propagate("NVDA", TRADE_DATE)
    # The resumed run makes only the calls the interrupted one had not completed.
    assert resumed_calls == len(full_run.calls) - (model.fail_at - 1)


@pytest.mark.unit
def test_a_graph_reused_across_runs_keeps_no_run_state(tmp_path, monkeypatch, offline):
    """A backtest reuses one graph over its whole grid; holding every run's full
    state would grow without bound."""
    graph = _graph(tmp_path, monkeypatch, ScriptedModel())
    for trade_date in ("2026-01-08", TRADE_DATE):
        graph.propagate("NVDA", trade_date)

    held = [v for v in vars(graph).values() if isinstance(v, dict) and TRADE_DATE in v]
    assert held == []
    assert len(list(tmp_path.glob("results/NVDA/TradingAgentsStrategy_logs/*.json"))) == 2


@pytest.mark.unit
def test_the_analysts_run_at_the_same_time(tmp_path, monkeypatch, offline):
    model = ScriptedModel()
    graph = _graph(tmp_path, monkeypatch, model)

    assert not [n for n in graph.graph.get_graph().nodes if n.startswith("Msg Clear")]
    graph.propagate("NVDA", TRADE_DATE)

    assert len(model.threads) > 1


@pytest.mark.unit
def test_a_debug_run_prints_the_analysts_work_and_reaches_the_same_decision(tmp_path, monkeypatch, offline, capsys):
    """Debug mode streams the analysts' own graphs, so their tool calls still print."""
    graph = _graph(tmp_path, monkeypatch, ScriptedModel(), debug=True)

    state, signal = graph.propagate("NVDA", TRADE_DATE)

    assert signal == "Overweight"
    assert state["market_report"].strip() and state["fundamentals_report"].strip()
    printed = capsys.readouterr().out
    assert "get_stock_data" in printed and "get_balance_sheet" in printed


@pytest.mark.unit
def test_each_report_streams_as_soon_as_its_analyst_files_it(tmp_path, monkeypatch, offline):
    """The main state takes the analysts' reports only when the slowest one is
    done; the CLI shows each report, and stops each clock, as it lands."""
    graph = _graph(tmp_path, monkeypatch, ScriptedModel())
    reports = ("market_report", "sentiment_report", "news_report", "fundamentals_report")

    first = next(state for _, state in graph.stream_run(graph.create_run_state("NVDA", TRADE_DATE),
                                                        **graph.propagator.get_graph_args())
                 if state and any(state.get(k) for k in reports))

    assert sum(bool(first.get(k)) for k in reports) == 1


@pytest.mark.unit
def test_a_streamed_run_reads_its_own_graph_config(tmp_path, monkeypatch, offline):
    """The CLI streams the run; a process-wide config set elsewhere must not reach
    its tools, and the graph's config must not reach the caller between steps."""
    from tradingagents.dataflows.config import get_config, set_config

    graph = _graph(tmp_path, monkeypatch, ScriptedModel(), output_language="French")
    set_config({"output_language": "German"})
    seen = []
    monkeypatch.setitem(router.VENDOR_METHODS["get_stock_data"], "yfinance",
                        lambda *a, **k: seen.append(get_config()["output_language"]) or "prices")

    between = [get_config()["output_language"]
               for _ in graph.stream_run(graph.create_run_state("NVDA", TRADE_DATE), **graph.propagator.get_graph_args())]

    assert seen and set(seen) == {"French"}
    assert set(between) == {"German"}


class LoopingModel(ScriptedModel):
    """Calls a tool on every turn it is offered one (#1420)."""

    tool_turns: list = Field(default_factory=list)    # shared across bound copies
    last_turns: list = Field(default_factory=list)    # histories of the turns offered no tools

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        if not self.tools:
            self.last_turns.append(messages)
            return super()._generate(messages, stop, run_manager, **kwargs)
        self.tool_turns.append(1)
        tool = self.tools[0]
        call = {"name": tool.name, "id": f"call_{len(self.tool_turns)}",
                "args": {k: v for k, v in ARGS.items()
                         if k in tool.tool_call_schema.model_json_schema()["properties"]}}
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="", tool_calls=[call]))])


@pytest.mark.unit
def test_an_analyst_that_keeps_calling_tools_writes_its_report_at_the_limit(tmp_path, monkeypatch, offline):
    """A model that does not stop calling tools must not end the run (#1420)."""
    model = LoopingModel(structured=True)
    graph = _graph(tmp_path, monkeypatch, model, max_tool_rounds=3)

    final_state, rating = graph.propagate("NVDA", TRADE_DATE)

    assert len(model.tool_turns) == 3 * 3   # three tool-using analysts, three rounds each
    for key in ("market_report", "news_report", "fundamentals_report"):
        assert final_state[key] == TEXT
    assert rating == "Overweight"


@pytest.mark.unit
def test_the_last_turn_is_offered_no_tools_and_reads_its_tool_results_as_text(tmp_path, monkeypatch, offline):
    """Offered tools, a model may call one whatever it is told; a history holding
    tool calls may be refused by a provider when no tools are bound."""
    model = LoopingModel(structured=True)
    graph = _graph(tmp_path, monkeypatch, model, max_tool_rounds=2)

    graph.propagate("NVDA", TRADE_DATE)

    wrap_ups = [h for h in model.last_turns if isinstance(h[-1], HumanMessage) and "tool round" in h[-1].content]
    assert len(wrap_ups) == 3
    for history in wrap_ups:
        assert not any(isinstance(m, ToolMessage) or getattr(m, "tool_calls", None) for m in history)
        assert any("returned]" in str(m.content) for m in history)
        assert "tool rounds are spent" in history[0].content   # the system prompt lists no tools


@pytest.mark.unit
def test_a_tool_limit_the_recursion_limit_cannot_hold_is_refused(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="max_tool_rounds"):
        _graph(tmp_path, monkeypatch, ScriptedModel(), max_tool_rounds=60, max_recur_limit=100)


class TimedModel(ScriptedModel):
    """ScriptedModel that records each call's graph step, prompt and timing."""

    seen: list = Field(default_factory=list)    # shared across bound copies

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        step = (run_manager.metadata or {}).get("langgraph_node") if run_manager else None
        started = time.monotonic()
        if step in {"Market Analyst", "agent"} or step == "Memory Log":
            time.sleep(0.2)                     # long enough to see what overlaps
        result = super()._generate(messages, stop, run_manager, **kwargs)
        prompt = "\n".join(str(m.content) for m in messages)
        self.seen.append((step, prompt, started, time.monotonic()))
        return result


@pytest.mark.unit
def test_past_decisions_settle_alongside_the_analysts(tmp_path, monkeypatch, offline):
    from tradingagents.memory import settlement

    model = TimedModel()
    graph = _graph(tmp_path, monkeypatch, model)
    graph.memory_log.store_decision("NVDA", "2025-12-31", "Rating: Buy\n\nBuy NVDA.")
    closes = pd.Series([100.0 + i for i in range(10)], index=pd.bdate_range("2026-01-02", periods=10))
    monkeypatch.setattr(settlement, "get_closes", lambda *a, **k: closes)

    graph.propagate("NVDA", TRADE_DATE)

    reflections = [c for c in model.seen if c[0] == "Memory Log"]
    assert len(reflections) == 1                # settled once, inside the run
    analyst_turns = [c for c in model.seen if c[0] == "agent"]
    assert reflections[0][2] < max(c[3] for c in analyst_turns), "settled before the analysts, not alongside"
    settled = next(e for e in graph.memory_log.load_entries() if e["date"] == "2025-12-31")
    assert not settled["pending"]
    lessons = graph.memory_log.get_past_context("NVDA", as_of=TRADE_DATE)
    assert lessons
    pm_prompt = next(c[1] for c in model.seen if c[0] == "Portfolio Manager")
    assert lessons in pm_prompt


@pytest.mark.unit
def test_a_settlement_failure_is_noted_and_the_run_goes_on(tmp_path, monkeypatch, offline):
    """The analysts have spent their tokens by the time the join waits on settlement."""
    from tradingagents.reporting import write_report_tree

    graph = _graph(tmp_path, monkeypatch, ScriptedModel(structured=True))

    def locked():
        raise OSError("memory log is locked")

    monkeypatch.setattr(graph, "settle_all_pending", locked)
    final_state, rating = graph.propagate("NVDA", TRADE_DATE)

    assert rating == "Overweight"
    assert "could not be settled" in final_state["memory_note"]
    report = write_report_tree(final_state, "NVDA", tmp_path / "report").read_text()
    assert "Memory log: Past decisions could not be settled" in report


@pytest.mark.unit
def test_the_run_settles_other_tickers_due_decisions_too(tmp_path, monkeypatch, offline):
    """A ticker a scheduler stopped analysing still gets its decisions settled (#1445)."""
    from tradingagents.memory import settlement

    graph = _graph(tmp_path, monkeypatch, ScriptedModel(structured=True))
    graph.memory_log.store_decision("MSFT", "2026-01-02", "Rating: Buy\n\nBuy MSFT.")
    closes = pd.Series([100.0 + i for i in range(10)], index=pd.bdate_range("2026-01-02", periods=10))
    monkeypatch.setattr(settlement, "get_closes", lambda *a, **k: closes)

    graph.propagate("NVDA", TRADE_DATE)

    msft = next(e for e in graph.memory_log.load_entries() if e["ticker"] == "MSFT")
    assert not msft["pending"]


@pytest.mark.unit
def test_the_memory_step_reads_lessons_as_of_the_trade_date_and_settles_once(tmp_path, monkeypatch, offline):
    """A past-dated run reads only lessons known by its date (#1251); a resumed run
    that re-runs the step settles nothing twice."""
    from tradingagents.memory import settlement

    graph = _graph(tmp_path, monkeypatch, ScriptedModel(structured=True))
    graph.memory_log.store_decision("NVDA", "2025-12-31", "Rating: Buy\n\nBuy NVDA.")
    closes = pd.Series([100.0 + i for i in range(10)], index=pd.bdate_range("2026-01-02", periods=10))
    monkeypatch.setattr(settlement, "get_closes", lambda *a, **k: closes)
    asked = []
    real = graph.memory_log.get_past_context
    monkeypatch.setattr(graph.memory_log, "get_past_context",
                        lambda ticker, as_of=None, **k: asked.append(as_of) or real(ticker, as_of=as_of, **k))
    state = {"company_of_interest": "NVDA", "trade_date": "2026-01-20"}

    graph._memory_step(state)
    log_after_first = (tmp_path / "log.md").read_text()
    graph._memory_step(state)

    assert asked == ["2026-01-20", "2026-01-20"]
    assert (tmp_path / "log.md").read_text() == log_after_first


@pytest.mark.parametrize("execution_action", ["Buy", "Hold"])
def test_desktop_vietnam_full_graph_reaches_typed_pending_proposal(
    tmp_path, monkeypatch, offline, execution_action
):
    """Original production nodes + desktop routing/tools; scripted inference only."""
    from datetime import datetime, timedelta

    import tradingagents.llm_clients as clients
    from desktop import insider_vietnam, integration, vietnam
    from desktop.grounding import GroundedSentimentReport, ledger
    from desktop.profiles import balanced_routes
    from desktop.runtime_models import ExecutablePortfolioDecision, TokenUsage, messages
    from tests.test_desktop_vn_insider import ms, row

    observed = datetime.now(vietnam.TZ)
    target = observed.date().isoformat()
    for key in ("symbol", "ticker"):
        monkeypatch.setitem(ARGS, key, "VCB.VN")
    for key in ("curr_date", "end_date"):
        monkeypatch.setitem(ARGS, key, target)
    monkeypatch.setitem(ARGS, "start_date", "2025-01-01")
    dates = pd.bdate_range(end=target, periods=60)
    book = {
        k: {
            "fields": {"fixture": "Published fixture"},
            "quarters": [{
                "yearReport": observed.year, "lengthReport": (observed.month - 1) // 3 + 1,
                "publicDate": target, "fixture": 1,
            }],
            "years": [],
        }
        for k in ("income", "balance", "cash")
    }
    last_week = (observed.date() - timedelta(days=7)).isoformat()
    records, warnings, future = insider_vietnam.normalize(
        [row(Stock="VCB", PublishedDate=ms(last_week), PlanBeginDate=ms(last_week),
             PlanEndDate=ms(last_week), RealEndDate=ms(last_week), OrderDate=ms(last_week))],
        "VCB", target, observed,
    )
    assert len(records) == 1 and not warnings and not future
    quant = {
        "ticker": "VCB.VN",
        "company_name": "VCB offline fixture",
        "exchange": "HOSE",
        "analysis_date": target,
        "prices": [
            {
                "date": d.date().isoformat(),
                "open": 10000.0,
                "high": 10100.0,
                "low": 9900.0,
                "close": 10000.0,
                "volume": 1000000.0,
            }
            for d in dates
        ],
        "statements": book,
        "news": [],
        "news_coverage": {
            "status": "empty_sample", "start_date": last_week, "end_date": target,
            "pages_received": 1, "provider_last_page_reached": True, "items_retained": 0,
        },
        "insider_dealings": {
            "ticker": "VCB.VN", "status": "available", "asof": target,
            "first_observed_at": observed.isoformat(), "retrieved_at": observed.isoformat(),
            "source_url": "https://example.test/insiders", "source_page": "https://example.test/insiders",
            "records": records, "retrieved_count": 1, "source_total": 1,
        },
        "metrics": {
            k: {
                "value": v,
                "unit": "ratio",
                "formula": "Offline fixture",
                "source": "Deterministic fixture",
                "asof": target,
                "status": "available",
            }
            for k, v in {
                "close": 10000.0,
                "adv20": 1000000.0,
                "rsi": 52.0,
                "macd": 25.0,
                "volatility20_annual": 0.2,
                "historical_var95_1d": 0.02,
            }.items()
        },
        "currency": "VND",
        "provider": "Offline deterministic fixture",
        "missing": [],
        "basis": [],
        "warnings": [],
        "sources": [],
        "fingerprint": "vn-full-graph-fixture",
    }
    assert vietnam.portfolio_buy_coverage(quant)["meets_minimum"]

    tool_results = []

    class DesktopScriptedModel(ScriptedModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            tool_results.extend(m for m in messages if isinstance(m, ToolMessage))
            return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)

        def with_structured_output(self, schema, **kwargs):
            def answer(value):
                self._count()
                if schema is GroundedSentimentReport:
                    return schema(
                        overall_band="Neutral",
                        overall_score=5,
                        confidence="low",
                        narrative="Offline fixture; no sentiment evidence.",
                        context_readback=ledger(quant, messages(value)),
                        evidence_claims=[],
                    )
                if schema is ExecutablePortfolioDecision:
                    return schema(
                        rating="Buy",
                        executive_summary="Offline orchestration fixture.",
                        investment_thesis="Not an investment recommendation.",
                        execution={
                            "action": execution_action,
                            "quantity": 100 if execution_action == "Buy" else 0,
                            "limit_price": 10000.0 if execution_action == "Buy" else None,
                            "rationale": "Fixture verifies pending proposal only.",
                            "data_gaps": [],
                        },
                    )
                return STRUCTURED[schema]

            return RunnableLambda(answer)

    model = DesktopScriptedModel(structured=True)
    cfg = integration.configure({"desktop_vietnam": {"enabled": True, "paper_enabled": True}})
    graph = _graph(
        tmp_path,
        monkeypatch,
        model,
        desktop_vietnam=cfg["desktop_vietnam"],
        benchmark_map=cfg["benchmark_map"],
        desktop_role_models=balanced_routes(include_antigravity=True),
        checkpoint_enabled=True,
    )
    monkeypatch.setattr(
        clients, "create_tier_client", lambda config, tier, **kwargs: _Client(model)
    )
    monkeypatch.setattr(vietnam, "load", lambda *a, **kw: copy.deepcopy(quant))
    usage = TokenUsage()
    from collections import Counter

    from desktop.model_routing import ROLE_NAMES

    memory_calls = []
    original_memory = graph._memory_step

    def observe_original_memory(state):
        value = original_memory(state)
        memory_calls.append(value)
        return value

    graph._memory_step = observe_original_memory
    q, runtime, portfolio, store = integration.prepare(
        graph, "VCB.VN", target, None, graph.config, [usage], lambda *a: None, allow_paper=True
    )
    with vietnam.vendor_scope(q), vietnam.settlement_scope(graph.config):
        state, rating = graph.propagate("VCB.VN", target, portfolio=portfolio)
    assert rating == "Buy" and runtime.decision["execution"]["action"] == execution_action
    for key in (
        "market_report",
        "sentiment_report",
        "news_report",
        "fundamentals_report",
        "investment_plan",
        "trader_investment_plan",
        "final_trade_decision",
    ):
        assert state[key].strip(), key
    for key in ("bull_history", "bear_history"):
        assert state["investment_debate_state"][key]
    for key in ("aggressive_history", "conservative_history", "neutral_history"):
        assert state["risk_debate_state"][key]
    assert tool_results
    assert not [m for m in tool_results if m.status == "error"]
    assert len(runtime.handoffs) == 12
    assert set(graph.workflow.nodes) == set(ROLE_NAMES)
    assert len(memory_calls) == 1
    assert Counter(spec["provider"] for spec in graph.config["desktop_role_models"].values()) == {
        "codex_cli": 6,
        "deepseek": 6,
        "agy_cli": 1,
    }
    assert runtime.grounding["Sentiment Analyst"]["validated"]
    assert {r["snapshot_fingerprint"] for r in runtime.handoffs.values()} == {quant["fingerprint"]}
    output = tmp_path / "desktop-evidence"
    output.mkdir()
    result = integration.artifacts(output, q, runtime, usage, store, "offline-graph-fixture")
    assert result["paper_proposal"]["status"] == (
        "PROPOSED" if execution_action == "Buy" else "NO_ORDER"
    )
    account = store.snapshot()
    assert account["cash"] == account["nav"] == 3000000 and not account["positions"]
    assert len(account["orders"]) == (1 if execution_action == "Buy" else 0)
    assert all(order["approved_at"] is None for order in account["orders"])
    assert [e["rating"] for e in graph.memory_log.load_entries()] == ["Buy"]
