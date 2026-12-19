"""Review a native TradingAgents team run with the existing paper approval workflow."""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import ConfigDict, Field, model_validator

from desktop import vietnam
from desktop.account_metrics import evidence as account_evidence
from desktop.model_routing import RoleModel
from desktop.odd_lot_quotes import valid_for
from desktop.paper import remaining_position_notional
from desktop.profiles import codex_route
from desktop.runtime_models import ExecutablePortfolioDecision, ExecutionIntent, Runtime, TokenUsage
from tradingagents.agents.context import build_instrument_context
from tradingagents.agents.managers.portfolio_manager import portfolio_manager_prompt
from tradingagents.agents.schemas import PortfolioDecision, render_pm_decision
from tradingagents.dataflows.config import run_config

SPECIALISTS = {
    "equity": "Equity Research",
    "macro": "Macro Strategy",
    "quant": "Quant Research",
    "risk": "Risk",
}
PUBLIC_FIELDS = (
    "ticker",
    "company_name",
    "exchange",
    "currency",
    "analysis_date",
    "provider",
    "fingerprint",
    "prices",
    "benchmark",
    "price_basis",
    "statements",
    "filings_catalog",
    "stock_actions",
    "relative_valuation",
    "issuer_outlook",
    "bank_screen",
    "sources",
    "metrics",
    "company_profile",
    "insider_dealings",
    "share_registry",
    "news",
    "news_coverage",
    "market_news",
    "domestic_macro",
)
MAX_EVENTS_BYTES = 16 * 1024 * 1024
ROLE = "Portfolio Manager"
ENGINE_ROOT = Path(__file__).resolve().parents[1]


class NativeTradeSignal(PortfolioDecision):
    """An explicit portfolio action whose quantity is calculated locally."""

    model_config = ConfigDict(allow_inf_nan=False)
    action: Literal["Buy", "Sell", "Hold"] = Field(
        description="Direction of a candidate virtual trade. Decide separately from the research rating.",
    )
    allocation_fraction: float = Field(
        ge=0,
        le=1,
        description="For Buy, fraction of affordable cash and position capacity; for Sell, fraction of settled shares. Hold=0.",
    )
    limit_price: float | None = Field(
        ge=1, description="A limit in VND per share, using the venue price grid. Null for Hold."
    )
    execution_rationale: str
    data_gaps: list[str]

    @model_validator(mode="after")
    def consistent(self):
        if self.action == "Hold":
            if self.allocation_fraction or self.limit_price is not None:
                raise ValueError("Hold requires a zero allocation and null limit.")
        elif not self.allocation_fraction or self.limit_price is None:
            raise ValueError("Buy/Sell requires a positive allocation and limit.")
        return self


def read_research(lines, question):
    """Read exactly one completed native turn, rejecting gaps and capped research."""
    session = turn = main = completed = final_report = None
    previous = -1
    runs, reports, finishes, failures = {}, {}, {}, {}
    for line in lines:
        envelope = json.loads(line)
        seq = envelope["seq"]
        if envelope["v"] != 1 or type(seq) is not int or seq <= previous:
            raise ValueError("Native event sequence is invalid.")
        previous = seq
        session = session or envelope["session"]
        if not session or envelope["session"] != session:
            raise ValueError("Native output mixed different sessions.")
        event = envelope["event"]
        kind, identity = event["type"], envelope.get("run")
        if kind == "turn.started":
            if turn is not None or event["question"] != question:
                raise ValueError("Native output does not match the analysis request.")
            turn = envelope.get("turn")
        if envelope.get("turn") != turn and kind not in {"session.started", "session.resumed"}:
            raise ValueError("Native output mixed different questions.")
        if kind == "agent.started":
            name = event["agent"]
            if name == "main":
                main = identity
            elif name in SPECIALISTS and main and envelope.get("parent") == main:
                runs[identity] = {
                    "role": name,
                    "provider": event.get("provider"),
                    "model": event.get("model"),
                }
        elif kind == "model.step.completed" and (identity == main or identity in runs):
            finishes[identity] = event["finish"]
        elif kind == "agent.failed" and identity in runs:
            cause = (event.get("error") or {}).get("kind")
            failures[runs[identity]["role"]] = {
                "context": "vượt giới hạn ngữ cảnh", "provider": "lỗi nhà cung cấp",
                "timeout": "hết thời gian", "aborted": "đã dừng",
            }.get(cause, "lỗi khi phân tích")
        elif kind == "agent.completed" and identity in runs:
            report = event["report"].strip()
            if report:
                reports[runs[identity]["role"]] = {
                    **runs[identity], "report": report, "finish": finishes.get(identity),
                }
        elif kind == "agent.completed" and identity == main:
            final_report = event["report"].strip()
        elif kind == "turn.completed":
            if completed is not None:
                raise ValueError("Native output has multiple completion events.")
            completed = event
        elif kind in {"turn.failed", "turn.cancelled"}:
            raise ValueError("Native research did not complete.")
    missing = SPECIALISTS.keys() - reports.keys()
    if missing:
        details = [
            f"{role} ({failures[role]})" if role in failures else role for role in sorted(missing)
        ]
        raise ValueError("Native research is missing completed reports for " + ", ".join(details) + ".")
    if not turn or not completed or not final_report or completed["answer"].strip() != final_report:
        raise ValueError("Native synthesis did not complete.")
    if not completed.get("sources") or completed.get("missingCitations"):
        raise ValueError("Native synthesis must cite available evidence.")
    return {
        "session": session,
        "turn": turn,
        "reports": reports,
        "answer": final_report,
        "synthesis_finish": finishes.get(main),
        "sources": completed["sources"],
        "usage": completed["usage"],
    }


