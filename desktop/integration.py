"""Desktop composition of the unchanged upstream workflow and VN transports."""

from __future__ import annotations

import copy
from contextlib import contextmanager, nullcontext
from pathlib import Path

from desktop import vietnam
from desktop.model_routing import apply_role_models
from desktop.runtime_models import Runtime, TokenUsage

VN_METHODS = (
    "get_stock_data",
    "get_indicators",
    "get_fundamentals",
    "get_balance_sheet",
    "get_cashflow",
    "get_income_statement",
    "get_news",
    "get_global_news",
    "get_macro_indicators",
    "get_insider_transactions",
)


def configure(cfg):
    cfg = {**cfg, "benchmark_map": dict(cfg.get("benchmark_map", {}))}
    if cfg.get("desktop_vietnam", {}).get("enabled"):
        cfg["benchmark_map"][".VN"] = "VNINDEX.VN"
    return cfg


def _collect_quantitative(ticker, asof, cfg, emit, report_library):
    from desktop.bank_screen import load as load_bank_screen
    from desktop.relative_valuation import attach as attach_peer_valuation

    emit("progress", {"message": "Đang thu thập giá, VNINDEX và BCTC đã công bố từ nguồn Việt Nam…"})
    quant = vietnam.load(
        ticker,
        asof,
        cfg["data_cache_dir"],
        news_article_limit=cfg.get("news_article_limit", 20),
        global_news_article_limit=cfg.get("global_news_article_limit", 10),
        global_news_lookback_days=cfg.get("global_news_lookback_days", 7),
        report_dir=report_library if report_library is not None else cfg.get("results_dir"),
    )
    quant = attach_peer_valuation(quant, cfg["data_cache_dir"], load=vietnam.load)
    screening = load_bank_screen(quant, cfg["data_cache_dir"])
    if screening:
        quant = {**quant, "bank_screen": screening}
        quant["fingerprint"] = vietnam.digest({
            key: value for key, value in quant.items() if key not in {"fingerprint", "sources"}
        })
    return quant


def prepare(
    graph, ticker, asof, portfolio, cfg, callbacks, emit, *, allow_paper=False,
    report_library=None, retained_evidence=None,
):
    quant = None
    store = None
    book = None
    portfolio_risk = None
    # These keys belong to one prepared run, never to persistent user settings.
    graph.config.pop("desktop_paper_context_fingerprint", None)
    graph.config.pop("desktop_portfolio_coverage_version", None)
    graph.config.pop("desktop_portfolio_risk_fingerprint", None)
    if cfg.get("desktop_vietnam", {}).get("enabled") and vietnam.is_vietnam(ticker):
        quant = (
            retained_evidence["quant"] if retained_evidence is not None
            else _collect_quantitative(ticker, asof, cfg, emit, report_library)
        )
        tool_vendors = graph.config.get("tool_vendors", {})
        global_news_vendor = tool_vendors.get(
            "get_global_news", graph.config.get("data_vendors", {}).get("news_data", "default")
        )
        if global_news_vendor != "vietnam":
            graph.config["desktop_global_news_vendor"] = global_news_vendor
        graph.config["tool_vendors"] = {
            **tool_vendors,
            **dict.fromkeys(VN_METHODS, "vietnam"),
        }
        graph.config["desktop_portfolio_coverage_version"] = vietnam.PORTFOLIO_COVERAGE_VERSION
        # Resolve once from the same verified instrument, without a Yahoo request.
        from tradingagents.agents.context import build_instrument_context

        graph.resolve_instrument_context = lambda name, asset_type="stock", trade_date=None: (
            build_instrument_context(
                name,
                asset_type,
                {"company_name": quant["company_name"], "exchange": quant["exchange"]},
                trade_date,
            )
        )
        if (
            allow_paper
            and cfg.get("desktop_vietnam", {}).get("paper_enabled")
            and portfolio is None
        ):
            from desktop.practice import PracticeStore as Store
            from tradingagents.portfolio import PortfolioContext

            store = Store(cfg["data_cache_dir"])
            book = store.snapshot()
            if quant["exchange"] == "HOSE":
                from desktop.odd_lot_quotes import observe

                book["odd_lot_quote"] = observe(ticker, asof, sample_seconds=2)
            # Approval fingerprints intentionally omit orders. Checkpoints need
            # the entire model-visible book, including pending/unapproved orders
            # and settlement availability even when cash/total positions match.
            graph.config["desktop_paper_context_fingerprint"] = vietnam.digest(book)
            portfolio = PortfolioContext(
                cash=book["available_cash"],
                currency="VND",
                positions=[
                    {"ticker": t, "quantity": p["quantity"], "average_price": p["average_price"]}
                    for t, p in book["positions"].items()
                ],
            )
        if retained_evidence is not None and (
            retained_evidence["paper_fingerprint"] != graph.config.get("desktop_paper_context_fingerprint")
        ):
            # The live book (including its quote) defines the analysis context.
            # Its changes still invalidate an older paper checkpoint.
            retained_evidence = None
            fresh = _collect_quantitative(ticker, asof, cfg, emit, report_library)
            if book is not None and fresh["exchange"] != quant["exchange"]:
                book.pop("odd_lot_quote", None)
                if fresh["exchange"] == "HOSE":
                    from desktop.odd_lot_quotes import observe

                    book["odd_lot_quote"] = observe(ticker, asof, sample_seconds=2)
                graph.config["desktop_paper_context_fingerprint"] = vietnam.digest(book)
            quant = fresh
        graph.config["desktop_quant_fingerprint"] = quant["fingerprint"]
        if retained_evidence is not None:
            portfolio_risk = retained_evidence["portfolio_risk"]
            emit("progress", {"message": "Đang tiếp tục phân tích với bộ dữ liệu của lượt đã lưu…"})
        elif portfolio is not None:
            from desktop.portfolio_risk import evidence as portfolio_risk_evidence

            portfolio_risk = portfolio_risk_evidence(quant, portfolio, cfg["data_cache_dir"], load=vietnam.load)
        if portfolio is not None:
            graph.config["desktop_portfolio_risk_fingerprint"] = vietnam.digest(portfolio_risk)
        emit(
            "quantitative",
            {
                "ticker": quant["ticker"],
                "quote_date": quant["prices"][-1]["date"],
                "available": sum(v["value"] is not None for v in quant["metrics"].values()),
                "total": len(quant["metrics"]),
                "applicable_total": sum(
                    m.get("status") != "not_applicable" for m in quant["metrics"].values()
                ),
                "not_applicable": sum(
                    m.get("status") == "not_applicable" for m in quant["metrics"].values()
                ),
                "missing": quant["missing"],
            },
        )
    runtime = (
        Runtime(cfg, quant=quant, book=book, portfolio_risk=portfolio_risk, emit=emit, preflight=True)
        if quant
        or cfg.get("desktop_usage", {}).get("enabled")
        or cfg.get("desktop_budget", {}).get("enabled")
        else None
    )
    apply_role_models(graph, cfg.get("desktop_role_models", {}), callbacks, runtime=runtime)
    return quant, runtime, portfolio, store


@contextmanager
def report_publication(folder, store):
    """Incomplete exports stay inspectable on disk but are never listed as ready."""
    marker = folder / ".publishing"
    marker.write_text("Report publication incomplete; checkpoint retained.\n", encoding="utf-8")
    with store.publication() if store else nullcontext(None) as writer:
        yield writer
    marker.unlink()


