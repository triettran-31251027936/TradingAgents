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
    from desktop import analyst_forecasts

    receipts = []
    monkeypatch.setattr(analyst_forecasts, "verified_document", lambda *_a, **_kw: None)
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
    assert "Dự phóng BID từ các công ty chứng khoán" in appendix


def test_broker_forecasts_respect_public_date_share_basis_and_q3_scope(tmp_path, monkeypatch):
    from desktop import analyst_forecasts as brokers

    checked = []
    monkeypatch.setattr(brokers, "verified_document", lambda row, *_a, **_kw: checked.append(row["firm"]))
    right = {"published": "2026-12-01T09:53:38+07:00", "record_date": "2026-12-09",
             "issued": 179636, "held": 1_000_000, "url": "https://vsdc.vn/ad/203357"}
    earlier = brokers.load("2026-12-01", tmp_path, [right])
    assert checked == ["SHS", "ACBS", "Shinhan"]  # The KAFI mirror went public 02/12.
    assert earlier["post_q3_pretax_profit_range"]["2027"]["count"] == 2
    current = brokers.load("2026-12-04", tmp_path, [right])
    assert current["status"] == "available" and len(current["records"]) == 4
    assert current["post_q3_pretax_profit_range"]["2027"] == {
        "count": 3, "firms": ["KAFI", "SHS", "ACBS"], "min_vnd": 43_875_000_000_000,
        "median_vnd": 45_968_000_000_000, "max_vnd": 46_487_000_000_000,
    }
    acbs = next(row for row in current["records"] if row["firm"] == "ACBS")
    shs = next(row for row in current["records"] if row["firm"] == "SHS")
    shinhan = next(row for row in current["records"] if row["firm"] == "Shinhan")
    assert acbs["later_share_distributions"][0]["new_shares_per_existing_share"] == 0.179636
    assert acbs["target_vnd"] == 36_400 and acbs["annual"]["2027"]["eps_vnd"] == 4172
    assert "eps_vnd" not in shs["annual"]["2027"] and not shinhan["published_after_q3_filing"]
    assert "17,9636%" in brokers.report(current)

    def reject_one(row, *_a, **_kw):
        if row["firm"] == "KAFI":
            raise ValueError("Changed published edition")

    monkeypatch.setattr(brokers, "verified_document", reject_one)
    partial = brokers.load("2026-12-04", tmp_path, [])
    assert partial["status"] == "partial" and len(partial["warnings"]) == 1
    assert partial["post_q3_pretax_profit_range"]["2027"]["count"] == 2
