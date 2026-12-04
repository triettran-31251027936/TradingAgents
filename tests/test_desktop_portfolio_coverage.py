import hashlib
import json

import pytest
from langchain_core.messages import HumanMessage

from desktop import bridge, integration, issuer_governance, vietnam
from desktop.runtime_models import ExecutablePortfolioDecision, Runtime, TokenUsage


def test_bare_vietnamese_watchlist_and_vnd_positions_share_canonical_symbols(tmp_path):
    directory = tmp_path / "vietnam" / "symbols.json"
    vietnam.write_json(
        directory,
        {
            "data": [
                {"symbol": symbol, "type": "STOCK", "board": "HSX"}
                for symbol in ("VCB", "BID", "VHM", "VIC")
            ]
        },
    )
    cfg = {"desktop_vietnam": {"enabled": True}, "data_cache_dir": str(tmp_path)}
    assert bridge.desktop_symbols(
        ["VCB", "BID.VN", "VHM", "VIC", "US:VIC", "US:SPY"], "stock", cfg
    ) == ["VCB.VN", "BID.VN", "VHM.VN", "VIC.VN", "VIC", "SPY"]
    ticker, _, _, portfolio = bridge.inputs(
        {
            "ticker": " VCB ",
            "portfolio": {
                "currency": "VND",
                "positions": [
                    {"ticker": "vcb", "quantity": 10},
                    {"ticker": "VHM.VN", "quantity": 20},
                ],
            },
        },
        cfg,
    )
    assert ticker == "VCB.VN"
    assert portfolio.position_in(ticker).quantity == 10
    assert [p.ticker for p in portfolio.positions] == ["VCB.VN", "VHM.VN"]
    with pytest.raises(ValueError, match="Không tìm thấy VCD"):
        bridge.inputs({"ticker": "VCD"}, cfg)