def run_native(quant, binary, profile, *, model, filing_cache=None):
    binary, profile = Path(binary), Path(profile)
    if (
        not binary.is_absolute()
        or not binary.is_file()
        or not profile.is_absolute()
        or not profile.is_file()
    ):
        raise ValueError("Set absolute paths for the native executable and team profile.")
    ticker, day = quant["ticker"], quant["analysis_date"]
    question = (
        f"Research {ticker} from the Vietnamese snapshot dated {day}. Collect its quote, statements, "
        "issuer disclosures, news and macro evidence using the available tools. For context, read news with "
        "the issuer symbol and read the market sample separately with no symbol. Attribute market RSS excerpts "
        "to their publisher and pass relevant evidence IDs to Macro. If filings and corporate_actions "
        "are provided, cite indexed issuer pages and verify material ex-dates against the latest quote before "
        "assessing technicals and risk. Distinguish record dates from ex-dates. Use the available "
        "Vietnam macro series by their IDs (for example, vn.cpi_yoy, vn.real_gdp_yoy and vn.iip_yoy). "
        "For banks, use vn.credit_ytd, vn.credit_yoy and vn.new_deposit_rate if present. The deposit rate "
        "measures new transactions and cannot stand in for the SBV policy rate. "
        f"Delegate once each to equity, macro, quant and risk. Use {ticker} for the issuer and VNINDEX.VN "
        "for the benchmark. Have the specialists read the supplied evidence before asking for more. "
        "Batch the four independent delegations once the shared evidence is ready. "
        "Send Macro only relevant dated series and a short market summary, never full price histories. "
        "Give Macro dated CPI, GDP, credit and deposit observations with IDs. Require it to flag stale "
        "values and separate observation dates from publication dates. Ask Quant to check share basis. "
        "Keep each brief short and pass only "
        "the relevant evidence IDs instead of copying entire tables. Ask for a concise report with "
        "citations, one main conclusion and material limitations. Wait for all four completed reports. "
        "Synthesize in Vietnamese with citations and identify gaps. This is public research for a "
        "separate Portfolio Manager step. Do not propose or place an order."
    )
    if ticker == "BID.VN" and any(
        filing.get("accession") == "bidv-2026-q3-consolidated"
        for filing in (quant.get("filings_catalog") or {}).get("filings", ())
    ):
        question += (
            " Read both pages of customer_loans and cash_flow with filing_section continuations. "
            "Give Equity and Risk the page 22 sector evidence. Use the reconciled industry totals "
            "before OCR, and distinguish sector mix from individual borrower concentration."
        )
    if ticker == "BID.VN":
        from desktop.stock_actions import issuer_summary

        if summary := issuer_summary(quant.get("stock_actions")):
            question += (
                " Pass this verified issuer disclosure to Quant, Equity and Risk. Cite the linked page. "
                "Keep issuer-based multiples separate from registered balances. " + summary
            )
    peers = quant.get("relative_valuation") or {}
    if peers.get("target") and peers.get("peers"):
        from desktop.relative_valuation import report as peer_report

        names = ", ".join(row["ticker"] + ".VN" for row in peers["peers"])
        question += (
            (f" Use comps for {ticker} with {names}. " if peers.get("status") == "available" else "")
            + " Pass this same-session peer sample to Equity. Use only supported multiples. "
            "Treat any issuer-based ratios as research-only. " + peer_report(peers)
        )
    if any(row.get("issuer_detail") for row in quant.get("news", ())):
        question += (
            " Read the matched BIDV disclosures via article for the IDs returned by issuer news. "
            "Treat the filing and SSC acknowledgment as one distribution. Distinguish BIDC asset "
            "transfers from insider trades. Separate the document date from the feed date."
        )
    if ticker == "BID.VN" and quant.get("issuer_outlook"):
        question += (
            " Use estimates if available. Send Equity the dated broker sample and scheduled release. "
            "Never treat the sample as consensus or compare unadjusted pre-dividend targets to the close."
        )
    screen = quant.get("bank_screen") or {}
    if screen.get("members") and screen.get("latest_fiscal_year"):
        question += (
            f" Use screen for financials, Pretax Profit, fiscal year {screen['latest_fiscal_year']}, "
            "top 19. Send the company's position and coverage to Equity as a historical comparison "
            "within the VNFIN SELECT bank sample only."
        )
    engine_python = ENGINE_ROOT / ".venv/bin/python"
    inherited = ("PATH", "HOME", "CODEX_HOME", "TMPDIR", "LANG", "LC_ALL", "DEEPSEEK_API_KEY")
    with TemporaryDirectory(prefix="tradingagents-native-review-") as directory:
        folder = Path(directory)
        archive = folder / "quantitative.json"
        snapshot = {key: quant[key] for key in PUBLIC_FIELDS if key in quant}
        if (quant.get("valuation_reconciliation") or {}).get("post_rights_basis_verified") is True:
            snapshot["post_rights_basis_verified"] = True
        if filing_cache is not None and (snapshot.get("filings_catalog") or {}).get("filings"):
            from desktop.issuer_filings import archived_excerpts

            snapshot["filing_excerpts"] = archived_excerpts(snapshot["filings_catalog"], filing_cache)
        archive.write_text(json.dumps(snapshot), encoding="utf-8")
        home = folder / "native"
        home.mkdir(mode=0o700)
        (home / "config.json").write_text(
            json.dumps({"providers": {
                "codex-cli": {"contextWindow": 131072},
                "agy-cli": {"contextWindow": 65536},
            }})
        )
        env = {key: os.environ[key] for key in inherited if key in os.environ}
        env.update(
            TRADINGAGENTS_HOME=str(home),
            TRADINGAGENTS_VN_SNAPSHOT=str(archive),
            TRADINGAGENTS_TEAM=str(profile),
            TRADINGAGENTS_CODEX_PYTHON=str(engine_python)
            if engine_python.is_file()
            else sys.executable,
            TRADINGAGENTS_CODEX_WORKER=str(ENGINE_ROOT / "desktop/native_codex.py"),
            TRADINGAGENTS_SYNC="off",
            TRADINGAGENTS_NO_UPDATE_CHECK="1",
        )
        with (folder / "events.jsonl").open("w+", encoding="utf-8") as log:
            result = subprocess.run(
                [
                    str(binary),
                    "--model",
                    "codex-cli/" + model,
                    "--reasoning",
                    "high",
                    "-p",
                    question,
                    "--json",
                ],
                env=env,
                cwd=folder,
                stdout=log,
                stderr=subprocess.DEVNULL,
                timeout=900,
            )
            if result.returncode or os.fstat(log.fileno()).st_size > MAX_EVENTS_BYTES:
                raise ValueError("Native research failed or its event log exceeded the limit.")
            log.seek(0)
            return read_research(log, question)


