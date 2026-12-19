"""JSON process bridge for the dedicated desktop; uses the original framework."""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import sys
import threading
from dataclasses import asdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv  # noqa: E402

from tradingagents.default_config import DEFAULT_CONFIG, build_default_config  # noqa: E402

ROLES = [
    "Market Analyst",
    "Sentiment Analyst",
    "News Analyst",
    "Fundamentals Analyst",
    "Memory Log",
    "Bull Researcher",
    "Bear Researcher",
    "Research Manager",
    "Trader",
    "Aggressive Analyst",
    "Conservative Analyst",
    "Neutral Analyst",
    "Portfolio Manager",
]
MANAGED = {
    "results_dir": str(ROOT / "outputs"),
    "data_cache_dir": str(ROOT / "work/runtime/cache"),
    "memory_log_path": str(ROOT / "work/runtime/memory/trading_memory.md"),
}
CONFIG_FILE = ROOT / "config/desktop.json"
WRITE_LOCK = threading.Lock()
RETIRED_DESKTOP_PROVIDERS = {"agy", "antigravity"}


def emit(kind, payload):
    with WRITE_LOCK:
        print(
            json.dumps({"type": kind, "payload": payload}, ensure_ascii=False, default=str),
            flush=True,
        )


def clean_error(message):
    text = str(message)
    for name in (
        "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GOOGLE_API_KEY",
        "FRED_API_KEY", "ALPHA_VANTAGE_API_KEY",
    ):
        secret = os.environ.get(name)
        if secret and len(secret) >= 8:
            text = text.replace(secret, "[redacted]")
    text = re.sub(r"https?://\S+", "[data source]", text)
    return re.sub(r"(?i)(api[ _-]?key|token|authorization)([=:]\s*)\S+", r"\1\2[redacted]", text)[
        :1600
    ]


class Warnings(logging.Handler):
    def emit(self, record):
        if record.levelno >= logging.WARNING:
            emit("warning", {"message": clean_error(record.getMessage())})


def load_environment():
    # The bridge is also imported by tests. Profile loading belongs to its
    # process entry point so importing it never changes the caller's environment.
    global DEFAULT_CONFIG
    load_dotenv(ROOT / "config/agentsroom.env")
    load_dotenv(ROOT / ".env")
    load_dotenv(ROOT / "config/agentsroom.env.example")
    os.environ.setdefault("TRADINGAGENTS_CLI_RUNTIME_DIR", str(ROOT / "work/runtime/cli-models"))
    DEFAULT_CONFIG = build_default_config()


def _migrate_desktop_providers(value):
    from desktop.profiles import codex_route

    previous = value.get("llm_provider")
    if str(previous).strip().lower() in RETIRED_DESKTOP_PROVIDERS:
        value.update(llm_provider="codex_cli", backend_url=None)
    for tier, model in (("quick", "gpt-6-luna"), ("deep", "gpt-6.1-sol")):
        key = f"{tier}_think_provider"
        if str(value.get(key) or previous).strip().lower() in RETIRED_DESKTOP_PROVIDERS:
            value.update({key: "codex_cli", f"{tier}_think_llm": model, f"{tier}_think_backend_url": None})
    routes = value.get("desktop_role_models") or {}
    if routes:
        value["desktop_role_models"] = {
            role: codex_route(role)
            if (str(spec.get("provider")).strip().lower() in RETIRED_DESKTOP_PROVIDERS
                or (spec.get("provider") == "agy_cli" and spec.get("model") == "gemini-3.8-flash-high"))
            else spec
            for role, spec in routes.items()
        }
    return value


def config():
    value = copy.deepcopy(DEFAULT_CONFIG)
    if CONFIG_FILE.exists():
        value.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
    if not value.get("desktop_role_models"):
        value.pop("desktop_role_models", None)
    value.pop("desktop_council", None)
    value.update(MANAGED)
    if value.get("desktop_vietnam", {}).get("enabled"):
        value["benchmark_map"] = {**value.get("benchmark_map", {}), ".VN": "VNINDEX.VN"}
    return _migrate_desktop_providers(value)


