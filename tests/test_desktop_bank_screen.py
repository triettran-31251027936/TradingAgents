import json
from datetime import datetime

import requests

from desktop import bank_screen, vietnam


def _rows(ticker, prior, current, *, revision="2026-03-31"):
    return [
        {"ticker": ticker, "organCode": ticker, "yearReport": year, "lengthReport": 5,
         "publicDate": f"{year + 1}-03-30", "updateDate": version, "value": value}
        for year, version, value in ((2024, "2025-03-31", prior), (2025, revision, current))
    ]


def _member(ticker, prior, current, *, revision="2026-03-31"):
    rows = _rows(ticker, prior, current, revision=revision)
    return bank_screen._annual_lines(
        {"income": {"fields": {"value": "Net Accounting Profit/(loss) before tax"}, "years": rows}},
        ticker, (2024, 2025), "2026-12-04", "2026-12-04T16:00:00+07:00",
        {"income": "https://example.test/statement"},
    )


def test_fiscal_ranks_separate_missing_future_nonpositive_bases_and_ties():
    data = {
        "universe": {**bank_screen.UNIVERSE, "members": ["BID", "VCB", "CTG", "MBB", "TCB", "ACB"]},
        "fiscal_years": [2025], "asof": "2026-12-04",
        "members": {
            "BID": _member("BID", 20, 36),
            "VCB": _member("VCB", 30, 60),
            "CTG": _member("CTG", 0, 35),
            "MBB": _member("MBB", 30, 60),
            "TCB": _member("TCB", 10, 80, revision="2026-12-06"),
        },
        "unread": {"ACB": "fixture unread"}, "read_complete": False, "scope": bank_screen.SCOPE,
    }
    tool = bank_screen.make_tool(data, "BID.VN")
    size = json.loads(tool.invoke({"line": "pretax_profit", "fiscal_year": 2025, "top": 2}))
    assert [row["ticker"] for row in size["ranked"]] == ["MBB", "VCB"]
    assert [row["rank"] for row in size["ranked"]] == [1, 1]
    assert size["target"]["rank"] == 3 and size["eligible"] == 4
    assert size["members_expected"] == 6 and size["members_read"] == 5
    assert set(size["members_withheld"]) == {"TCB"}
    assert not size["complete"]
    growth = json.loads(tool.invoke({
        "line": "pretax_profit", "fiscal_year": 2025, "rank_by": "change", "order": "asc",
    }))
    assert growth["ranked"][0]["ticker"] == "BID" and growth["target"]["change_pct"] == 80
    assert growth["eligible"] == 3
    assert set(growth["members_withheld"]) == {"CTG", "TCB"}


def test_cutoff_and_source_denial_keep_exact_eligible_sample(tmp_path, monkeypatch):
    calls = []

    def fetch(_session, ticker, *_args):
        calls.append(ticker)
        if ticker == "BID":
            response = requests.Response()
            response.status_code = 429
            raise requests.HTTPError(response=response)
        return _member(ticker, 15, 30)

    monkeypatch.setattr(bank_screen, "verified_document", lambda *_a, **_kw: None)
    monkeypatch.setattr(bank_screen, "_fetch_member", fetch)
    target = {"ticker": "BID.VN", "provider": "Vietcap public market data"}
    now = datetime(2026, 12, 4, 16, tzinfo=vietnam.TZ)
    assert bank_screen.load({**target, "analysis_date": "2026-11-02"}, tmp_path, now=now) is None
    data = bank_screen.load({**target, "analysis_date": "2026-12-04"}, tmp_path, now=now)
    assert len(data["unread"]) == 18 and list(data["members"]) == ["ACB"]
    assert calls == ["ACB", "BID"]
    assert bank_screen.load({**target, "analysis_date": "2026-12-04"}, tmp_path, now=now) == data
    assert calls == ["ACB", "BID"]


def test_provider_issuer_code_is_confirmed_before_accepting_ticker_alias(monkeypatch):
    rows = _rows("LPB", 10, 20)
    for row in rows:
        row["organCode"] = "LVB"

    def request(_session, endpoint):
        assert endpoint.endswith("/details?ticker=LPB")
        return {"data": {"ticker": "LPB", "organCode": "LVB"}}

    monkeypatch.setattr(vietnam, "_request", request)
    result = bank_screen._fetch_member(None, "LPB", (2024, 2025), "2026-12-04", "2026-12-04", {
        "ticker": "LPB.VN",
        "statements": {
            "income": {"fields": {"value": "Net Accounting Profit/(loss) before tax"}, "years": rows},
            "balance": {"years": []},
        },
    })
    assert result["issuer_identity"]["provider_issuer_code"] == "LVB"
    assert result["values"]["pretax_profit"]["2025"]["value"] == 20