def signal_summary(signal, execution):
    """Keep the model direction visible when the local account cannot act."""
    return (
        f"**Tín hiệu nghiên cứu** · {signal.action}\n\n"
        f"**Ý định giao dịch ảo** · {execution.action} · {execution.quantity} cổ phiếu. "
        "Mọi đề xuất cần được duyệt riêng trước khi thực hiện.\n\n"
        f"{execution.rationale}\n\n"
    )


def execution_intent(signal, quant, book):
    """Translate the explicit action into a feasible local quantity without sharing the book."""
    side, price, fraction = signal.action, signal.limit_price, signal.allocation_fraction
    reason, gaps = signal.execution_rationale, list(signal.data_gaps)
    if not book or side == "Hold":
        if not book and side != "Hold":
            reason = "Lượt phân tích không dùng tài khoản tiền ảo."
        return ExecutionIntent(action="Hold", quantity=0, rationale=reason, data_gaps=gaps)
    if side == "Buy":
        capacity = min(
            book["available_cash"] / (price * (1 + book["commission"])),
            remaining_position_notional(book, quant["ticker"]) / price,
        )
    else:
        capacity = book["positions"].get(quant["ticker"], {}).get("available_quantity", 0)
    shares = max(0, math.floor(capacity * fraction))
    quantity = shares // 100 * 100
    if (
        not quantity
        and shares
        and quant["exchange"] == "HOSE"
        and book.get("odd_lot_enabled")
        and valid_for(book.get("odd_lot_quote"), quant["ticker"], quant["analysis_date"])
    ):
        quantity = min(shares, 99)
    if not quantity:
        return ExecutionIntent(
            action="Hold",
            quantity=0,
            rationale="Khối lượng khả dụng chưa đủ một lô chuẩn hoặc chưa có báo giá lô lẻ hợp lệ.",
            data_gaps=gaps,
        )
    return ExecutionIntent(
        action=side, quantity=quantity, limit_price=price, rationale=reason, data_gaps=gaps
    )