def artifacts(folder, quant, runtime, usage, store, report_id):
    result = {}
    if quant:
        result["buy_coverage"] = vietnam.portfolio_buy_coverage(quant)
        vietnam.write_json(folder / "quantitative.json", quant)
        result["quantitative"] = {
            "ticker": quant["ticker"],
            "company_profile": quant.get("company_profile", {}),
            "share_registry": quant.get("share_registry"),
            "domestic_macro": quant.get("domestic_macro", {}),
            "insider_dealings": quant.get("insider_dealings", {}),
            "domestic_social": quant.get("domestic_social", {}),
            "news_coverage": quant.get("news_coverage", {}),
            "bid_news": [row for row in quant.get("news", ()) if row.get("issuer_detail")],
            "issuer_news": [row for row in quant.get("news", ()) if row.get("source") == "Petrolimex"],
            "supplemental_news": [row for row in quant.get("news", ()) if row.get("source") in {"CafeF", "VinFast"}],
            "market_news": quant.get("market_news", {}),
            "quote_date": quant["prices"][-1]["date"],
            "metrics": quant["metrics"],
            "missing": quant["missing"],
            "warnings": quant["warnings"],
            "basis": quant["basis"],
            "sources": quant["sources"],
            "financial_reconciliation": quant.get("financial_reconciliation", {}),
            "valuation_reconciliation": quant.get("valuation_reconciliation", {}),
            "relative_valuation": quant.get("relative_valuation"),
            "bank_screen": quant.get("bank_screen"),
            "bank_equity": quant.get("bank_equity"),
            "enterprise_dcf_inputs": quant.get("enterprise_dcf_inputs"),
            "market_risk": quant.get("market_risk"),
            "issuer_outlook": quant.get("issuer_outlook", {}),
            "filings_catalog": quant.get("filings_catalog"),
            "bank_reconciliation": quant.get("bank_reconciliation", {}),
            "debt_notes": quant.get("debt_notes", {}),
            "earnings_notes": quant.get("earnings_notes", {}),
            "operating_disclosure": quant.get("operating_disclosure", {}),
            "cash_dividends": quant.get("cash_dividends", {}),
            "stock_actions": quant.get("stock_actions"),
        }
    if runtime:
        incomplete = dict(runtime.incomplete_roles)
        result["usage"] = {**usage.summary(), "roles": runtime.stats}
        if quant and not runtime.decision:
            structured_attempts = [
                item for item in result["usage"]["items"]
                if item.get("role") == "Portfolio Manager"
                and item.get("structured_output") is True
            ]
            incomplete["Portfolio Manager"] = (
                "structured_output_timeout"
                if structured_attempts and structured_attempts[-1].get("error_type") == "TimeoutError"
                else "missing_execution_decision"
            )
        blocking = sorted(role for role in incomplete if role != "Memory Log")
        result["report_quality"] = {
            "incomplete_roles": incomplete,
            "execution_blocking_roles": blocking,
            "required_outputs_complete": not blocking,
            "scope": "Output completeness gate only; not a guarantee of factual accuracy or investment suitability.",
        }
        result["grounding"] = runtime.grounding
        result["handoffs"] = runtime.handoffs
        result["news_tool_receipts"] = list(runtime.news_tool_receipts.values())
        result["market_tool_receipts"] = list(runtime.market_tool_receipts.values())
        result["dcf_tool_receipts"] = list(runtime.dcf_tool_receipts.values())
        result["account_metrics"] = runtime.account_metrics
        if runtime.portfolio_risk:
            result["portfolio_risk"] = runtime.portfolio_risk
        vietnam.write_json(folder / "handoffs.json", runtime.handoffs)
        result["paid_budget"] = runtime.paid_budget.summary()
        if runtime.provider_preflight and runtime.provider_preflight.receipt:
            result["provider_preflight"] = runtime.provider_preflight.receipt
            vietnam.write_json(
                folder / "provider_preflight.json", runtime.provider_preflight.receipt
            )
        vietnam.write_json(folder / "grounding.json", runtime.grounding)
        vietnam.write_json(folder / "usage.json", result["usage"])
        if runtime.decision:
            result["decision"] = runtime.decision
            vietnam.write_json(folder / "decision.json", runtime.decision)
            intent = runtime.decision["execution"]
            coverage = result.get("buy_coverage")
            if intent["action"] == "Buy" and coverage and not coverage["meets_minimum"]:
                result["paper_proposal"] = {
                    "status": "BLOCKED",
                    "reason": "Không đủ dữ liệu để xét mua: " + "; ".join(coverage["missing"]),
                }
            elif store:
                if intent["action"] == "Hold":
                    result["paper_proposal"] = {
                        "status": "NO_ORDER", "reason": intent["rationale"], "decision": runtime.decision,
                    }
                elif blocking:
                    result["paper_proposal"] = {
                        "status": "BLOCKED",
                        "reason": "Báo cáo chưa đầy đủ do giới hạn output ở: "
                        + ", ".join(blocking)
                        + ". Cần hoàn tất các vai trò này và đánh giá lại trước khi tạo lệnh; không suy lệnh từ lập luận bị cắt.",
                    }
                else:
                    try:
                        quote = (runtime.account_metrics or {}).get("odd_lot_quote")
                        order_evidence = {**quant, "odd_lot_quote": quote} if quote else quant
                        result["paper_proposal"] = store.proposal(
                            report_id, runtime.decision, order_evidence, quant["exchange"]
                        )
                    except ValueError as exc:
                        result["paper_proposal"] = {"status": "BLOCKED", "reason": str(exc)}
            else:
                result["paper_proposal"] = {
                    "status": "DISABLED",
                    "reason": "Không dùng tài khoản tiền ảo cho lượt này; chỉ lưu decision.",
                }
        elif quant:
            result["paper_proposal"] = {
                "status": "BLOCKED",
                "reason": (
                    "Portfolio Manager hết thời gian khi tạo quyết định có cấu trúc. Báo cáo có thể có nhận định "
                    "bằng văn bản, nhưng không có lệnh tiền ảo để duyệt."
                    if incomplete["Portfolio Manager"] == "structured_output_timeout" else
                    "Portfolio Manager chưa trả về decision có schema thực thi hợp lệ; không suy lệnh từ văn bản."
                ),
            }
    vietnam.write_json(folder / "integration.json", result)
    return result