def save_config(value):
    if not isinstance(value, dict):
        raise ValueError("Cấu hình phải là JSON object.")
    unknown = set(value) - (
        set(DEFAULT_CONFIG)
        | {"desktop_role_models", "desktop_usage", "desktop_vietnam", "desktop_budget"}
    )
    if unknown:
        raise ValueError("Không có tham số: " + ", ".join(sorted(unknown)))
    value = {k: v for k, v in value.items() if k not in MANAGED}
    for k, v in value.items():
        original = DEFAULT_CONFIG.get(k, {})
        if original is not None and type(v) is not type(original):
            raise ValueError(f"Sai kiểu dữ liệu: {k}")
    for k in ["max_debate_rounds", "max_risk_discuss_rounds", "max_tool_rounds", "max_recur_limit"]:
        if k in value and value[k] < 1:
            raise ValueError(f"{k} phải lớn hơn 0.")
    routes = value.get("desktop_role_models", {})
    from desktop.model_routing import ROLE_NAMES

    for role, spec in routes.items():
        if (
            role not in ROLE_NAMES
            or not isinstance(spec, dict)
            or set(spec) - {"provider", "model", "backend_url", "effort", "max_tokens"}
        ):
            raise ValueError("Phân công mô hình theo vai trò không hợp lệ.")
        if not all(
            isinstance(spec.get(key), str) and spec[key].strip() for key in ("provider", "model")
        ):
            raise ValueError("Mỗi vai trò cần có provider và model.")
        if spec.get("backend_url") is not None and not isinstance(spec["backend_url"], str):
            raise ValueError("Endpoint của vai trò không hợp lệ.")
    for spec in routes.values():
        if spec.get("effort") not in (None, "low", "medium", "high", "xhigh", "max"):
            raise ValueError("Reasoning effort không hợp lệ.")
        if spec.get("max_tokens") is not None and (
            type(spec["max_tokens"]) is not int or spec["max_tokens"] < 1
        ):
            raise ValueError("max_tokens của role phải là số nguyên dương.")
    for name in ("desktop_usage", "desktop_vietnam"):
        if name in value and any(type(v) is not bool for v in value[name].values()):
            raise ValueError(name + " chỉ nhận cờ boolean.")
    candidate = {**DEFAULT_CONFIG, **value}
    from desktop.budget import validate_config

    value = {key: item for key, item in _migrate_desktop_providers(candidate).items()
             if key in value or item != DEFAULT_CONFIG.get(key)}
    validate_config(candidate)
    if 2 * candidate["max_tool_rounds"] + 2 >= candidate["max_recur_limit"]:
        raise ValueError("max_recur_limit phải lớn hơn 2 × max_tool_rounds + 2.")
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = CONFIG_FILE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(CONFIG_FILE)
    return config()


def report_path(identifier, cfg):
    root = Path(cfg["results_dir"]).resolve()
    path = (root / identifier).resolve()
    if (
        not path.is_relative_to(root)
        or path.name != "complete_report.md"
        or not path.is_file()
        or (path.parent / ".publishing").exists()
    ):
        raise ValueError("Báo cáo không hợp lệ.")
    return path


def report_coverage_review(folder, integration):
    """Recheck an old failed data gate from its own snapshot for display only."""
    from desktop import vietnam

    previous = integration.get("buy_coverage") or {}
    if previous.get("meets_minimum") is not False:
        return None
    policy = previous.get("policy_version", 1)
    if not isinstance(policy, int) or policy >= vietnam.PORTFOLIO_COVERAGE_VERSION:
        return None

    day = (previous.get("insider_window") or {}).get("end")
    ticker = (integration.get("quantitative") or {}).get("ticker")
    if not day or not ticker:
        return None
    snapshot = vietnam.read_saved_quantitative_snapshot(
        folder, folder / "quantitative.json", ticker, day, day,
    )
    if snapshot is None:
        return None
    coverage = vietnam.portfolio_buy_coverage(snapshot)
    if coverage["meets_minimum"]:
        return {"analysis_date": day, "coverage": coverage}
    return None


