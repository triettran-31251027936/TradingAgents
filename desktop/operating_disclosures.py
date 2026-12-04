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
    "url": "https://ircdn.vingroup.net/storage/Uploads/0_Baocaotaichinh/Nam%202025/Q3/HN%20Q3.2025.pdf",
    "sha256": "470d31366d076c5f1e88adea17d9cb87bec90d1ac793950bd62d8ed52fe49282",
    "published": "2025-10-30",
    "pdf_page": 10,
}
VIC_Q3_2025_MIRROR = {
    **VIC_Q3_2025_ORIGINAL,
    "name": "Vingroup · Báo cáo quý III/2025 lần đầu qua 24hMoney",
    "url": "https://cdn.24hmoney.vn/upload/file/2025-4/2025-11-01/no-name-1761938264.pdf",
    "issuer_archive": "https://www.vingroup.net/quan-he-co-dong/bao-cao-tai-chinh/2025",
    "sha256": "47adbfba0cb37ef50935e9be0018cff0cfe94759cc66e32dc23b433ee9e1364d",
}
VIC_Q4_2025 = {
    "name": "Vingroup · Báo cáo hợp nhất quý IV/2025 công bố lần đầu",
    "url": (
        "https://ircdn.vingroup.net/storage/Uploads/0_Baocaotaichinh/Nam%202025/Q4/"
        "Nam%202025_Bao%20cao%20tai%20chinh%20hop%20nhat%20giua%20nien%20do%20Quy%204.pdf"
    ),
    "sha256": "dff5cb854c61611fa83947bc4695891998abc262da573bca2b1e28370406b95c",
    "published": "2026-01-30",
    "pdf_page": 10,
}
VIC_RESTATEMENT_URL = f"{VIC_Q3_2026['url']}#page=60"

# Page 10 of the issuer's Q3 2026 consolidated filing, in millions of VND.
# Expenses are stored with their signed contribution to line 30.
OPERATING_COMPONENTS = (
    ("gross_profit_vnd", "Lợi nhuận gộp", "20", 104_881_060, 21_637_273),
    ("investment_property_disposal_vnd", "Bán, thanh lý bất động sản đầu tư", "21", 0, 384_250),
    ("financial_income_vnd", "Doanh thu tài chính", "22", 31_196_888, 39_906_774),
    ("financial_expenses_signed_vnd", "Chi phí tài chính", "23", -47_508_726, -37_513_472),
    ("selling_expenses_signed_vnd", "Chi phí bán hàng", "25", -26_164_414, -15_410_845),
    ("general_admin_expenses_signed_vnd", "Chi phí quản lý", "26", -16_836_257, -12_995_394),
    ("equity_accounted_profit_vnd", "Lãi từ công ty liên doanh, liên kết", "27", 786_742, 528_609),
)


def _nine_month_comparison(periods):
    current, previous = periods
    rows = [
        {"key": key, "label": label, "line": line, "current_vnd": now * 1_000_000,
         "previous_restated_vnd": prior * 1_000_000, "change_vnd": (now - prior) * 1_000_000}
        for key, label, line, now, prior in OPERATING_COMPONENTS
    ]
    if any(
        sum(row[column] for row in rows) != period["operating_profit_vnd"]
        for column, period in (("current_vnd", current), ("previous_restated_vnd", previous))
    ):
        raise ValueError("Vingroup signed operating components do not reconcile to line 30")
    by_line = {row["line"]: row["change_vnd"] for row in rows}
    return {
        "signed_components": rows,
        "operating_profit_change_vnd": current["operating_profit_vnd"] - previous["operating_profit_vnd"],
        "operating_margin_change": current["operating_margin"] - previous["operating_margin"],
        "gross_profit_after_selling_and_admin_change_vnd": by_line["20"] + by_line["25"] + by_line["26"],
        "net_financial_result_change_vnd": by_line["22"] + by_line["23"],
    }


def _restatement(prior):
    # Note 32 lists the 9M2025 presentation adjustments in millions of VND.
    operating_change = (6_306_755 + 384_250 + 12_955 - 6_205_293 + 489_340 - 274_702) * 1_000_000
    other_change = (-731_945 + 18_640) * 1_000_000
    return {
        "operating_profit_change_vnd": operating_change,
        "other_profit_change_vnd": other_change,
        "profit_before_tax_change_vnd": operating_change + other_change,
        "profit_before_tax_restated_vnd": prior["profit_before_tax_vnd"],
        "source_url": VIC_RESTATEMENT_URL,
    }


