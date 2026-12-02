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
VCB_Q3_2026 = {
    "name": "Vietcombank consolidated Q3 2026 · Note 20",
    "url": "https://static2.vietstock.vn/vietstock/2026/11/2/20261030___vcb___bctc_hop_nhat_q3_2026.pdf",
    "sha256": "9c69b62c629e7c4d586535c99277bbc6c4ba785d04ff765371fea07ece5daa08",
    "published": "2026-10-30", "pdf_page": 49, "printed_page": 36,
    "period_end": "2026-09-30", "expense_million_vnd": 1_320_133,
}
VCB_FY_2025 = {
    "name": "Vietcombank audited consolidated FY 2025 · Note 31",
    "url": (
        "https://www.vietcombank.com.vn/-/media/Project/VCB-Sites/VCB/Nha-Dau-tu/Files/"
        "BC-dinh-ky/BCTC/2025/20260327---VCB---BCTC-hop-nhat-kiem-toan-nam-2025.pdf"
    ),
    "sha256": "295f397de287f84c26dafbfa06f668604aa696a013e236253149d8547d032d1f",
    "published": "2026-03-27", "pdf_page": 61, "printed_page": 59,
    "period_end": "2025-12-31", "expense_million_vnd": 1_385_698,
}
VCB_Q3_2025_COMPARATIVE = {
    **VCB_Q3_2026,
    "name": "Vietcombank consolidated Q3 2026 · Note 20, 9M 2025 comparative",
    "period_end": "2025-09-30",
    "expense_million_vnd": 911_065,
    "comparison_corroboration": (
        "https://file.fpts.com.vn/FileStore2/File/2025/10/31/"
        "20251030_-_VCB_-_CBTT_%26_BCTC_Hop_nhat_Q3.2025.pdf"
    ),
}
DISCLOSURES = {
    "BID": (BID_FY_2025, BID_Q3_2025, BID_Q3_2026),
    "VCB": (VCB_FY_2025, VCB_Q3_2025_COMPARATIVE, VCB_Q3_2026),
}
METRIC = "depreciation_amortization_ttm"


def load(ticker, asof, cache_dir, book, *, session=None):
    inputs = DISCLOSURES.get(ticker)
    if not inputs or any(source["published"] > asof for source in inputs):
        return None
    current = inputs[-1]
    year, month = (int(part) for part in current["period_end"].split("-")[:2])
    income = book["income"].get("quarters", [])
    if not income or max(map(period, income)) != (year, (month + 2) // 3):
        return None
    # The current report can also supply the prior-year comparison column.
    documents = {source["sha256"]: source for source in inputs}
    for source in documents.values():
        verified_document(source, cache_dir, session=session, max_bytes=20_000_000)
    fy, previous, ytd = (source["expense_million_vnd"] for source in inputs)
    restatement_note = (
        " VCB subsequently restated FY 2025 fixed-asset balances and total operating expenses. "
        "The restatement does not give a revised full-year depreciation amount, so this "
        "calculation retains the originally audited annual expense."
        if ticker == "VCB" else ""
    )
    return {
        "value": (fy - previous + ytd) * 1_000_000,
        "unit": "VND",
        "asof": current["period_end"],
        "published": current["published"],
        "source": f"{current['url']}#page={current['pdf_page']}",
        "status": "available",
        "basis": "issuer_consolidated_fixed_asset_depreciation_expense",
        "formula": (
            f"{ticker} consolidated fixed-asset depreciation expense, reported in million VND, "
            "shown as a positive expense magnitude. Audited FY 2025 as originally published "
            "minus 9M 2025 plus 9M 2026. The 9M 2025 original filing confirms the comparison amount. "
            "Use as an operating expense note only; the bank's direct cash-flow statement does not "
            "report a D&A addback." + restatement_note
        ),
        "inputs": [
            {**source, "coefficient": coefficient}
            for source, coefficient in zip(inputs, (1, -1, 1), strict=True)
        ],
    }