def review(quant, research, cfg, *, model, spec, book=None, emit=None):
    """Use the canonical desktop evidence and the upstream manager's prompt."""
    reports = research["reports"]
    incomplete = {
        SPECIALISTS[key]: "output_token_limit"
        for key, row in reports.items() if row.get("finish") == "length"
    }
    if research.get("synthesis_finish") == "length":
        incomplete["TradingAgents Synthesis"] = "output_token_limit"
    supplied = {
        "research_synthesis": research["answer"],
        "research_sources": research["sources"],
        "incomplete_reports": incomplete,
        **{SPECIALISTS[key]: value["report"] for key, value in reports.items()},
    }
    instrument = build_instrument_context(
        quant["ticker"],
        "stock",
        {"company_name": quant["company_name"], "exchange": quant["exchange"]},
        quant["analysis_date"],
    )
    state = {
        "company_of_interest": quant["ticker"],
        "trade_date": quant["analysis_date"],
        "instrument_context": instrument,
        "portfolio_context": "",
        "investment_plan": "Public research from the native TradingAgents main agent and four specialists.",
        "trader_investment_plan": "Evaluate the market setup from Quant and sizing conditions from Risk.",
        "risk_debate_state": {"history": json.dumps(supplied, ensure_ascii=False)},
    }
    runtime = Runtime(cfg, quant=quant, emit=emit, include_sizing=False)
    runtime.incomplete_roles.update(incomplete)
    router = RoleModel(model, {}, forced_role=ROLE, runtime=runtime, specs={ROLE: spec})
    with run_config(cfg):
        signal = router.with_structured_output(NativeTradeSignal).invoke(
            portfolio_manager_prompt(state)
            + "\nTreat the JSON reports as research evidence. Choose a separate paper-trade direction, "
            "allocation fraction and a VND limit. The position and cash are checked locally. "
            "Do not assume any holdings or account balance. If incomplete_reports identifies an output cut "
            "off by its token limit, use only the evidence that is present and disclose the gap. "
            "Treat a trade direction based on this research as provisional.",
        )
    signal = NativeTradeSignal.model_validate(signal)
    decision = ExecutablePortfolioDecision(
        **signal.model_dump(include=set(PortfolioDecision.model_fields)),
        execution=execution_intent(signal, quant, book),
    )
    runtime.account_metrics = account_evidence(quant, book)
    runtime.decision = decision.model_dump(mode="json")
    state["final_trade_decision"] = signal_summary(signal, decision.execution) + render_pm_decision(decision)
    state["final_rating"] = decision.rating.value
    return state, signal, runtime