def history(cfg):
    root = Path(cfg["results_dir"])
    reports = sorted(
        (p for p in root.rglob("complete_report.md") if not (p.parent / ".publishing").exists()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    items = []
    for path in reports[:200]:
        if not path.resolve().is_relative_to(root.resolve()):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        if not text.strip():
            continue

        def field(label, text=text):
            match = re.search(r"^- " + re.escape(label) + r": (.+)$", text, re.M)
            return match.group(1) if match else ""

        title = text.splitlines()[0].removeprefix("# Trading Analysis Report: ")
        items.append(
            {
                "id": str(path.relative_to(root)),
                "ticker": title,
                "date": field("Analysis date"),
                "rating": field("Rating"),
                "modified": path.stat().st_mtime,
                "backtest": "backtest" in path.parts,
            }
        )
    return items


def desktop_symbols(values, asset, cfg):
    from tradingagents.dataflows.symbols import safe_ticker_component

    names = [str(value).strip().upper() for value in values]
    known_vietnam = set()
    local = (
        asset == "stock"
        and cfg
        and cfg.get("desktop_vietnam", {}).get("enabled")
        and any(re.fullmatch(r"[A-Z][A-Z0-9]{2}", name) for name in names)
    )
    if local:
        import requests

        from desktop.vietnam import listed_symbols

        directory_error = "Không xác minh được danh sách niêm yết Việt Nam. Nhập VCB.VN cho mã Việt Nam hoặc US:VCB để chọn thị trường Mỹ."
        try:
            listing = listed_symbols(cfg["data_cache_dir"])
        except (requests.RequestException, OSError, ValueError) as exc:
            raise ValueError(directory_error) from exc
        if not listing:
            raise ValueError(directory_error)
        known_vietnam = {
            row["symbol"] for row in listing
            if row.get("type") == "STOCK" and row.get("board") in {"HSX", "HOSE", "HNX", "UPCOM"}
        }
    resolved = []
    for name in names:
        if name.startswith("US:"):
            name = name[3:]
            if asset != "stock" or not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", name) or name.endswith(".VN"):
                raise ValueError("Mã cổ phiếu Mỹ không hợp lệ.")
        elif name in known_vietnam:
            name += ".VN"
        elif local and re.fullmatch(r"[A-Z][A-Z0-9]{2}", name):
            raise ValueError(
                f"Không tìm thấy {name} trong danh sách cổ phiếu Việt Nam của Vietcap. "
                "Kiểm tra lại ký hiệu hoặc dùng US: trước mã nếu bạn chọn thị trường Mỹ."
            )
        safe_ticker_component(name)
        resolved.append(name)
    return resolved


def inputs(payload, cfg=None):
    from tradingagents.portfolio import PortfolioContext

    ticker = str(payload.get("ticker", "")).strip().upper()
    chosen = payload.get("analysts")
    if chosen is None:
        chosen = ["market", "social", "news", "fundamentals"]
    if not isinstance(chosen, list) or not set(chosen) <= {
        "market",
        "social",
        "news",
        "fundamentals",
    }:
        raise ValueError("Lựa chọn analyst không hợp lệ.")
    chosen = [key for key in ("market", "social", "news", "fundamentals") if key in chosen]
    asset = payload.get("asset_type", "stock")
    if asset not in ("stock", "crypto"):
        raise ValueError("Loại tài sản không hợp lệ.")
    if asset == "crypto" and "fundamentals" in chosen:
        chosen = [x for x in chosen if x != "fundamentals"]
    if not chosen:
        raise ValueError("Cần chọn ít nhất một analyst.")
    book = payload.get("portfolio")
    portfolio = PortfolioContext.model_validate(book) if book is not None else None
    if asset == "stock" and portfolio and (portfolio.currency or "").upper() == "VND":
        positions = portfolio.positions
        ticker, *holdings = desktop_symbols([ticker, *(p.ticker for p in positions)], asset, cfg)
        portfolio = portfolio.model_copy(
            update={
                "positions": [
                    p.model_copy(update={"ticker": name})
                    for p, name in zip(positions, holdings, strict=True)
                ]
            }
        )
    else:
        ticker, = desktop_symbols([ticker], asset, cfg)
    return ticker, chosen, asset, portfolio


def markdown(text):
    from markdown_it import MarkdownIt

    return MarkdownIt("commonmark", {"html": False}).enable("table").render(text)


def role_reports(state, *, include_empty_memory=True):
    found = {}
    for name, key in {
        "Market Analyst": "market_report",
        "Sentiment Analyst": "sentiment_report",
        "News Analyst": "news_report",
        "Fundamentals Analyst": "fundamentals_report",
        "Research Manager": "investment_plan",
        "Trader": "trader_investment_plan",
        "Portfolio Manager": "final_trade_decision",
    }.items():
        if state.get(key):
            found[name] = state[key]
    for state_key, pairs in [
        (
            "investment_debate_state",
            [("Bull Researcher", "bull_history"), ("Bear Researcher", "bear_history")],
        ),
        (
            "risk_debate_state",
            [
                ("Aggressive Analyst", "aggressive_history"),
                ("Conservative Analyst", "conservative_history"),
                ("Neutral Analyst", "neutral_history"),
            ],
        ),
    ]:
        for name, key in pairs:
            if state.get(state_key, {}).get(key):
                found[name] = state[state_key][key]
    if "past_context" in state or "memory_note" in state:
        lessons = state.get("past_context") or ""
        note = state.get("memory_note") or ""
        if lessons or note or include_empty_memory:
            text = "# Memory & Reflection\n\n## Bài học được cung cấp\n\n"
            text += lessons or "Chưa có bài học được cung cấp cho lượt phân tích này."
            if note:
                text += "\n\n## Trạng thái settlement\n\n" + note
            found["Memory Log"] = text
    return found


def callback():
    from langchain_core.callbacks import BaseCallbackHandler

    class Progress(BaseCallbackHandler):
        def __init__(self):
            self.nodes = {}
            self.completed = set()

        def on_chain_start(self, serialized, inputs, **kwargs):
            # langgraph_node metadata propagates into prompts and parsers.
            # Their completion is not completion of the containing role.
            name = kwargs.get("name")
            if name is None and isinstance(serialized, dict):
                name = serialized.get("name")
            if name in ROLES:
                self.nodes[str(kwargs.get("run_id"))] = name
                emit("node", {"name": name, "status": "running"})

        def on_chain_end(self, outputs, **kwargs):
            name = self.nodes.pop(str(kwargs.get("run_id")), None)
            if name:
                self.completed.add(name)
                emit("node", {"name": name, "status": "completed"})

        def on_llm_start(self, serialized, prompts, **kwargs):
            emit("inference", {"status": "running"})

        def on_chat_model_start(self, serialized, messages, **kwargs):
            emit("inference", {"status": "running"})

        def on_tool_start(self, serialized, input_str, **kwargs):
            emit("tool", {"name": (serialized or {}).get("name", "data"), "status": "running"})

        def on_tool_end(self, output, **kwargs):
            emit("tool", {"status": "completed"})

    return Progress()


def native_models(cfg):
    from desktop.native_review import ENGINE_ROOT, SPECIALISTS, ROLE, codex_route

    path = Path(os.environ.get("TRADINGAGENTS_TEAM", ENGINE_ROOT / "config/native-team.json"))
    manager = cfg.get("desktop_role_models", {}).get(ROLE) or codex_route(ROLE)
    models = {ROLE: manager, "TradingAgents Synthesis": {"provider": "codex_cli", "model": manager["model"]}}
    try:
        agents = json.loads(path.read_text())["agents"]
        for key, label in SPECIALISTS.items():
            provider, model = agents[key]["model"].split("/", 1)
            models[label] = {"provider": provider.replace("-", "_"), "model": model}
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        return {}
    return models


def _analysis_request(payload, cfg=None):
    from tradingagents.graph.trading_graph import _validate_trade_date

    options = {
        name: payload.get(name, default)
        for name, default in [("save", True), ("html", True), ("show", False)]
    }
    for name, value in options.items():
        if type(value) is not bool:
            raise ValueError(f"{name} phải là boolean.")
    trade_date = _validate_trade_date(payload.get("date", date.today().isoformat()))
    ticker, chosen, asset, portfolio = inputs(payload, cfg)
    return options, ticker, chosen, asset, portfolio, trade_date


def analyze(payload, cfg):
    from desktop.publication_recovery import identity, request_lock

    request = _analysis_request(payload, cfg)
    options, ticker, chosen, asset, portfolio, day = request
    supplied = str(payload.get("ticker", "")).strip().upper()
    if ticker != supplied and ticker.endswith(".VN"):
        emit("progress", {"message": f"Đã xác minh {supplied} là mã Việt Nam ({ticker})."})
    key = identity(cfg, ticker, day, chosen, asset, portfolio, options)
    with request_lock(cfg, key):
        return _analyze(request, cfg, key)


def _analyze(request, cfg, publication_key):
    from desktop.evidence_checkpoint import EvidenceCheckpoint
    from desktop.publication_recovery import eligible_store, finish, receipt, recover
    from tradingagents.graph.trading_graph import TradingAgentsGraph

    options, ticker, chosen, asset, portfolio, trade_date = request
    recovery_store = eligible_store(cfg, ticker, portfolio, options)
    recovered = recover(recovery_store, publication_key, cfg, ticker, trade_date, TradingAgentsGraph)
    if recovered is not None:
        emit("progress", {"message": "Đã khôi phục báo cáo/đề xuất đã lưu; không gọi model hoặc tạo lệnh mới."})
        return recovered
    publication_value = None
    emit("started", {"ticker": ticker, "date": trade_date, "analysts": chosen})
    handler = callback()
    from desktop.runtime_models import TokenUsage

    usage = TokenUsage()
    callbacks = [handler]
    if (
        cfg.get("desktop_usage", {}).get("enabled")
        or cfg.get("desktop_vietnam", {}).get("enabled")
        or cfg.get("desktop_budget", {}).get("enabled")
    ):
        callbacks.append(usage)
    # The upstream graph retains its config object. VN preparation adds
    # run-specific values there, which must stay out of the request identity.
    graph = TradingAgentsGraph(chosen, config=copy.deepcopy(cfg), callbacks=callbacks)
    from desktop.integration import append_evidence, artifacts, prepare, report_publication
    from desktop.vietnam import is_vietnam, settlement_scope, vendor_scope

    evidence_checkpoint = (
        EvidenceCheckpoint(cfg["data_cache_dir"], publication_key)
        if cfg.get("checkpoint_enabled") and cfg.get("desktop_vietnam", {}).get("enabled")
        and is_vietnam(ticker) else None
    )
    retained = evidence_checkpoint.load(ticker, trade_date) if evidence_checkpoint else None
    quant, runtime, portfolio, paper = prepare(
        graph, ticker, trade_date, portfolio, cfg, callbacks, emit, allow_paper=True,
        retained_evidence=retained,
    )
    used_retained = retained is not None and quant is retained["quant"]
    if used_retained and graph._run_signature(asset, portfolio) != retained["run_signature"]:
        raise ValueError("Bộ dữ liệu đã lưu không khớp cấu hình của checkpoint. Chưa gọi lại model.")
    from tradingagents.agents.rating import run_rating
    from tradingagents.dataflows.config import run_config

    state, published = {}, {}
    memory_finished = False
    with (
        vendor_scope(quant, cfg["data_cache_dir"]),
        settlement_scope(cfg) as settlement_prices,
        run_config(graph.config),
        graph.checkpoint_scope(ticker, trade_date, asset, portfolio) as tid,
    ):
        initial = graph.create_run_state(ticker, trade_date, asset, portfolio)
        args = graph.propagator.get_graph_args(callbacks=callbacks)
        if tid:
            args["config"]["configurable"] = {"thread_id": tid}
            resuming = getattr(graph, "_resuming", False)
            if used_retained and not resuming:
                raise ValueError("Checkpoint của bộ dữ liệu đã lưu không còn. Chưa gọi lại model.")
            if runtime:
                runtime.bind_checkpoint(tid, usage, resuming=resuming)
            if evidence_checkpoint and quant and not used_retained:
                evidence_checkpoint.save(
                    quant, runtime.portfolio_risk, graph.config.get("desktop_paper_context_fingerprint"),
                    graph._run_signature(asset, portfolio),
                )
            if resuming:
                state.update(graph.graph.get_state(args["config"]).values)
        graph_input = graph.checkpoint_input(initial)
        for _messages, chunk in graph.stream_run(graph_input, **args):
            if chunk:
                state.update(chunk)
                # Initial state already has empty memory fields. Those fields
                # alone cannot prove the parallel Memory Log node finished.
                # Research waits for the analysts AND Memory Log, so its real
                # output is also a valid completion signal if callbacks vary.
                research = chunk.get("investment_debate_state") or {}
                memory_finished = memory_finished or (
                    "Memory Log" in handler.completed
                    or bool(chunk.get("past_context") or chunk.get("memory_note"))
                    or bool(research.get("bull_history") or research.get("bear_history"))
                    or bool(
                        chunk.get("investment_plan")
                        or chunk.get("trader_investment_plan")
                        or chunk.get("final_trade_decision")
                    )
                )
                for name, text in role_reports(chunk, include_empty_memory=memory_finished).items():
                    if published.get(name) != text:
                        published[name] = text
                        emit("role_report", {"name": name, "text": text, "html": markdown(text)})
                        emit("node", {"name": name, "status": "completed"})
        # The stream ended successfully: publish even an explicitly empty
        # memory report if an upstream callback omitted its node label.
        memory = role_reports(state).get("Memory Log")
        if memory and published.get("Memory Log") != memory:
            emit("role_report", {"name": "Memory Log", "text": memory, "html": markdown(memory)})
            emit("node", {"name": "Memory Log", "status": "completed"})
    rating = run_rating(state)
    path = None
    extra = {}
    if options["save"]:
        base = graph.default_report_path(ticker)
        for suffix in range(10000):
            target = base if suffix == 0 else base.with_name(base.name + f"_{suffix}")
            try:
                target.mkdir(parents=True, exist_ok=False)
                break
            except FileExistsError:
                continue
        else:
            raise RuntimeError("Không tạo được thư mục báo cáo mới.")
        with report_publication(target, paper) as publication:
            path = graph.save_reports(state, ticker, target, html=options["html"])
            from desktop.report_runtime import enrich_report

            enrich_report(path, ticker, state, graph.run_settings(), cfg, html=options["html"])
            if runtime:
                extra = artifacts(
                    path.parent,
                    quant,
                    runtime,
                    usage,
                    publication,
                    str(path.relative_to(Path(cfg["results_dir"]))),
                )
                append_evidence(path, ticker, state, graph.run_settings(), extra, html=options["html"])
            memory = role_reports(state).get("Memory Log")
            if memory:
                folder = path.parent / "6_memory"
                if not folder.resolve().is_relative_to(path.parent.resolve()):
                    raise ValueError("Thư mục báo cáo Memory không hợp lệ.")
                folder.mkdir(exist_ok=True)
                # Atomic replacement also avoids following a pre-existing file symlink.
                temporary = folder / "memory.md.tmp"
                if temporary.is_symlink():
                    raise ValueError("File báo cáo Memory không hợp lệ.")
                temporary.write_text(memory, encoding="utf-8")
                temporary.replace(folder / "memory.md")
            if recovery_store is not None and publication is not None:
                completed = {
                    "ticker": ticker, "date": trade_date, "rating": rating, **options,
                    "report_id": str(path.relative_to(Path(cfg["results_dir"]))), **extra,
                    "settlement_price_evidence": settlement_prices or [],
                }
                publication_value = receipt(
                    target, cfg, ticker, trade_date, graph._run_signature(asset, portfolio),
                    graph.run_settings(), state, completed, runtime,
                )
                publication.receipt(publication_key, publication_value)
    if runtime and not options["save"]:
        import tempfile

        with tempfile.TemporaryDirectory(
            dir=cfg["data_cache_dir"], prefix="evidence-preview-"
        ) as transient:
            extra = artifacts(Path(transient), quant, runtime, usage, None, "unsaved")
    # Roles in the final persisted state are stronger completion evidence than
    # callback labels, which can vary between LangGraph versions.
    keys = {
        "Market Analyst": "market_report",
        "Sentiment Analyst": "sentiment_report",
        "News Analyst": "news_report",
        "Fundamentals Analyst": "fundamentals_report",
        "Research Manager": "investment_plan",
        "Trader": "trader_investment_plan",
        "Portfolio Manager": "final_trade_decision",
    }
    for name, key in keys.items():
        if state.get(key):
            emit("node", {"name": name, "status": "completed"})
    for state_key, pairs in [
        (
            "investment_debate_state",
            [("Bull Researcher", "bull_history"), ("Bear Researcher", "bear_history")],
        ),
        (
            "risk_debate_state",
            [
                ("Aggressive Analyst", "aggressive_history"),
                ("Conservative Analyst", "conservative_history"),
                ("Neutral Analyst", "neutral_history"),
            ],
        ),
    ]:
        for name, key in pairs:
            if state.get(state_key, {}).get(key):
                emit("node", {"name": name, "status": "completed"})
    result = {
        "ticker": ticker,
        "date": trade_date,
        "rating": rating,
        **options,
        "report_id": str(path.relative_to(Path(cfg["results_dir"]))) if path else None,
    }
    if options["show"] and not options["save"]:
        from desktop.report_runtime import transient_report

        result["preview"] = transient_report(ticker, state, graph.run_settings(), cfg, markdown)
    result.update(extra)
    result["settlement_price_evidence"] = settlement_prices or []
    graph.record_decision(ticker, trade_date, state)
    graph.clear_checkpoint_on_success(ticker, trade_date, asset, portfolio)
    if runtime and runtime._checkpoint:
        runtime._checkpoint.clear()
    if evidence_checkpoint:
        evidence_checkpoint.clear()
    if publication_value is not None:
        finish(recovery_store, publication_key, publication_value, cfg)
    return result


def dispatch(action, payload):
    cfg = config()
    if action.startswith("paper_"):
        if not cfg.get("desktop_vietnam", {}).get("paper_enabled"):
            if action == "paper_tick":
                return {"pending": False, "matching_error": None}
            raise ValueError("Tài khoản tiền ảo chưa bật trong cấu hình.")
        from desktop.practice import PracticeStore as Store
        from desktop.vietnam import load

        store = Store(cfg["data_cache_dir"])
        if action in ("paper_market", "paper_tick"):
            from datetime import datetime
            from zoneinfo import ZoneInfo

            from desktop.market_board import board

            book = store.snapshot()
            approved = [order for order in book["orders"] if order["status"] == "APPROVED"]
            if action == "paper_tick" and not approved:
                return {"pending": False, "matching_error": None}
            names = {order["ticker"] for order in approved}
            ticker = None
            market = None
            if action == "paper_market":
                ticker = str(payload.get("ticker", "HPG.VN")).upper()
                interval = payload.get("interval", "1m")
                market = board(ticker, interval, cfg["data_cache_dir"])
                names.update(book["positions"])
                names.add(ticker)
            boards = {}
            for name in sorted(names):
                try:
                    boards[name] = (
                        market if name == ticker and interval == "1m"
                        else board(name, "1m", cfg["data_cache_dir"])
                    )
                except (OSError, ValueError, RuntimeError):
                    if name == ticker:
                        raise
                    boards[name] = {"status": "unavailable"}
            odd_names = {order["ticker"] for order in approved if order.get("lot") == "odd"}
            odd_quotes = {}
            tz = ZoneInfo("Asia/Ho_Chi_Minh")
            if odd_names:
                from desktop.odd_lot_quotes import observe

                today = datetime.now(tz).date().isoformat()
                odd_quotes = {name: observe(name, today, sample_seconds=3) for name in sorted(odd_names)}
            matching_error = None
            try:
                result = store.sync(boards, now=datetime.now(tz), odd_quotes=odd_quotes)
            except ValueError as exc:
                matching_error = str(exc)
                result = store.snapshot()
            pending = any(order["status"] == "APPROVED" for order in result["orders"])
            if action == "paper_tick":
                return {"pending": pending, "matching_error": matching_error}
            return {
                "market": market,
                "matching_error": matching_error,
                "account": result,
                "pending": pending,
                "engine": "Backtrader / BackBroker",
                "initial_cash": 3_000_000,
                "mode": "local_paper_with_real_market_prices",
            }
        if action == "paper_snapshot":
            return store.snapshot()
        if action == "paper_preview":
            preview = store.preview(payload.get("id", ""))
            if preview["publication_pending"]:
                raise ValueError("Báo cáo đang chờ phục hồi; hoàn tất phục hồi trước khi duyệt lệnh.")
            return preview
        if action == "paper_approve":
            return store.approve(
                payload.get("id", ""), payload.get("preview_hash", ""), payload.get("approval")
            )
        if action == "paper_reject":
            return store.reject(payload.get("id", ""))
        if action == "paper_advance":
            target = payload.get("date", date.today().isoformat())
            if date.fromisoformat(target) > date.today():
                raise ValueError("Không tiến replay vào tương lai.")
            book = store.snapshot()
            names = {o["ticker"] for o in book["orders"] if o["status"] == "APPROVED"}
            names.add(str(payload.get("ticker", "FPT.VN")).upper())
            frames = {
                t: load(t, target, cfg["data_cache_dir"], refresh=True, prices_only=True)["prices"]
                for t in sorted(names)
            }
            return store.advance(target, frames)
        raise ValueError("Thao tác tiền ảo không hợp lệ.")
    if action in ("api_key_status", "save_api_key", "remove_api_key"):
        from desktop import credentials

        provider = payload.get("provider", "deepseek")
        if action == "save_api_key":
            return credentials.save(provider, payload.get("key"))
        if action == "remove_api_key":
            return credentials.remove(provider)
        return credentials.status(provider)
    if action == "test_provider":
        from tradingagents.llm_clients import create_llm_client

        provider = payload.get("provider")
        if provider not in ("deepseek", "codex_cli", "chatgpt", "agy_cli"):
            raise ValueError("Chọn một nhà cung cấp đã hỗ trợ.")
        try:
            controls = {"max_retries": 0, "max_tokens": 256} if provider == "deepseek" else {}
            model = create_llm_client(
                provider, payload.get("model") or "default", **controls
            ).get_llm()
            model.invoke("Reply with OK. Do not use any tools.")
        except Exception as exc:
            raise RuntimeError(
                f"Chưa kết nối được {provider} ({type(exc).__name__}). Kiểm tra đăng nhập, khóa và hạn mức."
            ) from None
        return {"provider": provider, "connected": True}
    if action.startswith("subscription_"):
        from desktop import subscription

        if action == "subscription_status":
            return subscription.status()
        if action == "subscription_login":
            return subscription.login(emit)
        if action == "subscription_redirect":
            return subscription.submit_redirect(
                payload.get("attempt_id", ""), payload.get("url", "")
            )
        if action == "subscription_logout":
            return subscription.logout()
        if action == "subscription_models":
            return subscription.list_models()
        raise ValueError("Thao tác Subscription không hợp lệ.")
    if action == "meta":
        from desktop.publication_recovery import resume_pending
        from tradingagents.graph.trading_graph import TradingAgentsGraph

        recovery_status = resume_pending(cfg, TradingAgentsGraph)
        if recovery_status["failed"]:
            emit("warning", {"message": "Có báo cáo/đề xuất chưa phục hồi được; giữ biên nhận và chặn duyệt lệnh liên quan để kiểm tra."})
        import tradingagents
        from desktop.profiles import BALANCED_BUDGET, balanced_routes, trio_routes
        from tradingagents.llm_clients.model_catalog import MODEL_OPTIONS

        return {
            "version": tradingagents.__version__,
            "config": cfg,
            "roles": ROLES,
            "native_models": native_models(cfg),
            "routing_presets": {
                "balanced_three": {
                    "routes": trio_routes(),
                    "budget": {**BALANCED_BUDGET, "deepseek_max_requests": 12},
                },
                "balanced_two": {
                    "routes": balanced_routes(role_names=ROLES),
                    "budget": BALANCED_BUDGET,
                },
            },
            "providers": sorted((set(MODEL_OPTIONS) | {"codex_cli"}) - RETIRED_DESKTOP_PROVIDERS),
            "models": {
                name: MODEL_OPTIONS.get(name, {})
                for name in ("deepseek", "codex_cli", "chatgpt", "agy_cli")
            },
            "today": date.today().isoformat(),
            "history": history(cfg),
            "publication_recovery": recovery_status,
        }
    if action == "save_config":
        return save_config(payload.get("config"))
    if action == "doctor":
        from tradingagents.diagnostics import diagnose

        result = diagnose(cfg)
        if cfg.get("desktop_role_models"):
            from desktop.model_routing import apply_role_models
            from tradingagents.graph.trading_graph import TradingAgentsGraph

            apply_role_models(TradingAgentsGraph(config=cfg), cfg["desktop_role_models"])
            result["role_models"] = {
                role: {k: spec[k] for k in ("provider", "model")}
                for role, spec in cfg["desktop_role_models"].items()
            }
        return result
    if action == "clear_checkpoints":
        from desktop.evidence_checkpoint import clear_all as clear_evidence_checkpoints
        from tradingagents.graph.checkpointer import clear_all_checkpoints

        cleared = clear_all_checkpoints(cfg["data_cache_dir"])
        clear_evidence_checkpoints(cfg["data_cache_dir"])
        return {"cleared": cleared}
    if action == "history":
        return history(cfg)
    if action == "report":
        path = report_path(payload.get("id", ""), cfg)
        html = path.with_suffix(".html")
        if html.exists() and not html.resolve().is_relative_to(path.parent.resolve()):
            raise ValueError("HTML report escapes its report directory.")
        sections = []
        for part in sorted(path.parent.glob("*/*.md")):
            if part.resolve().is_relative_to(path.parent.resolve()):
                sections.append(
                    {
                        "name": part.stem,
                        "group": part.parent.name,
                        "text": part.read_text(encoding="utf-8"),
                        "html": markdown(part.read_text(encoding="utf-8")),
                    }
                )
        from desktop.backtest_evaluation import section as evaluation_section

        evaluation = evaluation_section(path, cfg)
        if evaluation:
            sections.append({**evaluation, "html": markdown(evaluation["text"])})
        metadata = path.parent / "execution.json"
        execution = (
            json.loads(metadata.read_text(encoding="utf-8"))
            if metadata.is_file() and not metadata.is_symlink()
            else {}
        )
        integration_path = path.parent / "integration.json"
        integration = (
            json.loads(integration_path.read_text(encoding="utf-8"))
            if integration_path.is_file() and not integration_path.is_symlink()
            else {}
        )
        if research := integration.get("native_research"):
            from desktop.native_review import SPECIALISTS

            for role, label in SPECIALISTS.items():
                row = research.get("reports", {}).get(role, {})
                if text := row.get("report"):
                    if row.get("finish") == "length":
                        text = "> Báo cáo bị cắt ở giới hạn token. Kết luận có thể chưa đầy đủ.\n\n" + text
                    sections.append({
                        "name": label, "group": "TradingAgents v1.0.3",
                        "text": text, "html": markdown(text),
                    })
        review = report_coverage_review(path.parent, integration)
        if review:
            integration["buy_coverage_review"] = review
        return {
            "markdown": path.read_text(encoding="utf-8"),
            "rendered": markdown(path.read_text(encoding="utf-8")),
            "html": html.read_text(encoding="utf-8") if html.exists() else "",
            "sections": sections,
            "path": str(html if html.exists() else path),
            "execution": execution,
            "integration": integration,
        }
    if action == "memory":
        from tradingagents.memory import TradingMemoryLog

        return {"entries": TradingMemoryLog(cfg).load_entries()}
    if action == "analyze":
        engine = payload.get("analysis_engine", os.environ.get("TRADINGAGENTS_ANALYSIS_ENGINE", "classic"))
        if engine == "classic":
            return analyze(payload, cfg)
        if engine not in ("native", "auto"):
            raise ValueError("Luồng phân tích không hợp lệ.")
    if action in {"analyze", "native_analyze"}:
        from desktop.native_review import analyze as native_analyze

        options, ticker, _, asset, portfolio, day = _analysis_request(payload, cfg)
        if action == "analyze" and engine == "auto" and not (
            asset == "stock" and ticker.endswith(".VN") and cfg.get("desktop_vietnam", {}).get("enabled")
            and portfolio is None and options["save"]
        ):
            return analyze(payload, cfg)
        if asset != "stock" or portfolio is not None or not options["save"]:
            raise ValueError("Native review requires a saved equity report and uses the local paper account.")
        result = native_analyze(ticker, day, cfg, html=options["html"], emit=emit)
        if options["show"]:
            result["show"] = True
        return result
    if action == "backtest":
        from tradingagents.backtest import iter_grid, run_backtest, summarize

        names = [x.strip().upper() for x in str(payload.get("tickers", "")).split(",") if x.strip()]
        if not names:
            raise ValueError("Cần nhập mã cổ phiếu.")
        _, chosen, asset, portfolio = inputs({**payload, "ticker": names[0]}, cfg)
        names = list(dict.fromkeys(desktop_symbols(names, asset, cfg)))
        dates = iter_grid(payload["start"], payload["end"], int(payload.get("every", 7)))

        def progress(done, total, ticker, day):
            emit("cell", {"done": done, "total": total, "ticker": ticker, "date": day})

        from desktop.integration import backtest_scope

        with backtest_scope(cfg, emit):
            result = run_backtest(
                names,
                dates,
                cfg,
                asset_type=asset,
                portfolio=portfolio,
                selected_analysts=chosen,
                run_id=payload.get("run_id") or None,
                progress=progress,
            )
        return {
            "run_id": result.run_id,
            "cells_run": result.cells_run,
            "skipped": result.skipped,
            "failures": [(ticker, day, clean_error(reason)) for ticker, day, reason in result.failures],
            "settlement_failures": [(ticker, clean_error(reason)) for ticker, reason in result.settlement_failures],
            "summary": asdict(summarize(result)),
        }
    if action == "settle":
        from tradingagents.graph.trading_graph import TradingAgentsGraph

        all_tickers = payload.get("all", False)
        if type(all_tickers) is not bool:
            raise ValueError("all phải là boolean.")
        ticker = None if all_tickers else inputs(payload, cfg)[0]
        handler = callback()
        graph = TradingAgentsGraph(config=cfg, callbacks=[handler])
        from desktop.model_routing import apply_role_models
        from desktop.runtime_models import Runtime

        runtime = (
            Runtime(cfg, preflight=True) if cfg.get("desktop_budget", {}).get("enabled") else None
        )
        apply_role_models(graph, cfg.get("desktop_role_models", {}), [handler], runtime=runtime)
        from desktop.vietnam import settlement_scope

        with settlement_scope(cfg) as settlement_prices:
            result = graph.settle_all_pending() if all_tickers else graph.settle_pending(ticker)
        payload = asdict(result)
        payload["settlement_price_evidence"] = settlement_prices or []
        payload["failed"] = [(ticker, day, clean_error(reason)) for ticker, day, reason in result.failed]
        return payload
    raise ValueError("Thao tác không được hỗ trợ.")


def main():
    load_environment()
    logging.getLogger().addHandler(Warnings())
    try:
        request = json.loads(sys.stdin.read())
        result = dispatch(request["action"], request.get("payload") or {})
        emit("result", result)
    except Exception as exc:
        emit("error", {"type": type(exc).__name__, "message": clean_error(exc)})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
