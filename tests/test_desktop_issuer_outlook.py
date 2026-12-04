from datetime import datetime

import pytest

from desktop import issuer_outlook as outlook


def _row(title, day):
    return (
        "var item = {\n"
        f"\ttitle: formatTitle('{title}'),\n"
        f"\tpublishdate: '{day}',\n"
        "};\n"
        "tempData.push(item);\n"
    )


TITLE = "CBTT Báo cáo tài chính riêng lẻ và hợp nhất giữa niên độ Quý IV năm 2026"
NOW = datetime.fromisoformat("2026-12-04T11:00:00+07:00")
HTML = (
    "<title>Lịch sự kiện</title>\n"
    + _row(TITLE, "29/01/2027")
    + _row("Ngày đăng ký cuối cùng thực hiện phát hành cổ phiếu để trả cổ tức", "09/12/2026")
    + _row("CBTT Báo cáo tài chính Quý III năm 2026", "30/10/2026")
    + _row(TITLE, "25/12/2026")  # A Q4 results event cannot precede quarter end.
)


def test_calendar_identifies_only_upcoming_completed_period_financial_releases(tmp_path, monkeypatch):
    observed = outlook.parse_calendar(HTML.encode(), NOW, "2026-12-04")
    event, = observed["events"]
    assert event["scheduled_date"] == "2027-01-29" and event["fiscal_period"] == "2026-Q4"
    assert event["status"] == "scheduled" and "published" not in event
    assert observed["rows_reviewed"] == 4
    same_day = datetime.fromisoformat("2027-01-29T08:00:00+07:00")
    assert outlook.parse_calendar(HTML.encode(), same_day, "2027-01-29")["events"] == [event]
    with pytest.raises(ValueError, match="calendar observation|requires an observation"):
        outlook.parse_calendar(HTML.encode(), NOW, "2026-12-03")
    with pytest.raises(ValueError, match="Conflicting"):
        outlook.parse_calendar((HTML + _row(TITLE, "01/02/2027")).encode(), NOW, "2026-12-04")

    def no_network(*_args, **_kwargs):
        pytest.fail("An older date should not fetch a later calendar.")

    monkeypatch.setattr(outlook.requests, "get", no_network)
    following_day = datetime.fromisoformat("2026-12-05T11:00:00+07:00")
    assert outlook.load_calendar("2026-12-03", tmp_path, now=following_day)["status"] == "withheld"
    cache = tmp_path / "issuer-events" / "BID_2026-12-04.json"
    outlook.write_json(cache, observed)
    assert outlook.load_calendar("2026-12-04", tmp_path, now=following_day) == observed


def test_verified_issuer_plan_uses_only_matching_npl_basis_and_keeps_consensus_unknown(tmp_path, monkeypatch):
    receipts = []
    monkeypatch.setattr(outlook, "verified_document", lambda source, *_a, **_kw: receipts.append(source))
    monkeypatch.setattr(
        outlook, "load_calendar", lambda *_a, **_kw: outlook.parse_calendar(HTML.encode(), NOW, "2026-12-04"),
    )
    metrics = {
        "bank_issuer_npl_ratio": {"value": 0.0185, "asof": "2026-09-30"},
        "total_assets": {"value": 3_493_270_820_000_000, "asof": "2026-Q3 public:2026-10-30"},
    }
    assert "issuer_plan" not in outlook.load("BID", "2026-04-23", tmp_path, metrics)
    assert not receipts
    result = outlook.load("BID", "2026-12-04", tmp_path, metrics)
    assert "npl_comparison" not in result["issuer_plan"]
    metrics["bank_issuer_npl_circular31_bank_only"] = {
        "value": 0.0158, "asof": "2026-09-30", "published": "2026-11-11", "source": "https://bidv.com.vn/",
    }
    current = outlook.load("BID", "2026-12-04", tmp_path, metrics)
    assert current["issuer_plan"]["npl_comparison"]["headroom_bps"] == 2
    assert current["issuer_plan"]["asset_comparison"]["observed_growth_ytd"] == pytest.approx(0.04877, abs=1e-5)
    assert current["issuer_plan"]["pretax_profit_target"] is None
    assert current["consensus"]["eps"] is None and current["consensus"]["status"] == "unavailable"
    appendix = outlook.report(current)
    assert "2027-01-29" in appendix and "2 điểm cơ bản" in appendix
