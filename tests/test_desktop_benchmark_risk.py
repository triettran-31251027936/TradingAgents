import pandas as pd
import pytest

from desktop.benchmark_risk import evidence, report


def _prices(returns):
    dates = pd.bdate_range("2025-12-03", periods=len(returns) + 1)
    close = 100.0
    rows = [{"date": dates[0].date().isoformat(), "close": close}]
    for day, change in zip(dates[1:], returns, strict=True):
        close *= 1 + change
        rows.append({"date": day.date().isoformat(), "close": close})
    return rows


def test_benchmark_risk_uses_strictly_shared_closes_and_minimum_history():
    changes = [-0.01, 0.01] * 125
    benchmark = _prices(changes)
    stock = _prices([2 * change + 0.001 for change in changes])
    data = evidence(stock, benchmark)
    relative = data["relative"]
    assert relative["status"] == "available" and relative["returns"] == 250
    assert relative["beta"] == pytest.approx(2)
    assert relative["beta_se"] == pytest.approx(0, abs=1e-12)
    assert relative["correlation"] == pytest.approx(1)
    assert relative["annualized_alpha_at_zero"] == pytest.approx(0.252)
    assert data["absolute"]["tail_count"] == 13
    assert data["absolute"]["expected_shortfall_95_1d"] == pytest.approx(0.019)
    assert "Beta **2,000**" in report(data)
    missing_close = evidence(stock, benchmark[:-1])["relative"]
    assert missing_close["status"] == "unavailable" and "last completed" in missing_close["reason"]
    assert evidence(stock, [])["relative"]["status"] == "unavailable"
    assert evidence(stock[-60:], benchmark[-60:])["relative"]["returns"] == 59
    assert evidence(stock, benchmark[:100] + benchmark[101:])["relative"]["unpaired_closes"] == 1


def test_drawdown_identifies_peak_trough_recovery_without_short_history_var():
    rows = _prices([0.25, 0, -0.2, -0.1, 125 / 90 - 1])
    data = evidence(rows, [])
    risk = data["absolute"]
    dd = risk["max_drawdown"]
    assert dd["depth"] == pytest.approx(-0.28)
    assert dd["peak"] == rows[1]["date"] and dd["trough"] == rows[4]["date"]
    assert dd["recovered"] == rows[5]["date"]
    assert risk["var_95_1d"] is None and risk["calmar"] is None and risk["tail_count"] == 0
    assert evidence([{**rows[0], "close": float("inf")}, *rows[1:]], [])['status'] == 'unavailable'
