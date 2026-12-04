import pytest

from desktop import relative_valuation as rv
from desktop import vietnam

DAY = "2026-12-04"
CLOSE = "2026-12-03"


def _bank(symbol, pb, *, quarter=None, session=CLOSE):
    close = 29600.0
    return {
        "ticker": symbol + ".VN", "analysis_date": DAY, "prices": [{"date": session, "close": close}],
        "price_basis": {"status": "anchored", "date": session, "observed_close_vnd": close},
        "valuation_reconciliation": {"statement_ttm_end": quarter or [2026, 3], "status": "verified_current_inputs"},
        "metrics": {"pb": {"value": pb, "asof": session}, "close": {"value": close, "asof": session},
                    "book_value_per_common_share": {"value": close / pb}, "pe_ttm": {"value": 8, "asof": session}},
    }


def test_bank_comps_excludes_a_wrong_session_or_quarter_and_preserves_handoff_identity(tmp_path):
    target = _bank("BID", 1.17)
    target["fingerprint"] = vietnam.digest(target)
    peers = {
        "CTG": _bank("CTG", 1.13),
        "VCB": _bank("VCB", 1.62),
        "MBB": _bank("MBB", 0.9, quarter=[2026, 2]),
        "TCB": _bank("TCB", 0.7, session="2026-12-02"),
        "ACB": _bank("ACB", 1.11),
    }

    def load(symbol, day, cache, *, multiples_only):
        assert multiples_only and day == DAY and cache == tmp_path
        return peers[vietnam.symbol(symbol)]

    enriched = rv.attach(target, tmp_path, load=load)
    result = enriched["relative_valuation"]
    assert result["status"] == "available"
    assert set(result["excluded"]) == {"MBB", "TCB"}
    assert [r["ticker"] for r in result["peers"]] == ["CTG", "VCB", "ACB"]
    assert result["comparisons"]["pb"]["median"] == 1.13
    assert result["pb_sensitivity"]["median"]["implied_vnd"] == pytest.approx(29600 * 1.13 / 1.17)
    assert enriched["fingerprint"] != target["fingerprint"] and "relative_valuation" not in target
    archive = tmp_path / "quantitative.json"
    vietnam.write_json(archive, enriched)
    assert vietnam.read_saved_quantitative_snapshot(tmp_path,archive,"BID.VN",DAY,DAY) == enriched
    assert "Độ nhạy theo P/B" in rv.report(result)
    peers["ACB"]["price_basis"]["status"] = "unverified"
    result = rv.attach(target,tmp_path,load=load)["relative_valuation"]
    assert result["status"] == "unavailable" and result["comparisons"]["pb"]["median"] is None
    assert "pb_sensitivity" not in result
    assert rv.attach(_bank("VHM", 1), tmp_path, load=load)["ticker"] == "VHM.VN"
