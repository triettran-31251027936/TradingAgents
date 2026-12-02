import pytest

from desktop import operating_disclosures


def test_vic_preserves_published_nine_month_bases_without_lookahead(tmp_path, monkeypatch):
    documents = []
    monkeypatch.setattr(operating_disclosures, "verified_document", lambda doc, *_args, **_kw: documents.append(doc))
    book = {"income": {"quarters": [{"yearReport": 2026, "lengthReport": 3}]}}
    assert operating_disclosures.load("VIC", "2026-10-29", tmp_path, book) == {}
    assert operating_disclosures.load("VHM", "2026-10-30", tmp_path, book) == {}
    assert not documents
    receipt = operating_disclosures.load("VIC", "2026-10-30", tmp_path, book)
    current, previous = receipt["periods"]
    assert documents == [operating_disclosures.VIC_Q3_2026]
    assert current["net_sales_vnd"] == 372_499_371_000_000
    assert not current["restated"] and previous["restated"]
    metrics = operating_disclosures.metrics(receipt)
    assert metrics["operating_profit_9m"]["value"] == 46_355_293_000_000
    assert metrics["operating_profit_9m_previous_restated"]["value"] == -3_462_805_000_000
    assert metrics["operating_margin_9m"]["value"] == pytest.approx(46_355_293 / 372_499_371)
    assert metrics["operating_margin_9m_previous_restated"]["asof"] == "2025-09-30"
    assert "operating_margin_ttm" not in metrics and "operating_profit_ttm" not in metrics
    book["income"]["quarters"][0]["lengthReport"] = 4
    assert operating_disclosures.load("VIC", "2027-02-01", tmp_path, book) == {}
