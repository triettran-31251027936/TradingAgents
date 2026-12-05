"""Keep native finished checkpoints until desktop evidence exports succeed."""

import copy
import json
from pathlib import Path
from types import SimpleNamespace
from typing import TypedDict

import pytest
from langchain_core.messages import AIMessage
from langgraph.graph import END, START, StateGraph

from desktop import bridge, integration
from desktop.runtime_models import ExecutablePortfolioDecision
from tradingagents import backtest
from tradingagents.default_config import DEFAULT_CONFIG
from tradingagents.graph import trading_graph
from tradingagents.graph.checkpointer import checkpoint_step


class State(TypedDict, total=False):
    company_of_interest: str
    trade_date: str
    market_report: str
    final_trade_decision: str
    final_rating: str


def fixture_graph(monkeypatch, control):
    class Graph(trading_graph.TradingAgentsGraph):
        instances = []

        def __init__(self, selected_analysts=None, *, config, callbacks=(), **kwargs):
            self.config = config
            self.selected_analysts = selected_analysts or ["market"]
            self.callbacks = list(callbacks)
            self._checkpointer_ctx = None
            self.debug = False
            self.propagator = SimpleNamespace(
                get_graph_args=lambda **kw: {
                    "config": {"callbacks": kw.get("callbacks", [])},
                }
            )
            self.resolve_instrument_context = lambda *a, **kw: "Synthetic instrument"

            def market(state):
                control["market"] += 1
                runtime = control["runtimes"][-1]
                runtime.invoke(
                    "Market Analyst",
                    {"provider": "deepseek"},
                    SimpleNamespace(
                        invoke=lambda *a, **kw: AIMessage(
                            content="Synthetic partial",
                            response_metadata={
                                "finish_reason": control.get("finish_reason", "length")
                            },
                        ),
                    ),
                    runtime.prompt("Synthetic evidence", "Market Analyst"),
                    {},
                )
                return {"market_report": "Synthetic partial"}

            def manager(state):
                control["manager"] += 1
                if control.get("interrupt_manager"):
                    raise RuntimeError("Synthetic Portfolio Manager interruption")
                runtime = control["runtimes"][-1]
                value = (
                    ExecutablePortfolioDecision(**control["decision"])
                    if "decision" in control
                    else ExecutablePortfolioDecision(
                        rating="Hold",
                        executive_summary="Synthetic",
                        investment_thesis="Synthetic",
                        execution={
                            "action": "Hold",
                            "quantity": 0,
                            "limit_price": None,
                            "rationale": "Synthetic",
                            "data_gaps": [],
                        },
                    )
                )
                runtime._capture(
                    "Portfolio Manager",
                    value,
                    value=runtime.prompt("Synthetic manager", "Portfolio Manager"),
                )
                runtime.persist()
                return {
                    "final_trade_decision": f"Rating: {value.rating}\nSynthetic decision",
                    "final_rating": value.rating,
                }

            builder = StateGraph(State)
            builder.add_node("market", market)
            builder.add_node("manager", manager)
            builder.add_edge(START, "market")
            builder.add_edge("market", "manager")
            builder.add_edge("manager", END)
            self.workflow = builder
            self.graph = builder.compile()
            self.instances.append(self)

        def create_run_state(self, ticker, asof, asset_type="stock", portfolio=None):
            return {"company_of_interest": ticker, "trade_date": asof}

        def record_decision(self, *args):
            control["record"] += 1

    def routing(graph, routes, callbacks=(), runtime=None):
        if runtime:
            control["runtimes"].append(runtime)

    monkeypatch.setattr(integration, "apply_role_models", routing)
    return Graph


