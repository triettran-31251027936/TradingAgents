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
    ) + issuer_summary(actions)


# Notice 11343/TB-BIDV, p.7. The published voting balance may precede VSDC registration.
BID_RESULT = {
    "url": "https://bidv.com.vn/wps/wcm/connect/5a3d164f-d24f-4aa3-b39d-5fc19fc6f91a/20261215%2B-%2BBID%2B-%2BCBTT%2BBC11344%2Bket%2Bqua%2Bphat%2Bhanh%2BCP%2Bde%2Btra%2Bco%2Btuc%2Bva%2BTB11343%2Bthay%2Bdoi%2BSL%2BCP.pdf?MOD=AJPERES",
    "sha256": "1eeee1789aeb83fcf1bc23ed41f70a3b6fc24b277061829220eb85fb6898ab5f",
    "published": "2026-12-15",
    "page": 7,
    "before": 7_778_229_473,
    "distributed": 1_397_211_246,
    "outstanding": 9_175_440_719,
    "treasury": 0,
    "charter_vnd": 91_754_407_190_000,
}


def attach_issuer_basis(bundle, cache_dir):
    """Separate issuer-based research multiples from settlement/registry checks."""
    actions = bundle.get("stock_actions") or {}
    day = bundle["analysis_date"]
    rows = actions.get("records") or []
    if (
        bundle["ticker"] != "BID.VN" or day < BID_RESULT["published"]
        or actions.get("status") != "available" or len(rows) != 1
        or not all(rows[0].get(k) == v for k, v in BID_NOTICE.items())
        or not rows[0].get("vsdc_matches") or actions.get("warnings")
    ):
        return
    try:
        verified_document(BID_RESULT, cache_dir, max_bytes=6_000_000)
    except (OSError, ValueError, requests.RequestException):
        bundle["warnings"].append("BID · Chưa xác minh được bản công bố kết quả phát hành 11343/TB-BIDV.")
        return
    result = dict(BID_RESULT)
    actions["issuer_result"] = result
    bundle["sources"].append({
        "name": "BIDV · 11343/TB-BIDV · tr. 7", "status": "verified",
        **{key: result[key] for key in ("url", "published", "sha256")},
    })
    result["scope"] = (
        "Issuer voting shares at distribution. Does not establish registration, listing, "
        "settlement, tradable balance or dividend yield. Multiples use last published parent figures."
    )
    profile = bundle.get("company_profile") or {}
    market = profile.get("market") or {}
    registry = bundle.get("share_registry") or {}
    anchor = bundle.get("price_basis") or {}
    metrics = bundle["metrics"]
    close = metrics["close"]
    price, session = close.get("value"), close.get("asof")
    count, old = result["outstanding"], result["before"]
    valuation = bundle["valuation_reconciliation"]
    equity = metrics.get("equity_parent_end_ttm") or {}
    profit = metrics.get("net_profit_parent_ttm") or {}
    if not (
        result["distributed"] + old == count and count * 10_000 == result["charter_vnd"]
        and valuation.get("post_rights_basis_verified") is False
        and registry.get("latest_registration_date") == "2026-09-17"
        and registry.get("registered_shares") == old and registry.get("history_reconciled") is True
        and all(r.get("ticker") == "BID.VN" and r.get("status") == "available"
                and str(r.get("observed_at"))[:10] == day for r in (profile, registry))
        and market.get("issueShare") == old and market.get("numberOfSharesMktCap") == count
        and anchor.get("status") == "anchored" and anchor.get("date") == session
        and session and result["published"] <= session <= day
        and rows[0].get("quote_date") == session and close.get("status") == "available"
        and type(price) in (int, float) and price > 0 and price == anchor.get("observed_close_vnd")
        and price == market.get("currentPrice") and market.get("marketCap") == price * count
        and valuation.get("preferred_capital") == 0
        and all(m.get("status") == "available" and m.get("unit") == "VND"
                and m.get("asof") == "2026-Q3 public:2026-10-30"
                and type(m.get("value")) in (int, float) and 0 < m["value"] < float("inf")
                for m in (equity, profit))
    ):
        return
    cap = price * count
    result["research_only"] = {
        "quote_date": session, "close_vnd": price, "market_cap_vnd": cap,
        "parent_equity_q3_vnd": equity["value"], "parent_profit_ttm_q3_vnd": profit["value"],
        "pb": cap / equity["value"], "pe_ttm": cap / profit["value"],
        "bvps_vnd": equity["value"] / count,
    }


def issuer_summary(actions):
    result = (actions or {}).get("issuer_result")
    if not result:
        return ""
    text = (
        f"\n\n**BIDV · Kết quả phát hành công bố {result['published']}**. "
        f"Đã phân phối {result['distributed']:,} cổ phiếu, nâng số cổ phiếu có quyền biểu quyết "
        f"từ {result['before']:,} lên {result['outstanding']:,}. "
        f"[BIDV, thông báo 11343, trang 7]({result['url']}#page=7). "
        "Số liệu này không xác nhận việc ghi có hay số lượng được phép bán."
    )
    if data := result.get("research_only"):
        text += (
            f"\n\n**Định giá tham khảo theo số cổ phiếu BIDV công bố**. Giá {data['quote_date']} "
            f"là {data['close_vnd']:,.0f} đồng, khớp vốn hóa Vietcap {data['market_cap_vnd']/1e9:,.1f} tỷ đồng. "
            f"P/B {data['pb']:.3f} lần, P/E TTM {data['pe_ttm']:.3f} lần, BVPS {data['bvps_vnd']:,.0f} đồng. "
            "Dùng vốn chủ sở hữu thuộc cổ đông công ty mẹ cuối quý III/2026 và lợi nhuận tương ứng "
            "bốn quý đến quý III. VSDC vẫn ghi số cũ nên các chỉ tiêu theo cơ sở đăng ký vẫn bị ẩn."
        )
    return text
