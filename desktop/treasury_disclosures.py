"""Consolidated treasury-share roll-forwards supported by dated issuer filings."""

from desktop.financial_metrics import period
from desktop.issuer_governance import verified_document
from desktop.operating_disclosures import VIC_Q3_2026

VIC_H1 = {
    "name": "Vingroup · BCTC hợp nhất soát xét bán niên 2026, thuyết minh 28",
    "url": "https://owa.hnx.vn/ftp/cims/2026/9_W1/000000016831713_EN_FinancialStatements_Q2_2026.pdf",
    "sha256": "94cf1499bf4e8e4c09a79d4b218fcee186aa9c7fd473757c3a31db594c09a694",
    "published": "2026-08-29", "pdf_page": 87,
}
VIC_Q3 = {
    **VIC_Q3_2026,
    "name": "Vingroup · Biến động vốn chủ sở hữu quý III/2026, thuyết minh 24",
    "pdf_page": 50,
}
VIC_VOTING = {
    "name": "Vingroup · Công bố số cổ phiếu có quyền biểu quyết sau chuyển đổi",
    "url": "https://owa.hnx.vn/ftp/cims/2026/7_W3/000000016590998_VI__VIC_Thong_bao_thay_doi_so_luong_CP_co_quyen_bieu_quyet__sign.pdf",
    "sha256": "85119edae3d3d0cd6b1d4986c4daf50afedf8e43e98122fcf2ad0ebcfa5218a0",
    "published": "2026-07-10", "pdf_page": 1,
}


def load(ticker, asof, cache_dir, book, *, session=None):
    if ticker != "VIC" or asof < VIC_Q3["published"]:
        return None
    quarters = book.get("balance", {}).get("quarters", [])
    if not quarters or max(map(period, quarters)) != (2026, 3):
        return None
    for source in (VIC_H1, VIC_Q3, VIC_VOTING):
        verified_document(source, cache_dir, session=session, max_bytes=12 * 1024 * 1024)
    opening_treasury, exchanged, reviewed_treasury = 207_290_964, 105_221_003, 102_069_961
    opening_carrying, exchange_carrying = -1_344_123_000_000, 629_410_000_000
    exchange_carrying_q3 = 629_410_000_000
    reviewed_carrying, quarter_carrying = -714_713_000_000, -714_713_000_000
    opening_ordinary, new_ordinary, converted_preferred = 7_706_031_024, 56_155_405, 27_460_872
    registered = 7_762_186_429
    if (
        opening_treasury - exchanged != reviewed_treasury
        or opening_carrying + exchange_carrying != reviewed_carrying
        or exchange_carrying != exchange_carrying_q3
        or reviewed_carrying != quarter_carrying
        or opening_ordinary + new_ordinary != registered
    ):
        raise ValueError("Issuer treasury and voting-share disclosures do not reconcile")
    return {
        "ticker": "VIC.VN", "published": VIC_Q3["published"],
        "reviewed_period_end": "2026-06-30", "statement_period": "2026-09-30",
        "registered_ordinary_shares": registered, "par_value_vnd": 10_000,
        "registration_change": {
            "date": "2026-07-28", "change": new_ordinary - converted_preferred,
            "reason": "chuyển đổi cổ phiếu ưu đãi cổ tức và có quyền chuyển đổi năm 2018 thành cổ phiếu phổ thông",
        },
        "reviewed_treasury_shares": reviewed_treasury,
        "h1_ordinary_shares_transferred_to_bondholders": exchanged,
        "treasury_carrying_vnd": quarter_carrying,
        "reviewed_treasury_carrying_vnd": reviewed_carrying,
        "opening_treasury_carrying_vnd": opening_carrying,
        "h1_exchange_treasury_carrying_vnd": exchange_carrying,
        "nine_month_exchange_treasury_carrying_vnd": exchange_carrying_q3,
        "valuation_ordinary_shares": registered - reviewed_treasury,
        "quarter_rollforward_url": f"{VIC_Q3['url']}#page={VIC_Q3['pdf_page']}",
        "sources": [{**record, "status": "verified"} for record in (VIC_H1, VIC_Q3, VIC_VOTING)],
        "scope": (
            "Carried forward from the share count published at 30 June. The six- and nine-month "
            "consolidated equity roll-forwards show the same opening balance, one bond-exchange "
            "movement and the same closing treasury carrying amount. July's voting-share notice "
            "reports the conversion of all preference shares and counts issued ordinary shares "
            "at parent-company level. The group-adjusted count excludes stock held by subsidiaries. "
            "The nine-month report does not directly state the reconstructed count or establish free float."
        ),
    }