def append_evidence(path, ticker, state, settings, result, *, html=True):
    """Deterministic appendix; exported reports contain the same evidence as UI."""
    import json

    from desktop.report_runtime import provenance_markdown
    from tradingagents.report_html import render_report
    from tradingagents.reporting import _report_parts

    def cell(value):
        return str(value).replace("|", "\\|").replace("\n", " ")

    q = result.get("quantitative")
    text = "## Canonical evidence and virtual execution\n\n"
    if native := result.get("native_research"):
        text += "### TradingAgents v1.0.3 · Báo cáo theo vai trò\n\n"
        for report in native["reports"].values():
            text += f"#### {cell(report['role'])} · {cell(report['provider'])} / {cell(report['model'])}\n\n"
            text += report["report"] + "\n\n"
    evaluation = result.get("evaluation_context")
    if evaluation:
        text += "### Backtest · phân tích hồi cứu\n\n" + cell(evaluation["scope"]) + "\n\n"
    if q:
        text += f"Ticker: {q['ticker']} · latest completed quote: {q['quote_date']}\n\n"
        coverage = result.get("buy_coverage")
        if coverage:
            text += "### Dữ liệu tối thiểu để xét mua\n\n"
            text += cell(coverage["scope"]) + "\n\n"
            text += (
                "Đạt yêu cầu dữ liệu tối thiểu.\n\n"
                if coverage["meets_minimum"]
                else "Không đủ dữ liệu để xét mua.\n\n"
                + "\n".join("- " + cell(gap) for gap in coverage["missing"]) + "\n\n"
            )
            for limitation in coverage.get("limitations", []):
                text += "- " + cell(limitation) + "\n\n"
        profile = q.get("company_profile") or {}
        if profile.get("status") == "available":
            text += "### Issuer profile observed " + cell(profile.get("observed_at")) + "\n\n"
            text += (
                cell(profile.get("description_vi") or profile.get("description_en") or "") + "\n\n"
            )
            text += (
                "Sector: "
                + cell(profile.get("sector_vi") or profile.get("sector") or "unavailable")
                + ". Source: Vietcap company/details. Current observation, not a historical profile archive.\n\n"
            )

        earnings = q.get("earnings_notes") or {}
        if earnings.get("status") == "available":
            text += "\n### EPS theo thuyết minh doanh nghiệp\n\n"
            text += (
                f"EPS cơ bản và suy giảm chín tháng đến {cell(earnings['period_end'])} "
                f"là {earnings['basic_eps_vnd']:,} VND/cp. "
                f"Lợi nhuận dùng tính EPS {earnings['earnings_for_eps_vnd']:,} VND "
                f"trên {earnings['weighted_average_common_shares']:,} cổ phiếu bình quân đã điều chỉnh. "
                "Có điều chỉnh cổ tức ưu đãi và mua lại cổ phần ưu đãi của công ty con. "
                f"Thuyết minh {earnings['note']}, trang PDF {earnings['pdf_page']}.\n\n"
            )
        operating = q.get("operating_disclosure") or {}
        if operating.get("status") == "available":
            text += "\n### Kết quả hoạt động hợp nhất chín tháng\n\n"
            text += "| Kỳ kết thúc | Doanh thu thuần (VND) | Lợi nhuận hoạt động (VND) | Biên lợi nhuận |\n|---|---:|---:|---:|\n"
            for row in operating["periods"]:
                label = cell(row["period_end"]) + (" (trình bày lại)" if row["restated"] else "")
                margin = f"{row['operating_margin']:.2%}".replace(".", ",")
                text += f"| {label} | {row['net_sales_vnd']:,} | {row['operating_profit_vnd']:,} | {margin} |\n"
            source = operating["source"]
            text += (
                "\nLợi nhuận hoạt động gồm thu nhập và chi phí tài chính theo cách trình bày của doanh nghiệp. "
                "Các kỳ chín tháng lấy từ cùng một báo cáo. "
                f"[Báo cáo gốc, mã số 10 và 30]({source['url']}#page={source['pdf_page']})\n\n"
            )
            comparison = operating.get("nine_month_comparison") or {}
            if comparison:
                text += "#### Các khoản đóng góp vào thay đổi lợi nhuận hoạt động\n\n"
                text += "Đơn vị triệu đồng. Chi phí mang dấu âm khi tính đóng góp.\n\n"
                text += "| Mã số | Khoản mục | 9T/2025 trình bày lại | 9T/2026 | Chênh lệch |\n|---|---|---:|---:|---:|\n"
                for row in comparison["signed_components"]:
                    prior, current, change = (
                        f"{row[key] // 1_000_000:,}".replace(",", ".")
                        for key in ("previous_restated_vnd", "current_vnd", "change_vnd")
                    )
                    text += f"| {cell(row['line'])} | {cell(row['label'])} | {prior} | {current} | {change} |\n"
                gain = f"{comparison['operating_profit_change_vnd'] // 1_000_000:,}".replace(",", ".")
                text += f"\nCác khoản trên cộng lại bằng mức tăng lợi nhuận hoạt động **{gain} triệu đồng**.\n\n"
            restatement = operating.get("restatement_9m_2025") or {}
            if restatement:
                operating_increase = f"{restatement['operating_profit_change_vnd'] // 1_000_000:,}".replace(",", ".")
                pretax = f"{restatement['profit_before_tax_restated_vnd'] // 1_000_000:,}".replace(",", ".")
                text += (
                    f"Phân loại lại 9T/2025 làm lợi nhuận hoạt động tăng {operating_increase} triệu đồng và lợi nhuận khác "
                    f"giảm cùng số tiền. Lợi nhuận trước thuế của kỳ vẫn là {pretax} triệu đồng. "
                    f"[Thuyết minh 32]({restatement['source_url']})\n\n"
                )
            ttm = operating.get("ttm_as_reported") or {}
            if ttm.get("status") == "available":
                q4 = ttm["fourth_quarter_2025"]
                margin = f"{ttm['operating_margin']:.2%}".replace(".", ",")
                text += "### Kết quả hoạt động 12 tháng theo số liệu từng kỳ công bố\n\n"
                text += (
                    f"Từ {cell(ttm['period_start'])} đến {cell(ttm['period_end'])}, doanh thu thuần là "
                    f"{ttm['net_sales_vnd']:,} VND, lợi nhuận hoạt động là "
                    f"{ttm['operating_profit_vnd']:,} VND và biên lợi nhuận là {margin}. "
                    f"Phần chênh lệch quy về quý IV/2025 là {q4['operating_profit_vnd']:,} VND, "
                    "tính từ số cả năm đã kiểm toán trừ 9 tháng đầu năm công bố lần đầu. "
                    "Tổng 12 tháng cộng phần chênh lệch đó với 9 tháng 2026, đi qua thời điểm thay đổi "
                    "cách trình bày kế toán. Dùng hai kỳ 9 tháng ở trên để so sánh cùng chuẩn trình bày. "
                    f"[Thuyết minh 32 về phân loại lại]({ttm['restatement_note_url']})\n\n"
                )
                if "profit_before_tax_vnd" in ttm:
                    pretax = f"{ttm['profit_before_tax_vnd'] // 1_000_000:,}".replace(",", ".")
                    text += f"Lợi nhuận trước thuế 12 tháng theo cùng cách tính là **{pretax} triệu đồng**.\n\n"
                for doc in ttm["sources"]:
                    text += f"- [{cell(doc['name'])}]({doc['url']}#page={doc['pdf_page']})\n"
                text += "\n"
            first_q4 = operating.get("q4_2025_first_release") or {}
            if first_q4.get("status") == "verified":
                first_q4_source = first_q4["source"]
                first_profit = f"{first_q4['operating_profit_vnd'] // 1_000_000:,}".replace(",", ".")
                text += (
                    f"Báo cáo quý IV/2025 công bố lần đầu ghi **{first_profit} triệu đồng** lợi nhuận hoạt động. "
                    "Chênh lệch lấy cả năm kiểm toán trừ 9 tháng có thể bao gồm điều chỉnh kiểm toán "
                    "liên quan đến các quý trước. "
                    f"[Báo cáo quý IV/2025]({first_q4_source['url']}#page={first_q4_source['pdf_page']})\n\n"
                )
        notes = q.get("debt_notes") or {}
        if notes.get("status") == "available":
            text += "\n### Số dư trái phiếu theo tháng đáo hạn công bố\n\n"
            text += (
                f"Số dư tại {cell(notes['statement_date'])}. "
                f"Tổng giá trị ghi sổ {notes['bond_carrying_vnd']:,} VND từ "
                f"{notes['reported_bond_rows']} dòng thuyết minh 24.3. "
                f"[Báo cáo hợp nhất VHM qua HOSE]({notes['source']['url']})\n\n"
            )
            text += "| Tháng đáo hạn | Giá trị ghi sổ (VND) | Trang PDF |\n|---|---:|---|\n"
            for row in notes["maturities"]:
                pages = ", ".join(map(str, row["pdf_pages"]))
                text += f"| {cell(row['month'])} | {row['carrying_vnd']:,} | {pages} |\n"
            text += "\n" + cell(notes["scope"]) + "\n\n"
            loan_notes = notes.get("bank_and_partner")
            if loan_notes:
                text += "### Kỳ hạn trả gốc vay ngân hàng và đối tác\n\n"
                text += f"Tổng số dư vay ngân hàng {loan_notes['bank_total_vnd']:,} VND.\n\n"
                text += "| Bên cho vay | Nguyên tệ | Giá trị ghi sổ (VND) | Kỳ hạn trả gốc | Trang PDF |\n|---|---|---:|---|---|\n"
                for row in loan_notes["bank_rows"]:
                    start, end = row["principal_due_from"], row["principal_due_to"]
                    due = start if start == end else f"{start} → {end}"
                    text += f"| {cell(row['lender'])} | {row['currency']} | {row['carrying_vnd']:,} | {due} | {row['pdf_page']} |\n"
                months = ", ".join(loan_notes["partner_current_due_months"])
                text += (
                    f"\nThuyết minh 24.2 ghi số vay đối tác ngắn hạn "
                    f"{loan_notes['partner_current_narrative_vnd']:,} VND, "
                    f"kỳ hạn vào các tháng {months}. Số dư đến hạn trả ở thuyết minh 24 "
                    f"là {loan_notes['partner_current_carrying_vnd']:,} VND. "
                    f"Vay đối tác dài hạn {loan_notes['partner_long_term_carrying_vnd']:,} VND "
                    f"đáo hạn tháng {loan_notes['partner_long_term_due_month']}.\n\n"
                    + cell(loan_notes["scope"]) + "\n\n"
                )

        if outlook := q.get("issuer_outlook"):
            from desktop.issuer_outlook import report as issuer_outlook_report

            text += issuer_outlook_report(outlook)
        if filing_catalog := q.get("filings_catalog"):
            from desktop.issuer_filings import report as filings_report

            text += filings_report(filing_catalog)
        if relative_valuation := q.get("relative_valuation"):
            from desktop.relative_valuation import report as peer_valuation_report

            text += peer_valuation_report(relative_valuation)
        if bank_screen := q.get("bank_screen"):
            from desktop.bank_screen import report as bank_screen_report

            text += bank_screen_report(bank_screen, q["ticker"])
        if bank_equity := q.get("bank_equity"):
            from desktop.bank_equity import report as bank_equity_report

            text += bank_equity_report(bank_equity)
        if dcf_inputs := q.get("enterprise_dcf_inputs"):
            from desktop.enterprise_dcf import report as enterprise_dcf_report

            text += enterprise_dcf_report(dcf_inputs, result.get("dcf_tool_receipts", ()))
        market_risk = q.get("market_risk") or {}
        if market_risk.get("status") == "available":
            from desktop.benchmark_risk import report as market_risk_report

            text += market_risk_report(market_risk)
        if q.get("bank_reconciliation"):
            text += "\n### Chỉ tiêu ngân hàng\n\nTỷ số kế toán dư nợ/tiền gửi không phải LDR theo quy định NHNN. Tỷ số provider được giữ riêng, có thể mang dấu chi phí/dự phòng âm; phương pháp và cửa sổ tính chưa được đối soát từ thuyết minh. TTM tự tính chỉ dùng các quý liên tiếp đã đối chiếu với báo cáo năm.\n\n"
            credit = q["bank_reconciliation"].get("issuer_credit_quality")
            if credit:
                url = credit["source"]["url"]
                text += "#### Chất lượng tín dụng theo công bố BIDV\n\n"
                text += "| Cuối kỳ | Nợ nhóm 3–5 (triệu đồng) | Tỷ lệ nợ xấu | Dự phòng / nợ xấu |\n|---|---:|---:|---:|\n"
                for item in credit["periods"]:
                    npl = f"{item['npl_vnd'] // 1_000_000:,}".replace(",", ".")
                    ratio = f"{item['npl_ratio']:.2%}".replace(".", ",")
                    coverage = f"{item['allowance_to_npl']:.2%}".replace(".", ",")
                    text += f"| {cell(item['asof'])} | {npl} | {ratio} | {coverage} |\n"
                text += (
                    "\nPhạm vi gồm cho vay khách hàng hợp nhất. Tỷ lệ bao phủ dùng tổng dự phòng chung và cụ thể. "
                    f"[Thuyết minh phân loại nợ]({url}#page=21) · [Thuyết minh dự phòng]({url}#page=22)\n\n"
                )
                if credit["periods"][0].get("sector_loans_vnd"):
                    from desktop.bank_metrics import BID_LOAN_PDF_HASH, bid_sector_table

                    if credit["source"].get("sha256") == BID_LOAN_PDF_HASH:
                        text += "#### Cơ cấu dư nợ theo ngành\n\n" + bid_sector_table() + "\n\n"
                        text += f"[Thuyết minh cho vay khách hàng]({url}#page=22)\n\n"
            labels = {
                "car_consolidated": "Tỷ lệ an toàn vốn hợp nhất (CAR)",
                "tier1_ratio": "Tỷ lệ vốn cấp 1",
                "casa_customer_deposits": "CASA trong cơ cấu tiền gửi khách hàng",
                "nim_disclosed": "NIM theo công bố BIDV",
                "npl_circular31_bank_only": "Nợ xấu riêng ngân hàng theo Thông tư 31",
                "state_charter_capital_share": "Tỷ trọng vốn điều lệ của Nhà nước",
                "hana_charter_capital_share": "Tỷ trọng vốn điều lệ của KEB Hana",
                "other_charter_capital_share": "Tỷ trọng vốn điều lệ của nhóm còn lại",
            }
            disclosed = [
                (label, metric)
                for name, label in labels.items()
                if (metric := q["metrics"].get(f"bank_issuer_{name}"))
            ]
            if disclosed:
                text += "\n#### Vốn, nguồn huy động và cơ cấu cổ đông BIDV\n\n"
                text += "| Chỉ tiêu | Giá trị | Kỳ số liệu | Nguồn |\n|---|---:|---|---|\n"
                for label, metric in disclosed:
                    value = f"{metric['value']:.2%}".replace(".", ",")
                    text += f"| {label} | {value} | {metric['asof']} | [Công bố {metric['published']}]({metric['source']}) |\n"
                text += "\nNhóm cổ đông còn lại là tỷ trọng vốn điều lệ theo thuyết minh. Mức free float chưa được xác minh.\n\n"
        text += "| Metric | Value | Unit | As of | Formula / source |\n|---|---:|---|---|---|\n"
        for name, m in q["metrics"].items():
            values = (
                name,
                m["value"]
                if m["value"] is not None
                else "NOT APPLICABLE"
                if m.get("status") == "not_applicable"
                else "MISSING",
                m["unit"],
                m["asof"] + (" published:" + m["published"] if m.get("published") else ""),
                m["formula"] + " / " + m["source"],
            )
            text += "| " + " | ".join(cell(v) for v in values) + " |\n"
        text += "\n" + "\n".join("- " + cell(v) for v in q["basis"] + q["warnings"]) + "\n"
        dividends = q.get("cash_dividends")
        if dividends:
            text += "\n### Cổ tức tiền mặt · VSDC\n\n"
            text += (
                f"Trạng thái nguồn: {cell(dividends['status'])}. "
                "Số tiền theo cổ phiếu đủ điều kiện tại ngày chốt quyền, trước thuế. "
                "Ngày thanh toán theo lịch công bố.\n\n"
            )
            if dividends.get("listing_pages_reviewed"):
                text += (
                    f"Đã rà {dividends['listing_pages_reviewed']} trang với "
                    f"{dividends['listing_rows_reviewed']} dòng trong danh mục quyền VSDC.\n\n"
                )
            cash_yield = q["metrics"].get("cash_dividend_yield_365d") or {}
            if cash_yield.get("value") is not None and cash_yield.get("price_date"):
                value = f"{cash_yield['value']:.2%}".replace(".", ",")
                text += (
                    f"Lợi suất cổ tức tiền mặt 365 ngày là **{value}**, tính theo quyền công bố "
                    f"đến {cell(cash_yield['asof'])} và giá đóng cửa phiên {cell(cash_yield['price_date'])}.\n\n"
                )
                if cash_yield["value"] == 0 and dividends["status"] == "empty_sample":
                    text += (
                        "Trong mẫu đã rà hết các trang của [danh mục VSDC]"
                        f"({cell(dividends['source_url'])}), không có thông báo chốt quyền cổ tức tiền mặt trong kỳ. "
                        "Con số 0% chỉ áp dụng cho mẫu công bố này.\n\n"
                    )
            historical = dividends.get("latest_historical_cash") or {}
            if historical.get("status") == "verified":
                amount = format(historical["cash_vnd_per_eligible_share"], ",").replace(",", ".")
                text += (
                    f"Thông báo tiền mặt gần nhất tìm được ngoài kỳ 365 ngày ghi nhận **{amount} VND/cp** "
                    f"theo cơ sở cổ phiếu tại ngày chốt quyền {cell(historical['record_date'])}, "
                    f"lịch thanh toán {cell(historical['scheduled_payment_date'])}. "
                    f"[Công bố VSDC]({cell(historical['url'])}).\n\n"
                )
            for row in dividends["records"]:
                text += (
                    f"- {cell(row['record_date'])} · {row['cash_vnd_per_eligible_share']:,} VND/cp "
                    f"· thanh toán dự kiến {cell(row['scheduled_payment_date'])} "
                    f"· {cell(row['url'])}\n"
                )
            for key, title in (
                ("stock_rights", "Quyền nhận cổ phiếu đã chốt"),
                ("upcoming_stock_rights", "Quyền nhận cổ phiếu sắp tới"),
            ):
                rights = dividends.get(key, {})
                if not rights.get("records") and rights.get("status") != "partial":
                    continue
                text += f"\n### {title} · VSDC\n\n"
                text += "Tỷ lệ theo thông báo chốt quyền. Số cổ phiếu đăng ký xác định theo công bố kết quả đăng ký.\n\n"
                for row in rights["records"]:
                    ratio = f"{100 * row['issued'] / row['held']:.4f}".rstrip("0").rstrip(".").replace(".", ",") + "%"
                    eligibility = " · cổ phiếu phổ thông" if row.get("eligible_share_class") == "ordinary" else ""
                    text += (
                        f"- Công bố {cell(row['published'][:10])} · chốt quyền {cell(row['record_date'])} "
                        f"· tỷ lệ {ratio}{eligibility} · {cell(row['url'])}\n"
                    )
                if rights.get("status") == "partial":
                    text += "\nNguồn chỉ bao phủ một phần thông báo.\n"
        if q.get("stock_actions"):
            from desktop.stock_actions import report as stock_actions_report

            text += stock_actions_report(q["stock_actions"])
        news_coverage = q.get("news_coverage")
        if news_coverage:
            text += (
                "\n### Phạm vi tin doanh nghiệp\n\n"
                + f"Cửa sổ nguồn: {cell(news_coverage.get('start_date'))} → {cell(news_coverage.get('end_date'))}. "
                + f"Giới hạn cấu hình: {cell(news_coverage.get('article_limit'))} bài; giữ {cell(news_coverage.get('items_retained'))} bài, nhận {cell(news_coverage.get('pages_received'))} trang. "
                + f"Trạng thái: {cell(news_coverage.get('status'))}; chạm giới hạn: {cell(news_coverage.get('limit_reached'))}. "
                + cell(news_coverage.get("coverage") or "Mẫu tiêu đề và tóm tắt trong phạm vi nguồn.") + "\n"
            )
            if documents := q.get("bid_news"):
                text += "\n### Công bố gốc đối chiếu với tin BID\n\n"
                for row in documents:
                    doc = row["issuer_detail"]
                    text += (
                        f"- [BIDV · {doc['published']} · trang {doc['page']}]({row['url']}) "
                        f"{cell(doc['summary'])}\n"
                    )
            if supplemental := q.get("supplemental_news"):
                text += "\n### Tin bổ sung được dùng trong phân tích\n\n"
                for row in supplemental:
                    attribution = "VinFast · PR Newswire" if row["source"] == "VinFast" else "CafeF · tiêu đề gắn mã"
                    text += f"- {cell(row['published'][:10])} · {attribution} · [{cell(row['headline'])}]({row['url']})\n"
                    if deal := row.get("announced_acquisition"):
                        text += (
                            f"  - {cell(deal['subject'])} đã ký thỏa thuận mua với giá công bố khoảng "
                            f"{deal['announced_consideration_usd_approx']:,} USD. Dự kiến hoàn tất "
                            f"{cell(deal['expected_close_period'])} nếu đủ điều kiện và được cơ quan có thẩm quyền phê duyệt.\n"
                        )
            if q.get("issuer_news"):
                from desktop.petrolimex_tables import report_tables

                text += "\n### Công bố trực tiếp của Petrolimex\n\n"
                for row in q["issuer_news"]:
                    text += f"- {cell(row['published'][:10])} · [{cell(row['headline'])}]({row['url']})\n"
                    fund = row.get("operating_facts", {}).get("fuel_price_stabilization_fund")
                    if fund:
                        balance = format(fund["values"]["fund_balance"], ",").replace(",", ".")
                        text += f"  - Ước tồn Quỹ Bình ổn {balance} VND, chu kỳ {fund['cycle_start']} đến trước đợt điều chỉnh {fund['cycle_end_before_price_change']}.\n"
                    saf = row.get("operating_facts", {}).get("saf_studied_capacity")
                    if saf:
                        capacity = format(saf["maximum_proposed_annual_capacity"], ",").replace(",", ".")
                        text += f"  - Công suất tối đa trong phạm vi nghiên cứu dự án SAF tại Việt Nam là {capacity} tấn/năm.\n"
                    for image in row.get("table_images", ()):
                        text += f"  - [Bảng công bố gốc]({image})\n"
                for row in q["issuer_news"]:
                    if tables := report_tables(row):
                        text += "\n" + tables + "\n"
            if periodic := news_coverage.get("issuer", {}).get("latest_periodic_volume"):
                from desktop.petrolimex_tables import report_tables

                text += "\n### Báo cáo sản lượng định kỳ ngoài mẫu tin\n\n"
                text += f"{cell(periodic['published'][:10])} · [{cell(periodic['headline'])}]({periodic['url']})\n"
                if tables := report_tables(periodic):
                    text += "\n" + tables + "\n"
        text += "\nCoverage is limited to the recorded sources; domestic shareholder-dealing coverage is aggregator-reported and distinct from exchange-confirmed results; community RSS is a bounded unverified opinion sample, and missing social coverage is not zero sentiment. NSDP macro files may lag newer press releases; read each observation period and freshness warning.\n"
        valuation = q.get("valuation_reconciliation") or {}
        comparison = valuation.get("quote_comparison")
        if comparison:
            text += "\n### Đối chiếu giá định giá\n\n"
            text += f"Giá đóng cửa chuẩn {cell(comparison.get('canonical_date'))}: {cell(comparison.get('canonical_close'))} VND/cp. Giá hồ sơ: {cell(comparison.get('provider_price'))}; giá vốn hóa/số cổ phiếu suy ra: {cell(comparison.get('provider_implied_price'))} VND/cp.\n\n"
            text += f"Quan sát hồ sơ: {cell(comparison.get('provider_observed_at'))}. Thời điểm giá hồ sơ chưa biết; ngày quan sát không phải ngày của giá. Các phiên trước trùng mức giá: {cell(', '.join(comparison.get('matching_prior_canonical_dates', [])) or 'không ghi nhận')}. Trùng giá không chứng minh trễ/điều chỉnh và không tự mở khóa định giá.\n\n"
            close = valuation.get("valuation_close") or {}
            pending_rights = valuation.get("post_rights_basis_verified") is False
            if pending_rights:
                text += f"{cell(valuation['reason'])}\n\n"
                if valuation.get("prior_valuation_reason"):
                    text += f"{cell(valuation['prior_valuation_reason'])}\n\n"
            elif close.get("status") == "last_completed_session_close":
                text += (
                    f"Định giá tại thời điểm phân tích {cell(close['analysis_date'])} dùng giá đóng cửa "
                    f"phiên hoàn tất gần nhất ngày {cell(close['session_date'])}, đã đối chiếu qua "
                    f"{cell(close['source'])}. Ngày của vốn hóa, P/E và P/B là ngày phiên đóng cửa.\n\n"
                )
            elif close.get("status") == "analysis_session_close" and close.get("source_url"):
                text += (
                    f"Định giá dùng giá đóng cửa ngày {cell(close['session_date'])} đã đối chiếu. "
                    f"[Nguồn giá {cell(close['source'])}]({close['source_url']})\n\n"
                )
            shares = valuation.get("registered_share_reconciliation")
            treasury = (shares or {}).get("treasury_rollforward")
            if treasury and shares.get("verified"):
                text += (
                    f"VSDC ghi {shares['registered_shares']:,} cổ phiếu đăng ký. "
                    f"Báo cáo soát xét bán niên ghi {treasury['reviewed_treasury_shares']:,} cổ phiếu do công ty con nắm giữ. "
                    f"Bảng biến động vốn quý III có cùng số dư và nghiệp vụ cổ phiếu quỹ. "
                    f"Cơ sở định giá sau đối chiếu là {shares['valuation_ordinary_shares']:,} cổ phiếu. "
                    "Số điều chỉnh phản ánh biến động đã công bố đến kỳ báo cáo. "
                    f"[Bảng vốn chủ sở hữu quý III]({treasury['quarter_rollforward_url']})\n\n"
                )
            elif not pending_rights and shares and shares.get("verified"):
                historical = shares.get("source_basis") == "dated_registration_notice"
                share_source = shares.get("notice_url") if historical else shares.get("source_url")
                basis = (
                    f"khớp công bố VSDC ngày {cell(shares.get('notice_published'))} và vốn điều lệ"
                    if historical else "khớp số lượng hồ sơ hiện tại và vốn điều lệ"
                )
                dividend = shares.get("stock_dividend_bridge")
                text += (
                    f"Cơ sở cổ phiếu được đối chiếu riêng gồm {cell(shares.get('registered_shares'))} "
                    f"cổ phiếu đăng ký tại VSDC, mệnh giá {cell(shares.get('par_value_vnd'))} VND, "
                    f"{basis} báo cáo kỳ {cell(shares.get('statement_period'))}. "
                    "Cổ phiếu quỹ và vốn ưu đãi được báo cáo bằng 0. "
                    "Vốn hóa dùng giá đóng cửa chuẩn và cơ sở cổ phiếu đã đối chiếu. "
                    f"Chưa loại trừ mua lại chưa công bố sau kỳ báo cáo. [Hồ sơ VSDC]({share_source})\n\n"
                )
                if dividend:
                    text += (
                        f"Số cổ phiếu đã tăng từ {dividend['statement_share_basis']:,} lên "
                        f"{dividend['post_dividend_share_basis']:,} do cổ tức bằng cổ phiếu. "
                    )
                    if listing := dividend.get("exchange_listing"):
                        text += (
                            f"Ngày giao dịch đầu tiên của số phát hành thêm là {cell(listing['first_trading_date'])}. "
                            f"[Thông báo HNX]({listing['url']})"
                        )
                    text += "\n\n"
        off_basis = valuation.get("provider_comparison_at_reported_price")
        if off_basis:
            values = [
                f"{label} {off_basis[key]:.4g}"
                for label, key in (("P/E", "pe_ttm"), ("P/B", "pb"))
                if off_basis[key] is not None
            ]
            text += (
                f"Vietcap ghi nhận {' và '.join(values)} ở mức giá {off_basis['price_vnd']:,.0f} VND/cp. "
                "Các tỷ số này dùng để đối chiếu theo giá của nguồn. Định giá phiên phân tích dùng "
                "P/E và P/B tính từ giá đóng cửa chuẩn.\n\n"
            )
        archive = valuation.get("provider_archive")
        if archive:
            text += (
                "\nQuan sát định giá của nhà cung cấp được đọc lại từ snapshot lưu lúc "
                + cell(archive["observed_at"]) + ". Nguồn " + cell(archive["source_url"])
                + ". Các trường này dùng để so sánh với định giá tính từ báo cáo tài chính.\n"
            )
        insider = q.get("insider_dealings") or {}
        market_news = q.get("market_news") or {}
        if market_news:
            text += "\n### Tin tài chính, chứng khoán và kinh tế thế giới — VnEconomy RSS\n\n"
            text += cell(market_news.get("scope")) + "\n\n"
            text += f"Trạng thái: {cell(market_news.get('status'))}; cửa sổ {cell(market_news.get('window_start'))} → {cell(market_news.get('window_end'))}; giới hạn {cell(market_news.get('article_limit'))} bài. Ba feed thuộc một nhà xuất bản, không phải ba nguồn xác nhận độc lập.\n\n"
            for row in market_news.get("records", []):
                text += f"- [{cell(row['title'])}]({row['url']}) · {cell(row['published'])} · VnEconomy · ID {cell(row['id'])}\n\n  {cell(row.get('excerpt', ''))} [tóm tắt RSS, chưa đọc toàn văn]\n\n"
            for warning in market_news.get("warnings", []):
                text += "- " + cell(warning) + "\n"
        if insider:
            from desktop.issuer_governance import period_reports

            text += "\n### Giao dịch cổ đông và người nội bộ — toàn bộ dòng nguồn đã lưu\n\n"
            text += "Nguồn tổng hợp CafeF, chưa đối chiếu từng công bố với sở giao dịch. Đăng ký không phải kết quả; ESOP không phải mua khớp lệnh. Ngày công bố ban đầu không chứng minh ngày thị trường biết kết quả. Không có giá thực hiện.\n\n"
            rows = insider.get("records", [])
            text += f"Trạng thái: {cell(insider.get('status'))}. Số dòng lưu: {len(rows)}.\n\n"
            for issuer in period_reports(insider):
                text += (
                    f"Báo cáo doanh nghiệp ghi nhận {issuer['reported_transactions']} giao dịch cổ phiếu "
                    f"của người nội bộ và người liên quan từ {cell(issuer['period_start'])} đến "
                    f"{cell(issuer['period_end'])}. Công bố {cell(issuer['published'])}, "
                    f"mục {cell(issuer['section'])}, trang PDF {issuer['pdf_page']}. "
                    f"[Hồ sơ gốc]({issuer['url']})\n\n"
                )
            index = insider.get("issuer_disclosure_index") or {}
            if index.get("status") in {"observed", "partial", "cached_source_error"}:
                text += (
                    f"Danh mục BIDV quan sát lúc {cell(index['observed_at'])} có "
                    f"{index['window_record_count']} công bố trong kỳ "
                    f"{cell(index['window_start'])} đến {cell(index['window_end'])}. "
                    f"Ngày công bố mới nhất trong danh mục là {cell(index['newest_eligible_publication'])}. "
                    f"Có {index['candidate_notice_count']} tiêu đề cần xem xét liên quan đến giao dịch "
                    f"cổ phiếu và {index['related_party_title_count']} tiêu đề giao dịch với bên liên quan. "
                    "Kết quả dựa trên tiêu đề trong danh mục công khai. "
                    f"[Danh mục BIDV]({index['source_url']})\n\n"
                )
                if index.get("reason"):
                    text += f"Trạng thái nguồn: {cell(index['status'])} · {cell(index['reason'])}.\n\n"
                for row in index["candidate_notices"]:
                    text += f"- [{cell(row['title'])}]({row['url']}) · {row['published']}\n"
                if index["candidate_notices"]:
                    text += "\n"
            elif index:
                text += f"Danh mục BIDV: {cell(index.get('status'))} · {cell(index.get('reason'))}.\n\n"
            text += "| Cá nhân / tổ chức | Vai trò | Phương thức / ghi chú | Công bố ban đầu | Kỳ đăng ký | Mua / bán đăng ký | Ngày kết thúc kết quả | Mua / bán báo cáo | Cảnh báo |\n|---|---|---|---|---|---:|---|---:|---|\n"
            for row in rows:
                values = (
                    row.get("party"),
                    row.get("role"),
                    str(row.get("mechanism")) + " / " + str(row.get("note") or ""),
                    row.get("source_announcement_date"),
                    str(row.get("plan_begin")) + " → " + str(row.get("plan_end")),
                    str(row.get("planned_buy")) + " / " + str(row.get("planned_sell")),
                    row.get("reported_result_end"),
                    str(row.get("reported_buy")) + " / " + str(row.get("reported_sell")),
                    "; ".join(row.get("quality_notes", [])),
                )
                text += "| " + " | ".join(cell(v) for v in values) + " |\n"
            registration = insider.get("registration_snapshot") or {}
            if registration:
                text += (
                    "\nSố liệu đăng ký dùng bản lưu ngày " + cell(registration["observed_at"])
                    + ". Trạng thái nguồn chậm áp dụng cho hai chỉ tiêu đăng ký; ngày phân tích không đổi.\n"
                )
            for source in insider.get("result_evidence", []):
                text += f"- [Công bố kết quả {cell(source['published'])}]({source['url']}) · CafeF dẫn HOSE, đối chiếu thông báo VSDC.\n"
            transfers = insider.get("vsdc_transfers") or {}
            if transfers:
                text += "\n### Công bố chuyển quyền sở hữu của VSDC\n\n"
                text += "Công bố chuyển quyền được trình bày riêng với giao dịch mua bán và đăng ký giao dịch.\n\n"
                text += f"Trạng thái nguồn: {cell(transfers.get('status'))}.\n\n"
                for row in transfers.get("records", []):
                    text += f"- [{cell(row['title'])}]({row['url']}) · {row['shares']:,} cổ phiếu · hiệu lực {cell(row['effective_date'])} · công bố {cell(row['published'])}.\n"
        social = q.get("domestic_social") or {}
        if social:
            text += "\n### Mẫu thảo luận cộng đồng Việt Nam — F247\n\n"
            text += "RSS theo tag cung cấp trích đoạn bài mở chủ đề. Tìm kiếm công khai có thể bổ sung trích đoạn bài viết hoặc trả lời đề cập trực tiếp doanh nghiệp. Mỗi trích đoạn chỉ phản ánh mẫu thu thập được.\n\n"
            text += f"Trạng thái: {cell(social.get('status'))}; giữ {len(social.get('records', []))} trích đoạn trong kỳ; analyst nhận {len(social.get('context_records', []))} trích đoạn có liên quan.\n\n"
            for row in social.get("records", []):
                text += (
                    f"- [{cell(row['title'])}]({row['url']}) · {cell(row['published'])} · {cell(row['relevance'])} · {cell(row['excerpt'])}"
                    + (" [trích đoạn đã cắt]" if row["excerpt_truncated"] else " [trích đoạn nguồn]")
                    + "\n"
                )
        text += "\n### Dữ liệu đã chuyển vào model\n\n"
        section_labels = {
            "market_snapshot": "nến OHLCV và chỉ báo",
            "latest_financial_statements": "ba báo cáo tài chính theo kỳ",
            "insider_dealings": "công bố giao dịch nội bộ",
            "domestic_social": "mẫu thảo luận cộng đồng",
            "company_news": "tin doanh nghiệp",
            "domestic_macro": "dữ liệu vĩ mô",
            "market_news": "tin thị trường",
        }
        for role, receipt in result.get("handoffs", {}).items():
            text += (
                f"- {role} · nhận {receipt['metric_count']} chỉ tiêu, "
                f"{receipt['available_metrics']} có giá trị · snapshot {receipt['snapshot_fingerprint']}."
            )
            sections = receipt.get("evidence_section_sha256", {})
            if sections:
                text += " Nhóm dữ liệu đã đối chiếu gồm " + ", ".join(section_labels.get(key, key) for key in sections) + "."
            text += "\n"
        for source in q["sources"]:
            if source.get("retrieved_at"):
                timing = "retrieved " + str(source["retrieved_at"])
            elif source.get("observed_at"):
                timing = "observed " + str(source["observed_at"])
            else:
                timing = "retrieval/observation time unavailable"
            text += f"\n- {cell(source.get('name', 'Source'))}: {cell(source.get('url') or source.get('source_url') or 'URL unavailable')} ({cell(timing)})\n"
    market_receipts = result.get("market_tool_receipts", [])
    if market_receipts:
        text += "\n### Dữ liệu công cụ trong đầu vào Market Analyst\n\n"
        text += "| Ngày phân tích | Phiên OHLCV | Đóng cửa (đ/cp) | Số giá đóng cửa | Chỉ báo | SHA-256 kết quả |\n|---|---|---:|---:|---:|---|\n"
        for receipt in market_receipts:
            candle = receipt["latest_ohlcv"]
            values = (
                receipt["date"], candle["date"], candle["close"], receipt["recent_close_count"],
                receipt["indicator_count"], receipt["result_sha256"],
            )
            text += "| " + " | ".join(map(cell, values)) + " |\n"
    news_receipts = result.get("news_tool_receipts", [])
    if news_receipts:
        text += "\n### Dữ liệu công cụ trong đầu vào News Analyst\n\n"
        text += "| Công cụ | Nguồn | Ngày phân tích | Trạng thái | Số mục | SHA-256 kết quả |\n|---|---|---|---|---:|---|\n"
        for receipt in news_receipts:
            if receipt["tool"] == "get_global_news":
                source = ", ".join(["VnEconomy RSS", *receipt["upstream_vendors"]])
            else:
                source = receipt["endpoint"] or "Polymarket"
                if receipt["replayed"]:
                    source += " (bản lưu)"
            values = (
                receipt["tool"], source, receipt["date"], receipt["status"],
                receipt["item_count"], receipt["result_sha256"],
            )
            text += "| " + " | ".join(map(cell, values)) + " |\n"
        text += "\nSố mục của get_global_news chỉ tính mẫu RSS VnEconomy. Bảng ghi dữ liệu đưa vào lượt gọi News Analyst.\n"
    d = result.get("decision")
    if portfolio_risk := result.get("portfolio_risk"):
        from desktop.portfolio_risk import report as portfolio_risk_report

        text += portfolio_risk_report(portfolio_risk)
    account = result.get("account_metrics") or {}
    if account.get("status") == "available":
        if terms := account.get("execution_terms"):
            text += (
                "\n### Khả năng lập lệnh theo lô\n\n"
                f"Vị thế hiện giữ **{terms['shares_held']} cổ phiếu**, "
                f"trong đó **{terms['settled_unreserved_shares']}** đã về và đang khả dụng. "
                f"Tối đa có thể bán **{terms['max_board_lot_sell_shares']} cổ phiếu lô chẵn**. "
            )
            if terms["odd_lot_quote_eligible"]:
                text += f"Một lệnh lô lẻ có thể bán tối đa **{terms['max_odd_lot_sell_shares']} cổ phiếu**.\n"
            else:
                text += "Tài khoản chưa có báo giá lô lẻ phù hợp cho lượt phân tích này.\n"
        quote = account.get("odd_lot_quote")
        if quote and quote["status"] == "observed":
            text += (
                "\n### Bảng giá lô lẻ · TVSI\n\n"
                f"Quan sát lúc {cell(quote['observed_at'])}. "
                f"Giá bán tốt nhất {cell(quote.get('best_ask_vnd'))} VND/cp "
                f"cho {cell(quote.get('best_ask_shares'))} cổ phiếu hiển thị. "
                f"{cell(quote['source'])}\n\n"
                "Số liệu tham khảo để tính sức mua. Lệnh lô lẻ cần duyệt và chỉ khớp theo cập nhật TVSI đã đối chiếu sau đó.\n"
            )
            if sample := quote.get("sample"):
                text += (
                    f"\nTrong {sample['seconds']} giây quan sát, có "
                    f"{len(sample['reconciled_updates'])} cập nhật khớp với tăng khối lượng lũy kế "
                    f"và {sample['ambiguous_updates']} cập nhật chưa đối chiếu được.\n"
            )
        text += "\n### Virtual-account risk and reference sizing\n\n| Metric | Value | Unit | Formula |\n|---|---:|---|---|\n"
        for name, m in account["metrics"].items():
            text += (
                "| "
                + " | ".join(
                    cell(v)
                    for v in (
                        name,
                        m["value"]
                        if m["value"] is not None
                        else "NOT APPLICABLE"
                        if m.get("status") == "not_applicable"
                        else "MISSING",
                        m["unit"],
                        m["formula"],
                    )
                )
                + " |\n"
            )
        text += "\n" + account["limitations"] + "\n"
    if d:
        e = d["execution"]
        text += f"\n### Proposed virtual action\n\nAction: {e['action']} · quantity: {e['quantity']} · limit: {e['limit_price']} VND/share\n\n{e['rationale']}\n\n"
        text += "\n".join("- Data gap: " + str(g) for g in e["data_gaps"]) + "\n"
    proposal = result.get("paper_proposal", {})
    quality = result.get("report_quality") or {}
    if quality.get("execution_blocking_roles"):
        text += (
            "\n### Báo cáo chưa đủ điều kiện tạo đề xuất giao dịch\n\nVai trò cần hoàn tất: "
            + ", ".join(quality["execution_blocking_roles"]) + ".\n"
        )
    if proposal.get("status") == "BLOCKED" and proposal.get("reason"):
        text += "\nLý do chặn đề xuất. " + cell(proposal["reason"]) + "\n"
    text += (
        "\nPaper status: "
        + str(proposal.get("status", "DISABLED"))
        + ". A proposal is not an executed order; separate human approval is required.\n"
    )
    u = result.get("usage", {})
    text += f"\nReported token usage: input {u.get('reported_input_tokens', 'unavailable')}, output {u.get('reported_output_tokens', 'unavailable')}; requests without counters {u.get('unreported_requests', 'unavailable')}. Not a monetary or subscription-limit estimate.\n"
    part = path.parent / "7_evidence"
    part.mkdir(exist_ok=True)
    (part / "evidence.md").write_text(text, encoding="utf-8")
    path.write_text(path.read_text(encoding="utf-8") + "\n\n" + text, encoding="utf-8")
    if html:
        details = json.loads((path.parent / "execution.json").read_text())
        parts = _report_parts(state) + [
            (
                "VI. Model selection",
                "execution",
                [("Model transport", "runtime.md", provenance_markdown(details))],
            ),
            (
                "VII. Evidence and virtual execution",
                "evidence",
                [("Canonical evidence", "evidence.md", text)],
            ),
        ]
        path.with_suffix(".html").write_text(
            render_report(ticker, state, settings, parts), encoding="utf-8"
        )


