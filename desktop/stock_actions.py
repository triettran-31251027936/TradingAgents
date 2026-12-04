"""Point-in-time exchange notices for distributions that change the share basis."""

from datetime import datetime

import requests

from desktop.issuer_governance import verified_document

BID_NOTICE = {
    "ticker": "BID.VN",
    "exchange": "HOSE",
    "notice_date": "2026-12-02",
    "published_at": "2026-12-03T11:23:37+07:00",
    "publication_index": "https://web.stockbiz.vn/News/2026/12/3/1929363/bid-thong-bao-ve-ngay-dang-ky-cuoi-cung-phat-hanh-co-phieu-de-chi-tra-co-tuc-tu-nguon-loi-nhuan-luy-ke-chua-phan-phoi-loi-nhuan-con-lai-sau-thue-sau-trich-lap-cac-quy-nam-2023.aspx",
    "url": "https://static2.vietstock.vn/vietstock/2026/12/3/20261202___bid___tb_ngay_dkcc_vv_phat_hanh_co_phieu_de_tra_co_tuc.pdf",
    "sha256": "89e9c5d5a89afaee19e25ec89e6c39368d923ff1cba2d45662d41dcface91ae5",
    "ex_date": "2026-12-08",
    "record_date": "2026-12-09",
    "action_type": "stock_dividend",
    "existing_shares": 1_000_000,
    "new_shares": 179_636,
    "proposed_issuance": 1_397_250_028,
    "fractional_rounding": "floor",
}
SCOPE = (
    "The exchange notice supplies the effective ex-date and entitlement terms. Dates and amounts "
    "are scheduled. It supplies no official adjusted quote, period return, registration or credit "
    "of new shares to the account."
)


def load(ticker, asof, quote_date, observed, cache_dir, dividends):
    notice = BID_NOTICE
    published = datetime.fromisoformat(notice["published_at"])
    if ticker != notice["ticker"] or asof < published.date().isoformat() or observed < published:
        return None
    try:
        verified_document(notice, cache_dir, max_bytes=2_000_000)
    except (OSError, ValueError, requests.RequestException) as exc:
        return {
            "status": "unavailable",
            "warnings": ["BID · chưa xác minh được công bố ngày giao dịch không hưởng quyền HOSE: "
                         + type(exc).__name__],
        }

    rows = [
        row
        for section in ("stock_rights", "upcoming_stock_rights")
        for row in dividends.get(section, {}).get("records", ())
        if row["record_date"] == notice["record_date"]
    ]
    vsdc = []
    warnings = []
    for row in rows:
        if (
            row["issued"] * notice["existing_shares"] == notice["new_shares"] * row["held"]
            and not row.get("capitalization")
        ):
            vsdc.append({key: row[key] for key in ("url", "sha256", "published")})
        else:
            warnings.append("BID · thông báo VSDC cùng ngày chốt quyền có điều khoản khác với HOSE.")
    return {
        "status": "available",
        "scope": SCOPE,
        "records": [{
            **notice,
            "quote_date": quote_date,
            "quote_session_relative_to_ex_date": (
                "before_ex_date" if quote_date < notice["ex_date"] else "on_or_after_ex_date"
            ),
            "vsdc_matches": vsdc,
        }],
        "sources": [{
            "name": "HOSE · Ngày giao dịch không hưởng quyền BID",
            "url": notice["url"],
            "sha256": notice["sha256"],
            "published": notice["published_at"],
            "status": "verified",
        }],
        "warnings": warnings,
    }


def ex_date_crossed(actions, ticker, asof, quote_date):
    """An executable quote must be from the correct side of a verified ex-date."""
    return next((
        row["ex_date"] for row in (actions or {}).get("records", ())
        if row["ticker"] == ticker and quote_date < row["ex_date"] <= asof
    ), None)


def dates_after_quote(actions, ticker, quote_date):
    return sorted({
        row["ex_date"] for row in (actions or {}).get("records", ())
        if row["ticker"] == ticker and row["ex_date"] > quote_date
    })


def report(actions):
    lines = []
    for row in actions.get("records", ()):
        ratio = f"{100 * row['new_shares'] / row['existing_shares']:.4f}".rstrip("0").rstrip(".")
        ratio = ratio.replace(".", ",") + "%"
        basis = (
            "trước ngày giao dịch không hưởng quyền"
            if row["quote_session_relative_to_ex_date"] == "before_ex_date"
            else "từ ngày giao dịch không hưởng quyền trở đi"
        )
        lines.append(
            f"- **{row['ticker']} · Cổ tức cổ phiếu {ratio}**. "
            f"Ngày giao dịch không hưởng quyền **{row['ex_date']}**, ngày đăng ký cuối cùng "
            f"**{row['record_date']}**. Giá đóng cửa phiên {row['quote_date']} thuộc kỳ {basis}. "
            f"[Thông báo HOSE]({row['url']}#page=1)"
        )
    if not lines:
        return ""
    return (
        "\n### Ngày giao dịch không hưởng quyền\n\n" + "\n".join(lines)
        + "\n\nThông báo nêu lịch dự kiến. Kiểm tra riêng giá tham chiếu của sàn, "
          "cơ sở điều chỉnh chuỗi giá và tình trạng đăng ký, ghi có cổ phiếu mới.\n"
    )