@pytest.mark.parametrize("mode", ["analysis", "backtest"])
def test_completed_graph_survives_export_failure_and_retries_without_models(
    tmp_path, monkeypatch, mode
):
    control = {"market": 0, "manager": 0, "record": 0, "runtimes": []}
    Graph = fixture_graph(monkeypatch, control)
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg.update(
        checkpoint_enabled=True,
        data_cache_dir=str(tmp_path / "cache"),
        results_dir=str(tmp_path / "reports"),
        memory_log_path=str(tmp_path / "memory.md"),
        desktop_usage={"enabled": True, "cache_enabled": False},
        desktop_budget={"enabled": True, "deepseek_max_requests": 1},
        desktop_vietnam={"enabled": False},
    )
    monkeypatch.setattr(bridge, "emit", lambda *args: None)
    original = integration.artifacts
    fail = {"enabled": True}

    def export(*args, **kwargs):
        if fail["enabled"]:
            raise OSError("Synthetic export failure")
        return original(*args, **kwargs)

    monkeypatch.setattr(integration, "artifacts", export)
    monkeypatch.setattr(trading_graph, "TradingAgentsGraph", Graph)
    monkeypatch.setattr(backtest, "TradingAgentsGraph", Graph)

    def run():
        if mode == "analysis":
            return bridge.analyze(
                {"ticker": "FPT.VN", "date": "2026-01-09", "analysts": ["market"]}, cfg
            )
        with integration.backtest_scope(cfg, lambda *args: None):
            graph = backtest.TradingAgentsGraph(["market"], config=cfg)
            return graph.propagate("FPT.VN", "2026-01-09")

    with pytest.raises(OSError, match="Synthetic export"):
        run()
    first = Graph.instances[-1]
    assert (
        checkpoint_step(
            cfg["data_cache_dir"], "FPT.VN", "2026-01-09", first._run_signature("stock")
        )
        is not None
    )
    assert list((Path(cfg["data_cache_dir"]) / "desktop-checkpoints").glob("*.json"))
    fail["enabled"] = False
    result = run()
    assert control["market"] == 1 and control["manager"] == 1
    runtime = control["runtimes"][-1]
    assert runtime.decision["execution"]["action"] == "Hold"
    assert runtime.paid_budget.calls == 1
    assert runtime.incomplete_roles == {"Market Analyst": "output_token_limit"}
    assert runtime._checkpoint is None
    assert not list((Path(cfg["data_cache_dir"]) / "desktop-checkpoints").glob("*.json"))
    final = Graph.instances[-1]
    assert (
        checkpoint_step(
            cfg["data_cache_dir"], "FPT.VN", "2026-01-09", final._run_signature("stock")
        )
        is None
    )
    if mode == "analysis":
        assert result["rating"] == "Hold"
        assert result["report_quality"]["required_outputs_complete"] is False
    else:
        assert result[0]["market_report"] == "Synthetic partial"


@pytest.mark.parametrize("failure_stage", ["evidence", "report"])
def test_real_grid_does_not_skip_a_cell_whose_evidence_export_failed(
    tmp_path, monkeypatch, failure_stage
):
    from tradingagents.memory import TradingMemoryLog
    from tradingagents.memory.settlement import Settlement

    control = {"market": 0, "manager": 0, "record": 0, "runtimes": []}
    Base = fixture_graph(monkeypatch, control)

    class GridGraph(Base):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.memory_log = TradingMemoryLog(self.config)

        def record_decision(self, ticker, asof, state):
            control["record"] += 1
            self.memory_log.store_decision(
                ticker, asof, state["final_trade_decision"], rating="Hold"
            )

        def settle_pending(self, ticker):
            # Outcome collection/reflection is outside this export-resume test.
            return Settlement()

    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg.update(
        checkpoint_enabled=True,
        data_cache_dir=str(tmp_path / "cache"),
        results_dir=str(tmp_path / "reports"),
        desktop_usage={"enabled": True, "cache_enabled": False},
        desktop_budget={"enabled": True, "deepseek_max_requests": 1},
        desktop_vietnam={"enabled": False},
    )
    monkeypatch.setattr(backtest, "TradingAgentsGraph", GridGraph)
    method = "artifacts" if failure_stage == "evidence" else "backtest_report"
    original = getattr(integration, method)
    fail = {"enabled": True}

    def export(*args, **kwargs):
        value = original(*args, **kwargs)
        if fail["enabled"]:
            raise OSError("Synthetic evidence export failure")
        return value

    monkeypatch.setattr(integration, method, export)
    with integration.backtest_scope(cfg, lambda *args: None):
        first = backtest.run_backtest(["BSR.VN"], ["2026-01-09"], cfg, run_id="export_resume")
    assert first.cells_run == 0 and len(first.failures) == 1
    assert not TradingMemoryLog({"memory_log_path": str(first.log_path)}).load_entries()
    assert control["record"] == 0
    assert bridge.history(cfg) == []
    assert list(Path(cfg["results_dir"]).rglob(".publishing"))
    fail["enabled"] = False
    with integration.backtest_scope(cfg, lambda *args: None):
        resumed = backtest.run_backtest(["BSR.VN"], ["2026-01-09"], cfg, run_id="export_resume")
    assert resumed.cells_run == 1 and resumed.skipped == 0 and not resumed.failures
    assert control["market"] == control["manager"] == control["record"] == 1
    reports = bridge.history(cfg)
    assert len(reports) == 1 and reports[0]["backtest"]
    report = bridge.report_path(reports[0]["id"], cfg)
    assert report.with_suffix(".html").is_file()
    assert (report.parent / "1_analysts/market.md").read_text() == "Synthetic partial"
    assert (report.parent / "5_portfolio/decision.md").is_file()
    assert (report.parent / "integration.json").is_file()
    assert not (report.parent / ".publishing").exists()
    assert len(TradingMemoryLog({"memory_log_path": str(resumed.log_path)}).load_entries()) == 1
    assert not list((tmp_path / "cache/desktop-checkpoints").glob("*.json"))


