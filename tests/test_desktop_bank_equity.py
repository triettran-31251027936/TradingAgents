import json
from copy import deepcopy

import pytest

from desktop.analyst_forecasts import REPORTS
from desktop.bank_equity import evidence, make_tool, report, scenario
from desktop.stock_actions import BID_NOTICE


@pytest.fixture
def quote():
    day = "2026-12-04"
    count = 7_778_229_473
    return {
        "ticker": "BID.VN", "analysis_date": day,
        "price_basis": {"status": "anchored", "date": day, "observed_close_vnd": 29_900},
        "valuation_reconciliation": {
            "registered_share_reconciliation": {"verified": True, "registered_shares": count},
        },
        "share_registry": {"registered_shares": count, "latest_registration_date": "2026-06-12"},
        "metrics": {
            name: {"status": "available", "asof": day, "value": value}
            for name, value in (
                ("close", 29_900), ("book_value_per_common_share", 25_348.10),
                ("pb", 29_900 / 25_348.10), ("roe_ttm", 0.19256),
            )
        },
        "stock_actions": {"status": "available", "records": [BID_NOTICE]},
        "issuer_outlook": {"analyst_sample": {"records": [
            row for row in REPORTS if row["firm"] in {"Shinhan", "SHS"}
        ]}},
    }


def test_current_share_basis_and_verified_broker_tables(quote):
    model = evidence(quote)
    assert model["status"] == "available"
    assert model["scenarios"]["base"]["justified_pb"] == pytest.approx(1.2962963)
    assert model["scenarios"]["base"]["breakeven_roe_pct"] == pytest.approx(14.55456)
    assert model["scenarios"]["downside"]["implied_vnd_per_share"] < 29_900
    assert model["scenarios"]["upside"]["implied_vnd_per_share"] > 29_900
    ri = model["shinhan_ri"]
    assert ri["aggregate_arithmetic_reconciled"] and ri["pb_multiple_conflict"]
    assert ri["source_url"].endswith("#page=18")
    report_text = report(model)
    assert "14,55%" in report_text
    assert "1,6 lần" in report_text and "1,5 lần" in report_text
    tool_response = json.loads(make_tool(model).invoke({
        "roe_pct": 15.5, "cost_of_equity_pct": 13.1, "growth_pct": 5,
    }))
    assert tool_response["result"] == model["scenarios"]["base"]


def test_invalid_assumptions_or_mixed_filing_and_quote_do_not_emit_value(quote):
    model = evidence(quote)
    for roe, equity_cost, growth in ((15, 4, 5), (4, 13, 5), (float("nan"), 13, 5)):
        with pytest.raises(ValueError):
            scenario(model["basis"], roe, equity_cost, growth)
    for change in ("market_date", "price", "count"):
        broken = deepcopy(quote)
        if change == "market_date":
            broken["metrics"]["pb"]["asof"] = "2026-12-03"
        elif change == "price":
            broken["metrics"]["pb"]["value"] = 1.23
        else:
            broken["share_registry"]["registered_shares"] += 1
        assert evidence(broken)["status"] == "unavailable"
    quote["analysis_date"] = "2026-11-12"
    no_shs = evidence(quote)
    assert no_shs["status"] == "unavailable" and "scenarios" not in no_shs
    assert no_shs["shinhan_ri"]["aggregate_arithmetic_reconciled"]


def test_ex_date_waits_for_matching_post_rights_share_count(quote):
    quote["analysis_date"] = "2026-12-08"
    assert evidence(quote)["status"] == "unavailable"
    on_registered_date = "2026-12-16"
    quote["analysis_date"] = quote["price_basis"]["date"] = on_registered_date
    for record in quote["metrics"].values():
        record["asof"] = on_registered_date
    original = quote["share_registry"]["registered_shares"]
    change = BID_NOTICE["proposed_issuance"] - 1
    quote["share_registry"].update(registered_shares=original + change, latest_registration_date=on_registered_date)
    quote["valuation_reconciliation"]["registered_share_reconciliation"]["registered_shares"] = original + change
    assert evidence(quote)["status"] == "unavailable"
    quote["cash_dividends"] = {"stock_rights": {
        "records": [{"record_date": BID_NOTICE["record_date"],
                     "issued": BID_NOTICE["new_shares"], "held": BID_NOTICE["existing_shares"]}],
        "balance_notice": {
            "notice_published": on_registered_date + "T09:01:00+07:00",
            "notice_registration_change": {
                "date": on_registered_date, "change": change, "reason": "Trả cổ tức bằng cổ phiếu",
            },
        },
    }}
    assert evidence(quote)["status"] == "available"
