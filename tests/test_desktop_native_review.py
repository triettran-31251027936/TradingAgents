"""Typed native research handoff through to the same paper approval store."""

import json

import pytest

from desktop import bridge, native_review, odd_lot_quotes, practice, vietnam
from desktop.runtime_models import TokenUsage
from tests.test_desktop_bid_execution import set_clock, snapshot


def test_desktop_analysis_dispatches_to_native_with_the_opt_in(monkeypatch):
    opts = {"save": True, "html": False, "show": False}
    cfg = {"desktop_vietnam": {"enabled": True}}
    monkeypatch.setenv("TRADINGAGENTS_ANALYSIS_ENGINE", "native")
    monkeypatch.setattr(bridge, "config", lambda: cfg)
    monkeypatch.setattr(
        bridge,
        "_analysis_request",
        lambda payload, settings: (opts, "BID.VN", [], "stock", None, "2026-12-08"),
    )

    def run(ticker, day, settings, *, html, emit):
        assert (ticker, day, settings, html) == ("BID.VN", "2026-12-08", cfg, False)
        return {"rating": "Hold"}

    monkeypatch.setattr(native_review, "analyze", run)
    assert bridge.dispatch("analyze", {}) == {"rating": "Hold"}


def stream(question, *, omit=None, truncated=None):
    events = [
        ("turn.started", None, {"question": question}),
        ("agent.started", "t1.main", {"agent": "main"}),
    ]
    for role in native_review.SPECIALISTS:
        key = f"t1.{role}.1"
        events.extend(
            [
                (
                    "agent.started",
                    key,
                    {"agent": role, "provider": "codex-cli", "model": "fixture"},
                ),
                (
                    "model.step.completed",
                    key,
                    {"finish": "length" if role == truncated else "stop"},
                ),
                (
                    "agent.capped" if role == omit else "agent.completed",
                    key,
                    {"report": f"{role} evidence for BID [e1]."},
                ),
            ]
        )
    answer = "BID quote and risk synthesis [e1]."
    events.extend(
        [
            ("model.step.completed", "t1.main", {"finish": "length" if truncated == "main" else "stop"}),
            ("agent.completed", "t1.main", {"report": answer}),
            (
                "turn.completed",
                None,
                {"answer": answer, "sources": [{"tool": "quote"}], "usage": {}},
            ),
        ]
    )
    return [
        json.dumps(
            {
                "v": 1,
                "seq": seq,
                "session": "native-bid-test",
                "turn": "t1",
                "run": key,
                "parent": "t1.main" if key and key != "t1.main" else None,
                "event": {"type": kind, **data},
            }
        )
        for seq, (kind, key, data) in enumerate(events)
    ]


def quantitative(day, quote_day, close):
    q = snapshot(day, quote_day, close)
    q.update(
        company_name="BID public test fixture",
        news_coverage={
            "status": "available",
            "start_date": day,
            "end_date": day,
            "pages_received": 1,
            "ticker_items_retained": 1,
        },
        insider_dealings={
            "status": "available",
            "asof": day,
            "first_observed_at": day,
            "source_url": "https://example.test/insider",
            "source_page": "https://example.test/insider",
            "retrieved_count": 1,
            "source_total": 1,
            "records": [
                {
                    "source_announcement_date": day,
                    "stage": "result_reported",
                    "reported_result_end": day,
                    "actor_scope": "insider",
                    "reported_buy": 100,
                    "reported_sell": 0,
                    "mechanism": "unspecified",
                }
            ],
        },
        statements={
            kind: {
                "fields": {"a": "amount"},
                "quarters": [{"publicDate": day, "a": 1}],
                "years": [],
            }
            for kind in ("income", "balance", "cash")
        },
    )
    q["metrics"].update(rsi={"value": 50}, macd={"value": 0.01})
    q["stock_actions"]["records"] = [
        {
            **record,
            "quote_date": quote_day,
            "quote_session_relative_to_ex_date": "before_ex_date"
            if quote_day < record["ex_date"]
            else "on_or_after_ex_date",
        }
        for record in q["stock_actions"]["records"]
    ]
    for metric in q["metrics"].values():
        metric.setdefault("asof", quote_day)
        metric.update(unit="fixture", formula="Test metric", source="Test snapshot")
    return q


def test_native_review_refuses_capped_handoffs_before_model():
    with pytest.raises(ValueError, match="completed reports for risk"):
        native_review.read_research(stream("BID", omit="risk"), "BID")
    with pytest.raises(ValueError, match="does not match"):
        native_review.read_research(stream("VIC"), "BID")


