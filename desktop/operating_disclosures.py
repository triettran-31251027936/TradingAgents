"""Issuer-reported operating results with comparable labelled fiscal periods."""

import requests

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
VIC_FY_2025 = {
    "name": "Vingroup · Báo cáo hợp nhất kiểm toán năm 2025 qua HOSE",
    "url": "https://staticfile.hsx.vn/Uploads/UploadDocuments/2452696/20260413%20-%20VIC%20-%20Bao%20cao%20thuong%20nien%202025%20-VN.pdf",
    "sha256": "e329d905fcdc010393d90f2473cfcdfb8af44a92dfcf4b6f12281a79495e5eef",
    "published": "2026-04-14",
    "pdf_page": 110,
}
VIC_FY_2025_HNX = {
    **VIC_FY_2025,
    "name": "Vingroup · Báo cáo hợp nhất kiểm toán năm 2025 qua HNX",
    "url": "https://owa.hnx.vn/ftp/cims/2026/4_W3/000000016138067_VI_VIC__Bao_cao_thuong_nien_2025.pdf",
}
VIC_Q3_2025_ORIGINAL = {
    "name": "Vingroup · Báo cáo kết quả kinh doanh hợp nhất quý III/2025 lần đầu",
    "url": "https://cdn.24hmoney.vn/upload/file/2025-4/2025-11-01/no-name-1761938264.pdf",
    "issuer_archive": "https://www.vingroup.net/quan-he-co-dong/bao-cao-tai-chinh/2025",
    "sha256": "47adbfba0cb37ef50935e9be0018cff0cfe94759cc66e32dc23b433ee9e1364d",
    "published": "2025-10-30",
    "pdf_page": 10,
}


def as_reported_ttm(current_nine_months, cache_dir, session):
    annual_source = VIC_FY_2025
    try:
        verified_document(annual_source, cache_dir, session=session, max_bytes=8 * 1024 * 1024)
    except (ValueError, requests.RequestException):
        annual_source = VIC_FY_2025_HNX
        verified_document(annual_source, cache_dir, session=session, max_bytes=8 * 1024 * 1024)
    verified_document(VIC_Q3_2025_ORIGINAL, cache_dir, session=session)

    annual = {"period_end": "2025-12-31", "net_sales_vnd": 331_837_561_000_000,
              "operating_profit_vnd": 7_937_379_000_000}
    original_nine_months = {"period_end": "2025-09-30", "net_sales_vnd": 169_610_941_000_000,
                            "operating_profit_vnd": -4_176_110_000_000}
    fields = ("net_sales_vnd", "operating_profit_vnd")
    fourth_quarter = {
        "period_start": "2025-10-01", "period_end": annual["period_end"],
        **{key: annual[key] - original_nine_months[key] for key in fields},
    }
    totals = {key: fourth_quarter[key] + current_nine_months[key] for key in fields}
    return {
        "status": "available",
        "period_start": fourth_quarter["period_start"],
        "period_end": current_nine_months["period_end"],
        "published": VIC_Q3_2026["published"],
        "annual_2025_audited": annual,
        "original_nine_months_2025": original_nine_months,
        "fourth_quarter_2025": fourth_quarter,
        **totals,
        "operating_margin": totals["operating_profit_vnd"] / totals["net_sales_vnd"],
        "comparable": False,
        "restatement_note_url": f"{VIC_Q3_2026['url']}#page=60",
        "sources": [{**source, "status": "verified"} for source in (annual_source, VIC_Q3_2025_ORIGINAL)],
        "scope": (
            "Audited FY2025 minus the original 9M2025 on the same presentation gives Q4 2025. "
            "Then add reported 9M2026. Note 32 documents the change in presentation under Circular 99. "
            "The resulting 12-month sum spans the accounting transition; Q4 2025 is not restated."
        ),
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
    disclosure = {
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
    try:
        disclosure["ttm_as_reported"] = as_reported_ttm(results[0], cache_dir, session)
    except (OSError, ValueError, requests.RequestException) as exc:
        disclosure["ttm_as_reported"] = {"status": "unavailable", "reason": type(exc).__name__}
    return disclosure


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
    ttm = disclosure.get("ttm_as_reported", {})
    if ttm.get("status") == "available":
        common = {
            "asof": ttm["period_end"], "published": ttm["published"], "status": "available",
            "source": f"Vingroup consolidated filings (FY2025, 9M2025 original, 9M2026); {ttm['restatement_note_url']}",
        }
        facts["operating_profit_ttm_as_reported"] = {
            **common, "value": ttm["operating_profit_vnd"], "unit": "VND",
            "formula": "Line 30: audited FY2025 minus originally reported 9M2025 plus reported 9M2026. Spans the change in accounting presentation.",
        }
        facts["operating_margin_ttm_as_reported"] = {
            **common, "value": ttm["operating_margin"], "unit": "fraction",
            "formula": "As-reported line 30 / line 10 across the same 12 months. Q4 2025 retains the earlier presentation.",
        }
    return facts