def paper_evidence(today):
    """Valid decoded snapshot for checking publication and recovery only."""
    statement = {
        "fields": {"amount": "Synthetic report line"},
        "quarters": [{"yearReport": 2025, "lengthReport": 4, "publicDate": today, "amount": 1}],
        "years": [],
    }
    metrics = {
        key: {
            "value": 1000 if key == "close" else 1,
            "unit": "synthetic", "asof": today, "formula": "synthetic", "source": "isolated fixture",
        }
        for key in ("close", "adv20", "rsi", "macd", "volatility20_annual", "historical_var95_1d")
    }
    return {
        "ticker": "VHM.VN",
        "analysis_date": today,
        "exchange": "HOSE",
        "company_name": "Synthetic VHM fixture",
        "fingerprint": "synthetic-not-market-data",
        "prices": [{"date": today, "open": 1000, "high": 1000, "low": 1000, "close": 1000, "volume": 100000}],
        "metrics": metrics,
        "statements": dict.fromkeys(("income", "balance", "cash"), statement),
        "news_coverage": {
            "status": "empty_sample", "start_date": today, "end_date": today,
            "pages_received": 1, "provider_last_page_reached": True,
        },
        "insider_dealings": {
            "status": "available", "ticker": "VHM.VN", "asof": today,
            "first_observed_at": today + "T17:00:00+07:00",
            "source_url": "https://example.test/insider", "source_page": "https://example.test/insider",
            "retrieved_count": 1, "source_total": 1,
            "records": [{"source_announcement_date": today, "stage": "undated_result", "actor_scope": "other_or_unknown"}],
        },
        "missing": [],
        "warnings": [],
        "basis": [],
        "sources": [],
    }


@pytest.mark.parametrize("corrupted", [False, True])
def test_interrupted_bid_run_keeps_exact_dated_input_and_paid_attempt(tmp_path, monkeypatch, corrupted):
    day = "2026-12-04"
    control = {"market": 0, "manager": 0, "record": 0, "runtimes": [], "interrupt_manager": True}
    graph = fixture_graph(monkeypatch, control)
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg.update(
        checkpoint_enabled=True,
        data_cache_dir=str(tmp_path / "cache"),
        results_dir=str(tmp_path / "reports"),
        memory_log_path=str(tmp_path / "memory.md"),
        desktop_usage={"enabled": True, "cache_enabled": False},
        desktop_budget={"enabled": True, "deepseek_max_requests": 1},
        desktop_vietnam={"enabled": True, "paper_enabled": False},
    )
    original = paper_evidence(day)
    original.update(ticker="BID.VN", company_name="Synthetic BID")
    original["metrics"]["pb"] = {**original["metrics"]["close"], "value": 1.17}
    original["fingerprint"] = integration.vietnam.digest({
        key: value for key, value in original.items() if key not in {"fingerprint", "sources"}
    })
    later = copy.deepcopy(original)
    later["metrics"]["pb"]["value"] = None
    later["fingerprint"] = "later-provider-snapshot"
    collected = []

    def collect(*args, **kwargs):
        collected.append(args[0])
        return copy.deepcopy(original if len(collected) == 1 else later)

    monkeypatch.setattr(integration.vietnam, "load", collect)
    monkeypatch.setattr(trading_graph, "TradingAgentsGraph", graph)
    monkeypatch.setattr(bridge, "emit", lambda *args: None)
    payload = {"ticker": "BID.VN", "date": day, "analysts": ["market"]}
    with pytest.raises(RuntimeError, match="Synthetic Portfolio Manager interruption"):
        bridge.analyze(payload, cfg)
    assert "desktop_quant_fingerprint" not in cfg and "tool_vendors" in cfg
    assert cfg["tool_vendors"].get("get_stock_data") != "vietnam"
    checkpoint, = (Path(cfg["data_cache_dir"]) / "desktop-evidence-checkpoints").glob("*.json")
    assert checkpoint.stat().st_mode & 0o777 == 0o600
    before = json.loads(checkpoint.read_text())
    assert before["evidence"]["quant"] == original

    control["interrupt_manager"] = False
    if corrupted:
        before["evidence"]["quant"]["metrics"]["pb"]["value"] = 99
        checkpoint.write_text(json.dumps(before))
        with pytest.raises(ValueError, match="Không xác minh được bộ dữ liệu"):
            bridge.analyze(payload, cfg)
        assert control["manager"] == 1 and checkpoint.exists()
    else:
        result = bridge.analyze(payload, cfg)
        assert result["quantitative"]["metrics"]["pb"]["value"] == 1.17
        assert control["manager"] == 2 and control["record"] == 1
        assert control["runtimes"][-1].paid_budget.calls == 1
        assert not checkpoint.exists()
    assert collected == ["BID.VN"] and control["market"] == 1


