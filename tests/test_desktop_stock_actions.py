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


def _issuer_snapshot():
    day, session = "2026-12-19", "2026-12-18"
    record = {"ticker": "BID.VN", "status": "available", "observed_at": day + "T12:02:52+07:00"}
    basis = {"status": "available", "unit": "VND", "asof": "2026-Q3 public:2026-10-30"}
    return {
        "ticker": "BID.VN", "analysis_date": day, "warnings": [], "sources": [],
        "stock_actions": {"status": "available", "records": [
            {**stock_actions.BID_NOTICE, "vsdc_matches": [{"url": "https://vsdc.vn/ad/203357"}],
             "quote_date": session, "quote_session_relative_to_ex_date": "on_or_after_ex_date"}
        ]},
        "company_profile": {**record, "market": {
            "currentPrice": 24850, "marketCap": 228009701867150, "issueShare": 7778229473,
            "numberOfSharesMktCap": 9175440719,
        }},
        "share_registry": {**record, "latest_registration_date": "2026-09-17",
                           "registered_shares": 7778229473, "history_reconciled": True},
        "price_basis": {"date": session, "observed_close_vnd": 24850, "status": "anchored"},
        "metrics": {
            "close": {"value": 24850, "asof": session, "status": "available"},
            "equity_parent_end_ttm": {**basis, "value": 197163322000000},
            "net_profit_parent_ttm": {**basis, "value": 34633669000000},
            "pb": {"value": None},
        },
        "valuation_reconciliation": {"preferred_capital": 0, "post_rights_basis_verified": False},
    }


def test_issuer_research_does_not_change_registered_or_execution_basis(tmp_path, monkeypatch):
    checked = []
    monkeypatch.setattr(stock_actions, "verified_document", lambda doc, *_a, **_kw: checked.append(doc))
    q = _issuer_snapshot()
    stock_actions.attach_issuer_basis(q, tmp_path)
    result = q["stock_actions"]["issuer_result"]
    assert checked == [stock_actions.BID_RESULT]
    assert result["distributed"] == result["outstanding"] - result["before"] == 1397211246
    assert result["research_only"]["pb"] == pytest.approx(228009701867150 / 197163322000000)
    assert result["research_only"]["pe_ttm"] == pytest.approx(228009701867150 / 34633669000000)
    assert result["research_only"]["bvps_vnd"] == pytest.approx(197163322000000 / 9175440719)
    assert q["metrics"]["pb"]["value"] is None
    assert q["valuation_reconciliation"]["post_rights_basis_verified"] is False
    assert q["share_registry"]["registered_shares"] == 7778229473
    assert "P/B 1.156" in stock_actions.report(q["stock_actions"])
    assert "#page=7" in stock_actions.report(q["stock_actions"])


@pytest.mark.parametrize("field", ["quote", "cap", "stale", "preferred", "basis", "date", "pdf"])
def test_issuer_block_rejects_conflicts(tmp_path, monkeypatch, field):
    q = _issuer_snapshot()

    def verify(*args, **kwargs):
        assert field != "date"
        if field == "pdf":
            raise ValueError("wrong edition")

    monkeypatch.setattr(stock_actions, "verified_document", verify)
    if field == "quote":
        q["price_basis"]["observed_close_vnd"] += 1
    elif field == "cap":
        q["company_profile"]["market"]["marketCap"] -= 1
    elif field == "stale":
        q["company_profile"]["observed_at"] = "2026-12-18"
    elif field == "preferred":
        q["valuation_reconciliation"]["preferred_capital"] = 1
    elif field == "basis":
        q["metrics"]["equity_parent_end_ttm"]["asof"] = "2026-Q2"
    elif field == "date":
        q["analysis_date"] = "2026-12-14"
    stock_actions.attach_issuer_basis(q, tmp_path)
    result = q["stock_actions"].get("issuer_result", {})
    assert "research_only" not in result
    assert bool(result) == (field not in {"date", "pdf"})


def test_bid_issuer_multiples_can_initiate_peer_research_without_unlocking_trades(tmp_path, monkeypatch):
    from desktop.relative_valuation import _row

    monkeypatch.setattr(stock_actions, "verified_document", lambda *args, **kwargs: None)
    q = _issuer_snapshot()
    q["valuation_reconciliation"]["statement_ttm_end"] = [2026, 3]
    stock_actions.attach_issuer_basis(q, tmp_path)
    row = _row(q, "BID", "2026-12-18", [2026, 3])
    assert row["valuation_basis"] == "issuer_voting_shares_research_only"
    assert row["pb"] == pytest.approx(228009701867150 / 197163322000000)
    assert q["metrics"]["pb"]["value"] is None
    q["stock_actions"]["issuer_result"]["outstanding"] += 1
    with pytest.raises(ValueError):
        _row(q, "BID", "2026-12-18", [2026, 3])