def backtest_report(folder, ticker, state, settings, cfg, extra):
    """Expose a finished grid cell through the same report reader as analysis.

    Memory here is only the context supplied to this cell, never its later
    outcome/reflection. Reports do not create a paper proposal for a grid cell.
    """
    from desktop.bridge import role_reports
    from desktop.report_runtime import enrich_report
    from tradingagents.reporting import write_report_tree

    extra = {
        **extra,
        "evaluation_context": {
            "kind": "retrospective_grid_cell",
            "analysis_date": state.get("trade_date"),
            "scope": "Ô đánh giá độc lập, không phải lợi nhuận danh mục hay dự báo được lưu tại thời điểm quá khứ. Nguồn văn bản không được lưu nguyên trạng đầy đủ; dữ liệu thiếu vintage lịch sử được giữ là thiếu. Memory trong báo cáo là context được cung cấp khi phân tích, không phải bài học biết sau kết quả giá.",
        },
    }
    vietnam.write_json(folder / "integration.json", extra)
    path = write_report_tree(state, ticker, folder, settings=settings, html=True)
    enrich_report(path, ticker, state, settings, cfg, html=True)
    append_evidence(path, ticker, state, settings, extra, html=True)
    memory = role_reports(state).get("Memory Log")
    if memory is None:
        memory = (
            "# Memory & Reflection\n\n"
            "Bản state được lưu không giữ context Memory của lượt phân tích này. "
            "Không thể tái dựng nội dung đã cung cấp từ state đó. "
            "Bài học hình thành sau kết quả giá không được đưa ngược vào context phân tích."
        )
    if memory:
        memory_folder = folder / "6_memory"
        if not memory_folder.resolve().is_relative_to(folder.resolve()):
            raise ValueError("Thư mục báo cáo Memory không hợp lệ.")
        memory_folder.mkdir(exist_ok=True)
        temporary = memory_folder / "memory.md.tmp"
        if temporary.is_symlink():
            raise ValueError("File báo cáo Memory không hợp lệ.")
        temporary.write_text(memory, encoding="utf-8")
        temporary.replace(memory_folder / "memory.md")
    return path