def as_reported_ttm(current_nine_months, cache_dir, session):
    annual_source = VIC_FY_2025
    try:
        verified_document(annual_source, cache_dir, session=session, max_bytes=8 * 1024 * 1024)
    except (ValueError, requests.RequestException):
        annual_source = VIC_FY_2025_HNX
        verified_document(annual_source, cache_dir, session=session, max_bytes=8 * 1024 * 1024)
    prior_source = VIC_Q3_2025_ORIGINAL
    try:
        verified_document(prior_source, cache_dir, session=session)
    except (ValueError, requests.RequestException):
        prior_source = VIC_Q3_2025_MIRROR
        verified_document(prior_source, cache_dir, session=session)

    annual = {"period_end": "2025-12-31", "net_sales_vnd": 331_837_561_000_000,
              "operating_profit_vnd": 7_937_379_000_000, "profit_before_tax_vnd": 26_437_375_000_000}
    original_nine_months = {"period_end": "2025-09-30", "net_sales_vnd": 169_610_941_000_000,
                            "operating_profit_vnd": -4_176_110_000_000, "profit_before_tax_vnd": 15_183_300_000_000}
    fields = ("net_sales_vnd", "operating_profit_vnd", "profit_before_tax_vnd")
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
        "restatement_note_url": VIC_RESTATEMENT_URL,
        "sources": [{**source, "status": "verified"} for source in (annual_source, prior_source)],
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
    for year, net_sales, operating_profit, other_profit, pretax in (
        (2026, 372_499_371, 46_355_293, 17_980_817, 64_336_110),
        (2025, 167_904_850, -3_462_805, 18_646_105, 15_183_300),
    ):
        if operating_profit + other_profit != pretax:
            raise ValueError("Vingroup operating and other profit do not reconcile to line 50")
        results.append({
            "period_start": f"{year}-01-01",
            "period_end": f"{year}-09-30",
            "restated": year == 2025,
            "net_sales_vnd": net_sales * 1_000_000,
            "operating_profit_vnd": operating_profit * 1_000_000,
            "other_profit_vnd": other_profit * 1_000_000,
            "profit_before_tax_vnd": pretax * 1_000_000,
            "operating_margin": operating_profit / net_sales,
        })
    disclosure = {
        "status": "available",
        "periods": results,
        "source": {**VIC_Q3_2026, "status": "verified"},
        "nine_month_comparison": _nine_month_comparison(results),
        "restatement_9m_2025": _restatement(results[1]),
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
    try:
        verified_document(VIC_Q4_2025, cache_dir, session=session)
    except (OSError, ValueError, requests.RequestException) as exc:
        disclosure["q4_2025_first_release"] = {"status": "unavailable", "reason": type(exc).__name__}
    else:
        disclosure["q4_2025_first_release"] = {
            "status": "verified", "period_end": "2025-12-31",
            "net_sales_vnd": 163_159_401_000_000, "operating_profit_vnd": 13_622_941_000_000,
            "profit_before_tax_vnd": 11_116_835_000_000, "source": {**VIC_Q4_2025, "status": "verified"},
            "scope": "Standalone Q4 column, first unaudited release on the earlier presentation. A Q4 residual using audited FY less originally released 9M also absorbs any year-end audit adjustments to earlier quarters.",
        }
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
        if "profit_before_tax_vnd" in row:
            facts[f"profit_before_tax_{suffix}"] = {
                **common, "value": row["profit_before_tax_vnd"], "unit": "VND",
                "formula": "Issuer's consolidated nine-month line 50, including other profit or loss.",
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
        if "profit_before_tax_vnd" in ttm:
            facts["profit_before_tax_ttm_issuer"] = {
                **common, "value": ttm["profit_before_tax_vnd"], "unit": "VND",
                "formula": "Line 50: audited FY2025 minus original 9M2025 plus reported 9M2026. The 9M2025 reclassification did not change its line 50; the annual residual may absorb audit adjustments to earlier quarters.",
            }
    return facts
