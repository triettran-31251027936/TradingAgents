"""Issuer-reported operating results with comparable labelled fiscal periods."""

from desktop.financial_metrics import period
from desktop.issuer_governance import verified_document

VIC_Q3_2026 = {
    "name": "Vingroup · Báo cáo kết quả kinh doanh hợp nhất quý III/2026",
    "url": (
        "https://ircdn.vingroup.net/storage/Uploads/0_Baocaotaichinh/Nam%202026/Q3/"
        "Bao%20cao%20tai%20chinh%20hop%20nhat%20giua%20nien%20do_Q3.2026.pdf"
    ),
    "sha256": "6f5cc35374d525fbae0a6bd901c7c220102aa29a91de94e1923d905b12f5e264",
    "published": "2026-10-30",
    "pdf_page": 10,
}


def load(ticker, asof, cache_dir, book, *, session=None):
    if ticker != "VIC" or asof < VIC_Q3_2026["published"]:
        return {}
    quarters = book.get("income", {}).get("quarters", [])
    if quarters and max(map(period, quarters)) > (2026, 3):
        return {}

    verified_document(VIC_Q3_2026, cache_dir, session=session)
    results = []
    for year, net_sales, operating_profit in (
        (2026, 372_499_371, 46_355_293),
        (2025, 167_904_850, -3_462_805),
    ):
        results.append({
            "period_start": f"{year}-01-01",
            "period_end": f"{year}-09-30",
            "restated": year == 2025,
            "net_sales_vnd": net_sales * 1_000_000,
            "operating_profit_vnd": operating_profit * 1_000_000,
            "operating_margin": operating_profit / net_sales,
        })
    return {
        "status": "available",
        "periods": results,
        "source": {**VIC_Q3_2026, "status": "verified"},
        "scope": (
            "Vingroup consolidated income statement, B02a-DN/HN, lines 10 (net sales) and 30 "
            "(operating profit, including the issuer's financial income and expenses). "
            "Nine-month columns as published together. The 2025 comparative was restated. "
            "The annual 2025 income statement does not provide a full year on that presentation basis."
        ),
    }


def metrics(disclosure):
    current, previous = disclosure["periods"]
    source = disclosure["source"]
    facts = {}
    for row, suffix in ((current, "9m"), (previous, "9m_previous_restated")):
        common = {
            "asof": row["period_end"], "published": source["published"],
            "source": f"{source['url']}#page={source['pdf_page']}", "status": "available",
        }
        facts[f"operating_profit_{suffix}"] = {
            **common, "value": row["operating_profit_vnd"], "unit": "VND",
            "formula": "Issuer's consolidated nine-month line 30 (million VND × 1e6). "
                       "Includes financial income and expenses per issuer presentation.",
        }
        facts[f"operating_margin_{suffix}"] = {
            **common, "value": row["operating_margin"], "unit": "fraction",
            "formula": "Line 30 / line 10 from the same consolidated nine-month column.",
        }
    return facts
