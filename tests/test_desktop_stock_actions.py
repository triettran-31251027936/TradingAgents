from datetime import datetime

import pytest

from desktop import practice, stock_actions
from desktop.vietnam import TZ


def test_verified_exchange_ex_date_is_distinct_from_record_date(tmp_path, monkeypatch):
    checked = []
    monkeypatch.setattr(stock_actions, "verified_document", lambda doc, *_a, **_kw: checked.append(doc))
    rights = {"upcoming_stock_rights": {"records": [{
        "record_date": "2026-12-09",
        "issued": 179_636,
        "held": 1_000_000,
        "capitalization": False,
        "url": "https://vsdc.vn/ad/203357",
        "sha256": "source",
        "published": "2026-12-01T09:53:38+07:00",
    }]}}
    earlier = datetime(2026, 12, 3, 8, 24, tzinfo=TZ)
    today = datetime(2026, 12, 4, 18, tzinfo=TZ)
    assert stock_actions.load("VCB.VN", "2026-12-04", "2026-12-04", today, tmp_path, rights) is None
    assert stock_actions.load("BID.VN", "2026-12-03", "2026-12-02", earlier, tmp_path, rights) is None
    assert stock_actions.load("BID.VN", "2026-12-02", "2026-12-02", today, tmp_path, rights) is None
    assert checked == []

    data = stock_actions.load("BID.VN", "2026-12-04", "2026-12-04", today, tmp_path, rights)
    row, = data["records"]
    assert row["ex_date"] == "2026-12-08"
    assert row["record_date"] == "2026-12-09"
    assert row["quote_session_relative_to_ex_date"] == "before_ex_date"
    assert row["vsdc_matches"][0]["url"] == "https://vsdc.vn/ad/203357"
    assert "17,9636%" in stock_actions.report(data)
    assert stock_actions.ex_date_crossed(data, "BID.VN", "2026-12-07", "2026-12-04") is None
    assert stock_actions.ex_date_crossed(data, "BID.VN", "2026-12-08", "2026-12-07") == "2026-12-08"
    assert stock_actions.ex_date_crossed(data, "BID.VN", "2026-12-09", "2026-12-08") is None
    assert stock_actions.ex_date_crossed(data, "VIC.VN", "2026-12-08", "2026-12-07") is None

    after = stock_actions.load("BID.VN", "2026-12-09", "2026-12-08", today, tmp_path, rights)
    assert after["records"][0]["quote_session_relative_to_ex_date"] == "on_or_after_ex_date"

    rights["upcoming_stock_rights"]["records"][0]["held"] = 2_000_000
    conflict = stock_actions.load("BID.VN", "2026-12-04", "2026-12-04", today, tmp_path, rights)
    assert conflict["warnings"]
    assert conflict["records"][0]["vsdc_matches"] == []


@pytest.mark.parametrize("action", ["Buy", "Sell"])
def test_practice_rejects_pre_ex_date_quote_after_exchange_effective_date(tmp_path, monkeypatch, action):
    class ExDateClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 8, 9, 30, tzinfo=tz)

    monkeypatch.setattr(practice, "datetime", ExDateClock)
    store = practice.PracticeStore(tmp_path)
    evidence = {
        "ticker": "BID.VN",
        "analysis_date": "2026-12-08",
        "prices": [{"date": "2026-12-07", "close": 29_600}],
        "stock_actions": {"status": "available", "records": [stock_actions.BID_NOTICE]},
    }
    with pytest.raises(ValueError, match="thuộc kỳ trước ngày giao dịch không hưởng quyền"):
        store.proposal("ex-date", {"execution": {"action": action}}, evidence, "HOSE")
    assert store.snapshot()["orders"] == []