def publish(
    folder, quant, research, cfg, *, model, spec, usage, store, report_id, html=True, emit=None
):
    from desktop.integration import append_evidence, artifacts, report_publication
    from desktop.report_runtime import provenance_markdown
    from tradingagents.reporting import write_report_tree

    book = store.snapshot() if store else None
    if book is not None and quant["exchange"] == "HOSE":
        from desktop.odd_lot_quotes import observe

        book["odd_lot_quote"] = observe(quant["ticker"], quant["analysis_date"], sample_seconds=2)
    state, signal, runtime = review(
        quant, research, cfg, model=model, spec=spec, book=book, emit=emit
    )
    state["investment_plan"] = (
        "Tổng hợp từ điều phối nhóm TradingAgents v1.0.3.\n\n" + research["answer"]
    )
    state.pop("trader_investment_plan")
    details = {
        "mode": "native_review",
        "models": {
            **{
                SPECIALISTS[key]: {"provider": row["provider"], "requested_model": row["model"]}
                for key, row in research["reports"].items()
            },
            "TradingAgents Synthesis": {"provider": "codex_cli", "requested_model": spec["model"]},
            ROLE: {
                "provider": spec["provider"],
                "requested_model": spec["model"],
                "requested_effort": spec.get("effort", "provider default"),
            },
        },
        "cli_api_controls_not_forwarded": [],
        "cli_concurrency_limits": {},
    }
    with report_publication(folder, store) as writer:
        path = write_report_tree(state, quant["ticker"], folder, html=html)
        vietnam.write_json(folder / "execution.json", details)
        with path.open("a", encoding="utf-8") as output:
            output.write("\n\n" + provenance_markdown(details))
        result = artifacts(folder, quant, runtime, usage, writer, report_id)
        result["native_research"] = research
        result["native_signal"] = signal.model_dump(mode="json")
        vietnam.write_json(folder / "integration.json", result)
        append_evidence(path, quant["ticker"], state, {}, result, html=html)
    return {"rating": state["final_rating"], **result}


def analyze(ticker, day, cfg, *, html=True, emit):
    from datetime import datetime

    from desktop.integration import _collect_quantitative
    from desktop.practice import PracticeStore
    from tradingagents.llm_clients import create_llm_client

    if not vietnam.is_vietnam(ticker) or not cfg.get("desktop_vietnam", {}).get("enabled"):
        raise ValueError("Native review requires a verified Vietnamese equity.")
    binary = Path(
        os.environ.get("TRADINGAGENTS_NATIVE_BIN", ENGINE_ROOT / "bin/tradingagents-native")
    )
    profile = Path(os.environ.get("TRADINGAGENTS_TEAM", ENGINE_ROOT / "config/native-team.json"))
    if not binary.is_file() or not profile.is_file():
        raise ValueError(
            "Set TRADINGAGENTS_NATIVE_BIN and TRADINGAGENTS_TEAM before running native review."
        )
    spec = cfg.get("desktop_role_models", {}).get(ROLE) or codex_route(ROLE)
    if spec["provider"] != "codex_cli":
        raise ValueError("Native Portfolio Manager requires its configured Codex CLI route.")
    emit("started", {"ticker": ticker, "date": day})
    quant = _collect_quantitative(ticker, day, cfg, emit, cfg["results_dir"])
    emit("progress", {"message": "Đang phân tích với bốn nhóm nghiên cứu của TradingAgents v1.0.3."})
    research = run_native(
        quant, binary, profile, model=spec["model"], filing_cache=cfg["data_cache_dir"]
    )
    from desktop.bridge import markdown

    for key, label in SPECIALISTS.items():
        row = research["reports"][key]
        text = row["report"]
        if row.get("finish") == "length":
            text = "> Báo cáo bị cắt ở giới hạn token. Kết luận có thể chưa đầy đủ.\n\n" + text
        emit("role_report", {"name": label, "text": text, "html": markdown(text)})
    answer = research["answer"]
    emit("role_report", {"name": "TradingAgents Synthesis", "text": answer, "html": markdown(answer)})
    emit("node", {"name": ROLE, "status": "running"})
    emit("progress", {"message": "Đã nhận đủ bốn báo cáo. Portfolio Manager đang đánh giá."})
    usage = TokenUsage()
    model = create_llm_client(
        "codex_cli",
        spec["model"],
        cli_reasoning_effort=spec.get("effort"),
        callbacks=[usage],
    ).get_llm()
    created = datetime.now(vietnam.TZ)
    stem = f"{ticker}_{created:%Y%m%d_%H%M%S_%f}_native"
    folder = Path(cfg["results_dir"]) / "reports" / stem
    folder.mkdir(parents=True, exist_ok=False)
    report_id = f"reports/{stem}/complete_report.md"
    store = (
        PracticeStore(cfg["data_cache_dir"])
        if cfg["desktop_vietnam"].get("paper_enabled") and day == created.date().isoformat()
        else None
    )
    result = publish(
        folder,
        quant,
        research,
        cfg,
        model=model,
        spec=spec,
        usage=usage,
        store=store,
        report_id=report_id,
        html=html,
        emit=emit,
    )
    return {
        "ticker": ticker,
        "date": day,
        "report_id": report_id,
        "save": True,
        "html": html,
        **result,
    }