@contextmanager
def backtest_scope(cfg, emit):
    """Keep upstream grid/resume/settlement; provide a dated transport per cell."""
    from tradingagents import backtest

    original = backtest.TradingAgentsGraph

    class Graph(original):
        def record_decision(self, ticker, asof, state):
            # The sweep skips cells already committed to its memory log. Keep
            # this pending until evidence export succeeds, so a failed export
            # is resumed instead of silently skipped on the next grid run.
            self._desktop_pending_record = (ticker, asof, state)

        def begin_checkpoint(self, ticker, asof, asset_type="stock", portfolio=None):
            tid = super().begin_checkpoint(ticker, asof, asset_type, portfolio)
            if tid and self._desktop_runtime:
                self._desktop_runtime.bind_checkpoint(
                    tid, self._desktop_counter, resuming=self._resuming
                )
            return tid

        def clear_checkpoint_on_success(self, ticker, asof, asset_type="stock", portfolio=None):
            # Upstream calls this before the desktop evidence files are saved.
            # Defer deletion so a failed export can resume without new inference.
            self._desktop_pending_clear = (ticker, asof, asset_type, portfolio)

        def __init__(self, *args, **kwargs):
            from uuid import uuid4

            from desktop.budget import backtest_config

            if "config" in kwargs:
                kwargs["config"] = backtest_config(kwargs["config"])
            super().__init__(*args, **kwargs)
            self._desktop_base_config = copy.deepcopy(self.config)
            self._desktop_identity = self.resolve_instrument_context
            # A resumed sweep may skip every cell and still settle old entries.
            # Configure Memory before any propagate(), including its paid cap.
            self._desktop_counter = TokenUsage()
            self._desktop_runtime = (
                Runtime(self.config, preflight=True)
                if self.config.get("desktop_usage", {}).get("enabled")
                or self.config.get("desktop_budget", {}).get("enabled")
                else None
            )
            self._desktop_settlements = []
            self._desktop_settlement_pass = uuid4().hex
            apply_role_models(
                self,
                self.config.get("desktop_role_models", {}),
                [self._desktop_counter],
                runtime=self._desktop_runtime,
            )

        def propagate(self, ticker, asof, asset_type="stock", portfolio=None):
            self._desktop_pending_clear = None
            self._desktop_pending_record = None
            self.config = copy.deepcopy(self._desktop_base_config)
            self.resolve_instrument_context = self._desktop_identity
            counter = TokenUsage()
            callbacks = [counter]
            self.callbacks = callbacks
            quant, runtime, portfolio, _ = prepare(
                self, ticker, asof, portfolio, self.config, callbacks, emit,
                report_library=cfg.get("results_dir"),
            )
            self._desktop_counter, self._desktop_runtime = counter, runtime
            from tradingagents.dataflows.config import run_config

            with (
                vietnam.vendor_scope(quant, self.config["data_cache_dir"]),
                run_config(self.config),
            ):
                result = super().propagate(ticker, asof, asset_type, portfolio=portfolio)
            # Original reports/scoring remain; these are supporting audit files.
            from tradingagents.dataflows.symbols import safe_ticker_component

            folder = (
                Path(self.config["results_dir"]) / "evidence" / safe_ticker_component(ticker) / asof
            )
            folder.mkdir(parents=True, exist_ok=True)
            with report_publication(folder, None):
                extra = artifacts(
                    folder, quant, runtime, counter, None, "backtest/" + ticker + "/" + asof
                )
                backtest_report(folder, ticker, result[0], self.run_settings(), self.config, extra)
            if self._desktop_pending_record:
                super().record_decision(*self._desktop_pending_record)
            if self._desktop_pending_clear:
                super().clear_checkpoint_on_success(*self._desktop_pending_clear)
            if runtime and runtime._checkpoint:
                runtime._checkpoint.clear()
            return result

        def settle_pending(self, ticker):
            from dataclasses import asdict

            result = super().settle_pending(ticker)
            self._desktop_settlements.append({"ticker": ticker, **asdict(result)})
            runtime = self._desktop_runtime
            payload = {
                "pass_id": self._desktop_settlement_pass,
                "scope": "Current model counter includes the last cell plus final settlement; settlement only if all cells were skipped. Complements per-cell usage files, do not sum them twice.",
                "settlements": self._desktop_settlements,
                "settlement_price_evidence": list(price_receipts or []),
                "usage": self._desktop_counter.summary(),
                "roles": runtime.stats if runtime else {},
                "paid_budget": runtime.paid_budget.summary() if runtime else None,
            }
            folder = Path(self.config["results_dir"]) / "evidence"
            vietnam.write_json(folder / "memory-settlement.json", payload)
            vietnam.write_json(
                folder / "settlement" / (self._desktop_settlement_pass + ".json"), payload
            )
            return result

    backtest.TradingAgentsGraph = Graph
    try:
        with vietnam.settlement_scope(cfg) as price_receipts:
            yield
    finally:
        backtest.TradingAgentsGraph = original
