"""Consolidated depreciation expense when a bank's direct cash flow omits D&A."""

from desktop.financial_metrics import period
from desktop.issuer_governance import verified_document

BID_Q3_2026 = {
    "name": "BIDV consolidated Q3 2026 · Note 19",
    "url": (
        "https://bidv.com.vn/wps/wcm/connect/69a3b6bf-9fb3-4ef3-bb61-156cd541bc7d/"
        "20261030%2B-%2BBID%2B-%2BCBTT%2BBCTC%2BHN%2Bgiua%2Bnien%2Bdo%2BQ3.pdf?MOD=AJPERES"
    ),
    "sha256": "f925deaf7ca18d3119ed292a9fa30f587b96b0685aeae7113aa8b207a431e9dc",
    "published": "2026-10-30", "pdf_page": 30, "printed_page": 27,
    "period_end": "2026-09-30", "expense_million_vnd": 1_041_461,
}
BID_FY_2025 = {
    "name": "BIDV audited consolidated FY 2025 · income statement, line 8",
    "url": (
        "https://bidv.com.vn/wps/wcm/connect/1ce7ed6a-12cf-43d6-9bbb-9d7a4ddcf192/"
        "327.pdf?CVID=pSWYzmf&MOD=AJPERES"
    ),
    "sha256": "e573f0c1edce5e71a9b64adcf42563c72f6d02e97654813c9db957608e4ef065",
    "published": "2026-03-30", "source_edition_available_by": "2026-04-24",
    "pdf_page": 25, "printed_page": 8,
    "period_end": "2025-12-31", "expense_million_vnd": 1_280_491,
}
BID_Q3_2025 = {
    "name": "BIDV consolidated Q3 2025 · Note 19",
    "url": (
        "https://bidv.com.vn/wps/wcm/connect/cae857f2-e486-446c-8313-3b43bbffe158/"
        "bctchngiuaniendoq3.pdf?MOD=AJPERES"
    ),
    "sha256": "5283ee384a660d7b7c419a98d3960fe6c30dedf14fd36058443a869442586262",
    "published": "2025-10-30", "pdf_page": 29, "printed_page": 26,
    "period_end": "2025-09-30", "expense_million_vnd": 925_427,
}
METRIC = "depreciation_amortization_ttm"


def load(ticker, asof, cache_dir, book, *, session=None):
    if ticker != "BID" or asof < BID_Q3_2026["published"]:
        return None
    income = book["income"].get("quarters", [])
    if not income or max(map(period, income)) != (2026, 3):
        return None
    inputs = (BID_FY_2025, BID_Q3_2025, BID_Q3_2026)
    for source in inputs:
        verified_document(source, cache_dir, session=session, max_bytes=20_000_000)
    fy, previous, current = (source["expense_million_vnd"] for source in inputs)
    return {
        "value": (fy - previous + current) * 1_000_000,
        "unit": "VND",
        "asof": BID_Q3_2026["period_end"],
        "published": BID_Q3_2026["published"],
        "source": BID_Q3_2026["url"] + "#page=30",
        "status": "available",
        "basis": "issuer_consolidated_fixed_asset_depreciation_expense",
        "formula": (
            "BIDV consolidated fixed-asset depreciation expense, reported in million VND, "
            "shown as a positive expense magnitude. Audited FY 2025 minus 9M 2025 plus 9M 2026. "
            "The 9M 2025 original filing confirms the comparison amount. Use as an operating expense "
            "note only; the bank's direct cash-flow statement does not report a D&A addback."
        ),
        "inputs": [
            {**source, "coefficient": coefficient}
            for source, coefficient in zip(inputs, (1, -1, 1), strict=True)
        ],
    }