def test_paper_export_failure_resumes_same_graph_without_duplicate_proposal(tmp_path, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from desktop.practice import PracticeStore
    from desktop.vietnam import digest

    today = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date().isoformat()
    control = {"market": 0, "manager": 0, "record": 0, "runtimes": [], "finish_reason": "stop"}
    control["decision"] = {
        "rating": "Overweight",
        "executive_summary": "Synthetic",
        "investment_thesis": "Synthetic",
        "execution": {
            "action": "Buy",
            "quantity": 100,
            "limit_price": 1000,
            "rationale": "Synthetic test only",
            "data_gaps": [],
        },
    }
    Graph = fixture_graph(monkeypatch, control)
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg.update(
        checkpoint_enabled=True,
        data_cache_dir=str(tmp_path / "cache"),
        results_dir=str(tmp_path / "reports"),
        memory_log_path=str(tmp_path / "memory.md"),
        desktop_usage={"enabled": True, "cache_enabled": False},
        desktop_budget={"enabled": True, "deepseek_max_requests": 1},
        desktop_vietnam={"enabled": False},
    )
    store = PracticeStore(cfg["data_cache_dir"])
    quant = paper_evidence(today)
    original_prepare = integration.prepare

    def prepare(graph, *args, **kwargs):
        _, runtime, portfolio, _ = original_prepare(graph, *args, **kwargs)
        graph.config["desktop_paper_context_fingerprint"] = digest(store.snapshot())
        graph.config["desktop_quant_fingerprint"] = quant["fingerprint"]
        return quant, runtime, portfolio, store

    monkeypatch.setattr(integration, "prepare", prepare)
    monkeypatch.setattr(trading_graph, "TradingAgentsGraph", Graph)
    monkeypatch.setattr(bridge, "emit", lambda *args: None)
    fail = {"enabled": True}
    append = integration.append_evidence

    def append_then_fail(*args, **kwargs):
        append(*args, **kwargs)
        if fail["enabled"]:
            raise OSError("Synthetic failure after proposal and complete report")

    monkeypatch.setattr(integration, "append_evidence", append_then_fail)
    payload = {"ticker": "VHM.VN", "date": today, "analysts": ["market"]}
    original_book = store.snapshot()
    with pytest.raises(OSError, match="Synthetic failure"):
        bridge.analyze(payload, cfg)
    assert store.snapshot() == original_book
    assert control["record"] == 0
    assert bridge.history(cfg) == []
    assert list(Path(cfg["results_dir"]).rglob(".publishing"))
    assert list((Path(cfg["data_cache_dir"]) / "desktop-checkpoints").glob("*.json"))
    fail["enabled"] = False
    result = bridge.analyze(payload, cfg)
    assert control["market"] == control["manager"] == control["record"] == 1
    assert control["runtimes"][-1].paid_budget.calls == 1
    assert result["paper_proposal"]["status"] == "PROPOSED"
    assert result["paper_proposal"]["human_approval_required"]
    book = store.snapshot()
    assert len(book["orders"]) == 1 and book["orders"][0]["status"] == "PROPOSED"
    assert book["cash"] == 3_000_000 and book["positions"] == {}
    assert len(bridge.history(cfg)) == 1
    assert not list((Path(cfg["data_cache_dir"]) / "desktop-checkpoints").glob("*.json"))


@pytest.mark.parametrize("stage", ["marker", "record", "clear", "metadata"])
def test_committed_publication_recovers_before_constructing_any_new_models(
    tmp_path, monkeypatch, stage
):
    import json
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from desktop import vietnam
    from desktop.practice import PracticeStore
    from desktop.runtime_checkpoint import RuntimeCheckpoint
    from tradingagents.memory import TradingMemoryLog

    today = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date().isoformat()
    control = {"market": 0, "manager": 0, "record": 0, "runtimes": [], "finish_reason": "stop"}
    control["decision"] = {
        "rating": "Overweight",
        "executive_summary": "Synthetic",
        "investment_thesis": "Synthetic",
        "execution": {
            "action": "Buy",
            "quantity": 100,
            "limit_price": 1000,
            "rationale": "Isolated synthetic receipt test",
            "data_gaps": [],
        },
    }
    Base = fixture_graph(monkeypatch, control)
    crash = {"enabled": True}

    class Graph(Base):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.memory_log = TradingMemoryLog(self.config)

        def record_decision(self, ticker, day, state):
            control["record"] += 1
            self.memory_log.store_decision(
                ticker, day, state["final_trade_decision"], rating=state["final_rating"]
            )
            if stage == "record" and crash["enabled"]:
                raise OSError("Synthetic committed crash")

        def clear_checkpoint_on_success(self, *args, **kwargs):
            super().clear_checkpoint_on_success(*args, **kwargs)
            if stage == "clear" and crash["enabled"]:
                raise OSError("Synthetic committed crash")

    original_unlink = Path.unlink

    def unlink(path, *args, **kwargs):
        if stage == "marker" and path.name == ".publishing" and crash["enabled"]:
            raise OSError("Synthetic committed crash")
        return original_unlink(path, *args, **kwargs)

    original_clear = RuntimeCheckpoint.clear

    def metadata_clear(checkpoint):
        original_clear(checkpoint)
        if stage == "metadata" and crash["enabled"]:
            raise OSError("Synthetic committed crash")

    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg.update(
        checkpoint_enabled=True,
        data_cache_dir=str(tmp_path / "cache"),
        results_dir=str(tmp_path / "reports"),
        memory_log_path=str(tmp_path / "memory.md"),
        desktop_usage={"enabled": True, "cache_enabled": False},
        desktop_budget={"enabled": True, "deepseek_max_requests": 1},
        desktop_vietnam={"enabled": True, "paper_enabled": True},
    )
    quant = paper_evidence(today)
    monkeypatch.setattr(vietnam, "load", lambda *a, **kw: copy.deepcopy(quant))
    monkeypatch.setattr(trading_graph, "TradingAgentsGraph", Graph)
    monkeypatch.setattr(bridge, "emit", lambda *a: None)
    monkeypatch.setattr(Path, "unlink", unlink)
    monkeypatch.setattr(RuntimeCheckpoint, "clear", metadata_clear)
    payload = {"ticker": "VHM.VN", "date": today, "analysts": ["market"]}
    with pytest.raises(OSError, match="Synthetic committed crash"):
        bridge.analyze(payload, cfg)
    store = PracticeStore(cfg["data_cache_dir"])
    committed_book = store.snapshot()
    assert (
        len(committed_book["orders"]) == 1 and committed_book["orders"][0]["status"] == "PROPOSED"
    )
    with store.connect() as db:
        row = db.execute("SELECT id,payload,finished FROM publications").fetchone()
        assert row["finished"] == 0
        value = json.loads(row["payload"])
        key = row["id"]
    assert control["market"] == control["manager"] == 1
    attempts = value["result"]["paid_budget"]
    crash["enabled"] = False
    result = bridge.analyze(payload, cfg)
    assert result["recovered_publication"] and len(Graph.instances) == 1
    assert control["market"] == control["manager"] == 1
    assert store.snapshot() == committed_book
    assert result["paid_budget"] == attempts
    assert result["paper_proposal"]["id"] == committed_book["orders"][0]["id"]
    assert len(TradingMemoryLog(cfg).load_entries()) == 1
    assert store.pending_publication(key) is None
    assert checkpoint_step(cfg["data_cache_dir"], "VHM.VN", today, value["run_signature"]) is None
    assert not list((Path(cfg["data_cache_dir"]) / "desktop-checkpoints").glob("*.json"))
    assert len(bridge.history(cfg)) == 1
    assert store.snapshot()["cash"] == 3_000_000 and not store.snapshot()["positions"]
