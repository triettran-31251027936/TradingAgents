import pytest
import requests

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
    assert documents == [
        operating_disclosures.VIC_Q3_2026, operating_disclosures.VIC_FY_2025,
        operating_disclosures.VIC_Q3_2025_ORIGINAL, operating_disclosures.VIC_Q4_2025,
    ]
    assert current["net_sales_vnd"] == 372_499_371_000_000
    assert not current["restated"] and previous["restated"]
    metrics = operating_disclosures.metrics(receipt)
    assert metrics["operating_profit_9m"]["value"] == 46_355_293_000_000
    assert metrics["operating_profit_9m_previous_restated"]["value"] == -3_462_805_000_000
    assert metrics["operating_margin_9m"]["value"] == pytest.approx(46_355_293 / 372_499_371)
    assert metrics["operating_margin_9m_previous_restated"]["asof"] == "2025-09-30"
    assert "operating_margin_ttm" not in metrics and "operating_profit_ttm" not in metrics
    ttm = receipt["ttm_as_reported"]
    assert not ttm["comparable"]
    assert ttm["original_nine_months_2025"]["operating_profit_vnd"] == -4_176_110_000_000
    assert ttm["fourth_quarter_2025"]["operating_profit_vnd"] == 12_113_489_000_000
    assert ttm["net_sales_vnd"] == 534_725_991_000_000
    assert metrics["operating_profit_ttm_as_reported"]["value"] == 58_468_782_000_000
    assert metrics["operating_margin_ttm_as_reported"]["value"] == pytest.approx(58_468_782 / 534_725_991)
    assert metrics["profit_before_tax_ttm_issuer"]["value"] == 75_590_185_000_000
    assert previous["profit_before_tax_vnd"] == 15_183_300_000_000
    assert receipt["restatement_9m_2025"]["profit_before_tax_change_vnd"] == 0
    comparison = receipt["nine_month_comparison"]
    assert sum(row["change_vnd"] for row in comparison["signed_components"]) == 49_818_098_000_000
    assert comparison["gross_profit_after_selling_and_admin_change_vnd"] == 68_649_355_000_000
    assert comparison["net_financial_result_change_vnd"] == -18_705_140_000_000
    assert receipt["q4_2025_first_release"]["operating_profit_vnd"] == 13_622_941_000_000
    book["income"]["quarters"][0]["lengthReport"] = 4
    assert operating_disclosures.load("VIC", "2027-02-01", tmp_path, book) == {}


@pytest.mark.parametrize("original_available", [True, False])
def test_vic_uses_identical_annual_filing_on_hnx_and_requires_original_period(tmp_path, monkeypatch, original_available):
    def verify(doc, *_args, **_kwargs):
        if doc == operating_disclosures.VIC_FY_2025:
            raise requests.HTTPError()
        if doc == operating_disclosures.VIC_Q3_2025_ORIGINAL:
            raise ValueError("Changed issuer PDF")
        if doc == operating_disclosures.VIC_Q3_2025_MIRROR and not original_available:
            raise ValueError("Changed source")

    monkeypatch.setattr(operating_disclosures, "verified_document", verify)
    receipt = operating_disclosures.load("VIC", "2026-12-03", tmp_path, {})
    metrics = operating_disclosures.metrics(receipt)
    ttm = receipt["ttm_as_reported"]
    assert metrics["operating_profit_9m"]["value"] == 46_355_293_000_000
    if original_available:
        assert ttm["sources"][0]["url"] == operating_disclosures.VIC_FY_2025_HNX["url"]
        assert ttm["sources"][1]["url"] == operating_disclosures.VIC_Q3_2025_MIRROR["url"]
        assert metrics["operating_profit_ttm_as_reported"]["value"] == 58_468_782_000_000
    else:
        assert ttm["status"] == "unavailable"
        assert "operating_profit_ttm_as_reported" not in metrics