@pytest.mark.parametrize(
    "quote_day,expected,truncated",
    [
        ("2026-12-08", "PROPOSED", None),
        ("2026-12-07", "BLOCKED", None),
        ("2026-12-08", "BLOCKED", "equity"),
        ("2026-12-08", "BLOCKED", "main"),
    ],
)
def test_native_bid_decision_uses_local_sizing_and_separate_approval(
    tmp_path, monkeypatch, quote_day, expected, truncated
):
    day = "2026-12-08"
    set_clock(monkeypatch, [day + "T16:20:00+07:00"])
    monkeypatch.setattr(odd_lot_quotes, "observe", lambda *_args, **_kw: None)
    store = practice.PracticeStore(tmp_path / "practice")
    original = store.snapshot()
    q = quantitative(day, quote_day, 25_000)
    assert vietnam.portfolio_buy_coverage(q)["meets_minimum"]

    incomplete_role = (
        "TradingAgents Synthesis" if truncated == "main" else native_review.SPECIALISTS.get(truncated)
    )

    class FixtureModel:
        def with_structured_output(self, schema, **_):
            assert schema is native_review.NativeTradeSignal
            return self

        def invoke(self, value, config=None):
            system, user = value
            assert "CANONICAL QUANTITATIVE EVIDENCE" in system.content
            assert "PAPER EXECUTION SIZING" not in system.content
            assert "risk evidence for BID" in user.content
            assert "equity evidence for BID" in user.content
            assert str(original["cash"]) not in user.content
            if incomplete_role:
                assert f'"{incomplete_role}": "output_token_limit"' in user.content
            else:
                assert '"incomplete_reports": {}' in user.content
            return native_review.NativeTradeSignal(
                rating="Overweight",
                executive_summary="Fixture",
                investment_thesis="Fixture",
                action="Buy",
                allocation_fraction=1,
                limit_price=25_000,
                execution_rationale="Fixture bid",
                data_gaps=[],
            )

    report = tmp_path / "report"
    report.mkdir()
    cfg = {
        "data_cache_dir": str(tmp_path / "cache"),
        "results_dir": str(tmp_path),
        "output_language": "Vietnamese",
        "desktop_usage": {"cache_enabled": False},
    }
    result = native_review.publish(
        report,
        q,
        native_review.read_research(stream("BID", truncated=truncated), "BID"),
        cfg,
        model=FixtureModel(),
        spec={"provider": "codex_cli", "model": "fixture"},
        usage=TokenUsage(),
        store=store,
        report_id="reports/bid-test/complete_report.md",
    )
    assert result["decision"]["execution"]["quantity"] == 100
    assert result["rating"] == "Overweight"
    assert result["paper_proposal"]["status"] == expected
    assert result["handoffs"]["Portfolio Manager"]["input_verified"]
    assert "TradingAgents v1.0.3" in (report / "complete_report.md").read_text()
    assert "Tín hiệu nghiên cứu" in (report / "complete_report.html").read_text()
    assert "· Buy" in (report / "5_portfolio/decision.md").read_text()
    assert (
        json.loads((report / "integration.json").read_text())["native_research"]["session"]
        == "native-bid-test"
    )
    assert not (report / ".publishing").exists()
    after = store.snapshot()
    assert after["cash"] == original["cash"] == 3_000_000 and after["positions"] == {}
    if expected == "PROPOSED":
        proposal = result["paper_proposal"]
        assert proposal["human_approval_required"]
        with pytest.raises(ValueError, match="(?i)xác nhận"):
            store.approve(proposal["id"], proposal["preview_hash"], {})
        assert store.snapshot()["orders"][0]["approved_at"] is None
    elif incomplete_role:
        assert result["report_quality"]["incomplete_roles"] == {incomplete_role: "output_token_limit"}
        assert result["report_quality"]["required_outputs_complete"] is False
        assert incomplete_role in result["paper_proposal"]["reason"]
        assert incomplete_role in (report / "complete_report.md").read_text()
        assert not after["orders"]
        if truncated == "equity":
            monkeypatch.setattr(bridge, "config", lambda: cfg)
            payload = bridge.dispatch("report", {"id": "report/complete_report.md"})
            section = next(part for part in payload["sections"] if part["name"] == incomplete_role)
            assert "Báo cáo bị cắt ở giới hạn token" in section["html"]
    else:
        assert "không hưởng quyền" in result["paper_proposal"]["reason"]
        assert not after["orders"]


def test_missing_macro_explains_context_failure_without_exposing_provider_output():
    lines = []
    for line in stream("BID", omit="macro"):
        row = json.loads(line)
        if row["event"]["type"] == "agent.capped":
            row["event"] = {"type": "agent.failed", "error": {"kind": "context", "message": "private"}}
        lines.append(json.dumps(row))
    with pytest.raises(ValueError, match="macro .*giới hạn ngữ cảnh") as caught:
        native_review.read_research(lines, "BID")
    assert "private" not in str(caught.value)


@pytest.mark.parametrize("ticker,asset,save,engine,expected", [
    ("BID.VN", "stock", True, "auto", "native"),
    ("BID.VN", "stock", False, "auto", "classic"),
    ("AAPL", "stock", True, "auto", "classic"),
    ("BTC", "crypto", True, "auto", "classic"),
    ("BID.VN", "stock", True, "classic", "classic"),
])
def test_desktop_engine_selection(monkeypatch, ticker, asset, save, engine, expected):
    monkeypatch.setattr(bridge, "config", lambda: {"desktop_vietnam": {"enabled": True}})
    monkeypatch.setattr(bridge, "_analysis_request", lambda *_: (
        {"save": save, "show": True, "html": True}, ticker, [], asset, None, "2026-12-08"
    ))
    monkeypatch.setattr(bridge, "analyze", lambda *_: {"engine": "classic"})
    monkeypatch.setattr(native_review, "analyze", lambda *a, **k: {"engine": "native"})
    result = bridge.dispatch("analyze", {"analysis_engine": engine})
    assert result["engine"] == expected
    if expected == "native":
        assert result["show"] is True