def test_unavailable_directory_does_not_route_a_bare_ticker_to_another_market(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(vietnam, "listed_symbols", lambda *args, **kwargs: [])
    cfg = {"desktop_vietnam": {"enabled": True}, "data_cache_dir": str(tmp_path)}
    with pytest.raises(ValueError, match="Không xác minh được danh sách niêm yết"):
        bridge.inputs({"ticker": "VCB"}, cfg)
    assert bridge.inputs({"ticker": "VCB.VN"}, cfg)[0] == "VCB.VN"
    assert bridge.inputs({"ticker": "US:SPY"}, cfg)[0] == "SPY"


def test_missing_dated_inputs_cannot_generate_a_buy_or_enter_paper_account(tmp_path):
    day = "2026-12-01"
    evidence = {
        "ticker": "VCB.VN",
        "analysis_date": day,
        "fingerprint": "synthetic",
        "prices": [{"date": day}],
        "metrics": {
            name: {"value": 1}
            for name in (
                "close",
                "adv20",
                "rsi",
                "macd",
                "volatility20_annual",
                "historical_var95_1d",
            )
        },
        "missing": [],
        "warnings": [],
        "basis": [],
        "sources": [],
        "statements": {
            kind: {
                "fields": {"a": "value"},
                "quarters": [
                    {"publicDate": "2026-12-02", "a": 1},  # after cutoff
                ],
            }
            for kind in ("income", "balance", "cash")
        },
        "news_coverage": {"status": "unavailable", "start_date": "2026-11-24", "end_date": day},
        "insider_dealings": {
            "status": "available", "asof": day, "first_observed_at": "2026-12-02",
            "source_page": "https://example.test/insider",
        },
    }
    decision = ExecutablePortfolioDecision.model_validate(
        {
            "rating": "Buy",
            "executive_summary": "Buy",
            "investment_thesis": "Synthetic",
            "execution": {
                "action": "Buy",
                "quantity": 1,
                "limit_price": 50000,
                "rationale": "Synthetic",
                "data_gaps": [],
            },
        }
    )
    runtime = Runtime({"data_cache_dir": str(tmp_path)}, quant=evidence)
    messages = runtime.prompt([HumanMessage(content="Synthetic portfolio input")], "Portfolio Manager")
    effective = runtime._capture("Portfolio Manager", decision, value=messages)
    assert effective.rating == "Hold"
    assert effective.execution.model_dump()["action"] == "Hold"
    assert len(effective.execution.data_gaps) == 5

    class UnreachableStore:
        def proposal(self, *args, **kwargs):
            pytest.fail("A data-blocked report reached order creation")

    result = integration.artifacts(
        tmp_path, evidence, runtime, TokenUsage(), UnreachableStore(), "test"
    )
    assert not result["buy_coverage"]["meets_minimum"]
    assert result["paper_proposal"]["status"] == "NO_ORDER"
    assert result["decision"]["execution"]["data_gaps"] == result["buy_coverage"]["missing"]
    assert json.loads((tmp_path / "decision.json").read_text())["execution"]["quantity"] == 0

    # Even an unfiltered Buy from a restored decision cannot get to the ledger.
    runtime.decision = decision.model_dump(mode="json")
    result = integration.artifacts(
        tmp_path, evidence, runtime, TokenUsage(), UnreachableStore(), "test"
    )
    assert result["paper_proposal"]["status"] == "BLOCKED"
    assert "Không đủ dữ liệu" in result["paper_proposal"]["reason"]

    for section in evidence["statements"].values():
        section["quarters"][0]["publicDate"] = "2026-11-01"
    evidence["news_coverage"].update(
        status="empty_sample",
        pages_received=1,
        provider_last_page_reached=True,
    )
    evidence["insider_dealings"].update(
        first_observed_at="2026-12-01T08:00:00+07:00",
        source_url="https://example.test/",
        retrieved_count=1,
        source_total=1,
        records=[{
            "source_announcement_date": "2024-01-10",
            "stage": "undated_result", "actor_scope": "other_or_unknown",
        }],
    )
    assert not vietnam.portfolio_buy_coverage(evidence)["meets_minimum"]
    evidence["insider_dealings"]["records"][0]["source_announcement_date"] = "2026-11-30"
    assert vietnam.portfolio_buy_coverage(evidence)["meets_minimum"]
    messages = runtime.prompt([HumanMessage(content="Synthetic portfolio input")], "Portfolio Manager")
    assert runtime._capture("Portfolio Manager", decision, value=messages).execution.action == "Buy"

    evidence["news_coverage"].update(status="available", items_retained=1, ticker_items_retained=0)
    assert not vietnam.portfolio_buy_coverage(evidence)["meets_minimum"]
    evidence["news_coverage"]["ticker_items_retained"] = 1
    assert vietnam.portfolio_buy_coverage(evidence)["meets_minimum"]


def test_governance_filing_withholds_future_publication_and_changed_pdf(tmp_path, monkeypatch):
    body = b"%PDF synthetic receipt"
    annual_body = b"%PDF annual receipt"
    annual, half = issuer_governance.DOCS["BID"]
    annual = {**annual, "sha256": hashlib.sha256(annual_body).hexdigest()}
    doc = {**half, "sha256": hashlib.sha256(body).hexdigest()}
    monkeypatch.setitem(issuer_governance.DOCS, "BID", (annual, doc))
    folder = tmp_path / "issuer-governance"
    folder.mkdir()
    path = folder / (doc["sha256"] + ".pdf")
    path.write_bytes(body)
    (folder / (annual["sha256"] + ".pdf")).write_bytes(annual_body)
    assert issuer_governance.load("BID", "2026-01-29", tmp_path, session=object()) == ([], [])
    receipts, warnings = issuer_governance.load("BID", "2026-07-29", tmp_path, session=object())
    assert len(receipts) == 1 and receipts[0]["period_end"] == "2025-12-31" and not warnings
    receipts, warnings = issuer_governance.load("BID", "2026-07-30", tmp_path, session=object())
    receipt = receipts[1]
    assert len(receipts) == 2 and not warnings
    assert receipt["period_end"] == "2026-06-30" and receipt["reported_transactions"] == 0
    assert issuer_governance.uncovered_periods(receipts, "2025-12-02", "2026-12-02") == [
        {"start": "2026-07-01", "end": "2026-12-02"},
    ]

    class ReplacedPdf:
        url = doc["url"]

        def get(self, url, **kwargs):
            assert url == self.url
            return self

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def raise_for_status(self):
            pass

        def iter_content(self, _):
            yield b"%PDF replaced file"

    path.write_bytes(b"%PDF changed cache")
    receipts, warnings = issuer_governance.load("BID", "2026-07-30", tmp_path, session=ReplacedPdf())
    assert len(receipts) == 1 and receipts[0]["period_end"] == "2025-12-31"
    assert len(warnings) == 1 and "differs from the verified edition" in warnings[0]


@pytest.mark.parametrize("fault", [None, "issuer_partial", "candidate", "transfer", "stale", "archive_gap"])
def test_complete_bounded_empty_insider_sample_can_support_assessment(fault, tmp_path, monkeypatch):
    from desktop.issuer_disclosures import BIDV_INDEX

    day, start, ticker = "2026-12-03", "2025-12-03", "BID.VN"
    stamp = day + "T08:23:54+07:00"
    vsdc = "https://vsdc.vn/vi/s-detail/2015"
    filings = [
        {**record, "status": "verified"} for record in issuer_governance.DOCS["BID"]
    ]
    index = {
        "status": "observed", "asof": day, "ticker": ticker, "observed_at": stamp,
        "source_url": BIDV_INDEX, "source_sha256": "a" * 64, "window_start": start,
        "window_end": day, "oldest_index_publication": "2025-11-22",
        "window_record_count": 1, "window_publications": [{"published": day}],
        "candidate_notice_count": 0, "candidate_notices": [],
    }
    transfers = {
        "status": "available", "source_url": vsdc, "published_window_start": start,
        "observed_at": stamp, "warnings": [], "records": [],
    }
    insider = {
        "ticker": ticker, "asof": day, "status": "available", "source_url": "https://cafef.vn/",
        "first_observed_at": stamp, "retrieved_at": stamp, "retrieved_count": 1, "source_total": 1,
        "records": [{"source_announcement_date": "2024-01-10"}], "issuer_period_reports": filings,
        "issuer_disclosure_index": index, "vsdc_transfers": transfers,
    }
    if fault == "issuer_partial":
        index["status"] = "partial"
    elif fault == "candidate":
        index["candidate_notice_count"] = 1
    elif fault == "transfer":
        transfers["records"] = [{"published": day}]
    elif fault == "stale":
        transfers["observed_at"] = "2026-12-02T21:00:00+07:00"
    elif fault == "archive_gap":
        filings.pop(0)
    evidence = {
        "ticker": ticker, "analysis_date": day, "prices": [{"date": "2026-12-02"}],
        "insider_dealings": insider,
        "share_registry": {"ticker": ticker, "status": "available", "source_url": vsdc},
        "metrics": {
            name: {"value": 1} for name in (
                "close", "adv20", "rsi", "macd", "volatility20_annual", "historical_var95_1d",
            )
        },
        "statements": {
            kind: {"fields": {"a": "amount"}, "quarters": [{"publicDate": "2026-10-30", "a": 1}]}
            for kind in ("income", "balance", "cash")
        },
        "news_coverage": {
            "status": "empty_sample", "start_date": "2026-11-26", "end_date": day,
            "pages_received": 1, "provider_last_page_reached": True,
        },
    }
    coverage = vietnam.portfolio_buy_coverage(evidence)
    assert coverage["meets_minimum"] == (fault is None)
    assert coverage["insider_window"]["verified_empty_public_sample"] == (fault is None)
    if fault is None:
        assert coverage["insider_window"]["issuer_report_gaps"] == [{"start": "2026-07-01", "end": day}]
        assert coverage["limitations"] and not coverage["missing"]
    else:
        assert len(coverage["missing"]) == 1 and "Nội bộ" in coverage["missing"][0]

    # The previous policy rejected this sample for having zero recent notices.
    evidence["fingerprint"] = vietnam.digest(evidence)
    snapshot = tmp_path / "quantitative.json"
    vietnam.write_json(snapshot, evidence)
    report = tmp_path / "complete_report.md"
    report.write_text("# Trading Analysis Report: BID.VN")
    saved = {
        "buy_coverage": {"meets_minimum": False, "insider_window": {"end": day}},
        "quantitative": {"ticker": ticker},
        "decision": {"execution": {"action": "Hold", "quantity": 0}},
        "paper_proposal": {"status": "BLOCKED"},
    }
    sidecar = tmp_path / "integration.json"
    vietnam.write_json(sidecar, saved)
    original = sidecar.read_bytes(), snapshot.read_bytes(), report.read_bytes()
    monkeypatch.setattr(bridge, "config", lambda: {"results_dir": str(tmp_path)})
    response = bridge.dispatch("report", {"id": report.name})["integration"]
    review = response.pop("buy_coverage_review", None)
    assert response == saved
    assert (sidecar.read_bytes(), snapshot.read_bytes(), report.read_bytes()) == original
    if fault is None:
        assert review == {"analysis_date": day, "coverage": coverage}
        saved["buy_coverage"]["policy_version"] = vietnam.PORTFOLIO_COVERAGE_VERSION
        assert bridge.report_coverage_review(tmp_path, saved) is None
        del saved["buy_coverage"]["policy_version"]
        evidence["ticker"] = "VCB.VN"
        vietnam.write_json(snapshot, evidence)
        assert bridge.report_coverage_review(tmp_path, saved) is None
    else:
        assert review is None

def test_bid_depreciation_requires_published_sources_and_the_matching_financial_period(tmp_path, monkeypatch):
    from desktop import depreciation_notes

    observed = []
    monkeypatch.setattr(
        depreciation_notes, "verified_document", lambda source, *_args, **_kw: observed.append(source["sha256"])
    )
    book = {"income": {"quarters": [{"yearReport": 2026, "lengthReport": 3}]}}
    assert depreciation_notes.load("BID", "2026-10-29", tmp_path, book) is None
    assert depreciation_notes.load("ACB", "2026-10-30", tmp_path, book) is None
    assert not observed
    record = depreciation_notes.load("BID", "2026-10-30", tmp_path, book)
    assert len(observed) == 3 and record["asof"] == "2026-09-30"
    assert record["value"] == 1_396_525_000_000
    assert len({r["period_end"] for r in record["inputs"]}) == 3
    assert "direct cash-flow statement does not report" in record["formula"]
    book["income"]["quarters"][0]["lengthReport"] = 4
    assert depreciation_notes.load("BID", "2027-01-30", tmp_path, book) is None
    assert len(observed) == 3


def test_bid_capital_and_ownership_use_independent_verified_filings(tmp_path, monkeypatch):
    from desktop import bank_metrics

    latest = {"balance_period": [2026, 3]}
    requested = []

    def verify(filing, *_args, **_kwargs):
        requested.append(filing)

    monkeypatch.setattr(bank_metrics, "verified_document", verify)
    load = bank_metrics.bid_capital_and_ownership
    assert load("VCB", "2026-12-04", tmp_path, latest) == ({}, [], [])
    assert load("BID", "2026-12-04", tmp_path, {"balance_period": [2026, 4]}) == ({}, [], [])
    assert load("BID", "2026-10-29", tmp_path, latest) == ({}, [], [])
    assert not requested
    early, _, _ = load("BID", "2026-11-10", tmp_path, latest)
    assert len(early) == 3 and len(requested) == 1
    assert all(m["source"].endswith("#page=10") for m in early.values())
    assert sum(m["value"] for m in early.values()) == pytest.approx(1)
    current, sources, errors = load("BID", "2026-12-04", tmp_path, latest)
    assert len(current) == 8 and len(sources) == 2 and not errors
    assert current["bank_issuer_car_consolidated"]["value"] == 0.1013
    assert current["bank_issuer_tier1_ratio"]["value"] == 0.0714
    assert current["bank_issuer_npl_circular31_bank_only"]["value"] == 0.0158
    assert all(m["asof"] == "2026-09-30" for m in current.values())

    def fail_call(filing, *_args, **_kwargs):
        if filing == bank_metrics.BID_EARNINGS_CALL_Q3_2026:
            raise ValueError("Source edition changed")

    monkeypatch.setattr(bank_metrics, "verified_document", fail_call)
    partial, sources, errors = load("BID", "2026-12-04", tmp_path, latest)
    assert partial == early and len(sources) == len(errors) == 1


def test_vcb_depreciation_uses_fy_and_two_same_basis_nine_month_columns(tmp_path, monkeypatch):
    from desktop import depreciation_notes

    documents = []
    monkeypatch.setattr(
        depreciation_notes, "verified_document", lambda source, *_args, **_kw: documents.append(source)
    )
    book = {"income": {"quarters": [{"yearReport": 2026, "lengthReport": 3}]}}
    assert depreciation_notes.load("VCB", "2026-10-29", tmp_path, book) is None
    assert not documents
    result = depreciation_notes.load("VCB", "2026-12-02", tmp_path, book)
    assert result["value"] == 1_794_766_000_000 and result["asof"] == "2026-09-30"
    assert len(documents) == 2 and len(result["inputs"]) == 3
    assert [item["coefficient"] for item in result["inputs"]] == [1, -1, 1]
    assert result["inputs"][1]["comparison_corroboration"]
