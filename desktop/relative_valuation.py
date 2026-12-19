"""Same-session Vietnam bank comparables on the upstream comps conventions."""

from math import isfinite
from statistics import median

import requests

PEER_METRICS = ("close", "pb", "pe_ttm", "book_value_per_common_share", "roe_ttm")
BANKS = {
    "BID": "Ngân hàng thương mại có vốn Nhà nước",
    "CTG": "Ngân hàng thương mại có vốn Nhà nước",
    "VCB": "Ngân hàng thương mại có vốn Nhà nước",
    "MBB": "Ngân hàng thương mại cổ phần quy mô lớn",
    "TCB": "Ngân hàng thương mại cổ phần quy mô lớn",
    "ACB": "Ngân hàng thương mại cổ phần quy mô lớn",
}
MIN_PEERS = 3
UPSTREAM = "https://github.com/TauricResearch/TradingAgents/blob/121265d18d467ac717f7af99cb0d669c15d2e73c/specs/skills/relative-valuation/SKILL.md"
SCOPE = (
    "Selected Vietnamese listed commercial banks. P/B is primary; trailing P/E is a separate check. "
    "All included observations use the same completed closing session and reported quarter. "
    "The peer-multiple scenarios keep current book value per share fixed. "
    "Peer values describe current market pricing, not intrinsic value, forecasts, probabilities or execution prices. "
    "Funding mix, asset quality, capital and ownership can justify valuation differences."
)


def _positive(metrics, key):
    value = metrics.get(key, {}).get("value")
    return value if type(value) in (int, float) and isfinite(value) and value > 0 else None


def _row(bundle, symbol, quote_date, quarter):
    if bundle.get("ticker") != symbol + ".VN":
        raise ValueError("Mã trong dữ liệu định giá không khớp")
    proof = bundle.get("valuation_reconciliation") or {}
    if proof.get("statement_ttm_end") != quarter:
        raise ValueError("Kỳ báo cáo khác mã phân tích")
    metrics = bundle["metrics"]
    price, pb = (_positive(metrics, key) for key in ("close", "pb"))
    pe = _positive(metrics, "pe_ttm")
    bvps = _positive(metrics, "book_value_per_common_share")
    anchor = bundle.get("price_basis") or {}
    if anchor.get("status") != "anchored":
        anchor = (bundle.get("cash_dividends") or {}).get("yield_close_basis") or {}
    if (
        not price or anchor.get("status") != "anchored" or anchor.get("date") != quote_date
        or anchor.get("observed_close_vnd") != price or metrics["close"]["asof"] != quote_date
    ):
        raise ValueError("Chưa xác minh được cùng phiên đóng cửa")
    if pb and metrics["pb"]["asof"] != quote_date:
        pb = None
    if pe and metrics["pe_ttm"]["asof"] != quote_date:
        pe = None
    basis = proof.get("status")
    equity_source = (metrics.get("book_value_per_common_share") or {}).get("source")
    if symbol == "BID" and not any((pb, pe)) and list(quarter) == [2026, 3]:
        from desktop.stock_actions import BID_RESULT

        issuer = (bundle.get("stock_actions") or {}).get("issuer_result") or {}
        research = issuer.get("research_only") or {}
        count = BID_RESULT["outstanding"]
        if (
            all(issuer.get(k) == v for k, v in BID_RESULT.items())
            and BID_RESULT["published"] <= quote_date <= bundle["analysis_date"]
            and research.get("quote_date") == quote_date and research.get("close_vnd") == price
            and research.get("market_cap_vnd") == count * price
            and proof.get("post_rights_basis_verified") is False
            and (book := _positive(metrics, "equity_parent_end_ttm"))
            and (profit := _positive(metrics, "net_profit_parent_ttm"))
            and research.get("parent_equity_q3_vnd") == book
            and research.get("parent_profit_ttm_q3_vnd") == profit
        ):
            basis = "issuer_voting_shares_research_only"
            equity_source = issuer["url"] + "#page=7"
            pb, pe, bvps = count * price / book, count * price / profit, book / count
    if not any((pb, pe)):
        share_reason = (proof.get("registered_share_reconciliation") or {}).get("reason")
        if share_reason == "VSDC count differs from current broker issued/market-cap share counts":
            raise ValueError("Số cổ phiếu đăng ký VSDC khác số dùng tính vốn hóa Vietcap")
        raise ValueError("Thiếu cơ sở tính P/B và P/E cùng phiên")
    return {
        "ticker": symbol, "group": BANKS[symbol], "price_vnd": price, "pb": pb, "pe_ttm": pe,
        "bvps_vnd": bvps, "roe_ttm": _positive(metrics, "roe_ttm"),
        "quote_source": anchor.get("source_url"), "valuation_basis": basis,
        "equity_source": equity_source,
        "source_receipts": [
            item for item in bundle.get("sources", ())
            if item.get("name") in {"income", "balance", "company_details", "VSDC registered-share history"}
        ],
    }


def _multiple(target, peers, key):
    values = sorted(row[key] for row in peers if row[key] is not None)
    med = median(values) if len(values) >= MIN_PEERS else None
    direct = target[key]
    return {
        "target": direct, "peers": len(values), "median": med,
        "low": values[0] if values else None, "high": values[-1] if values else None,
        "implied_change": med / direct - 1 if med is not None and direct else None,
    }


def attach(bundle, cache_dir, *, load):
    """Attach bounded, verified peer observations before the first analyst sees the snapshot."""
    from desktop import vietnam
    from tradingagents.dataflows.errors import NoMarketDataError

    symbol = vietnam.symbol(bundle["ticker"])
    if symbol not in BANKS or "valuation_reconciliation" not in bundle:
        return bundle
    day, session = bundle["analysis_date"], bundle["prices"][-1]["date"]
    quarter = (bundle.get("valuation_reconciliation") or {}).get("statement_ttm_end")
    result = {
        "status": "unavailable", "quote_date": session, "statement_quarter": quarter,
        "minimum_peers": MIN_PEERS, "scope": SCOPE, "upstream_method": UPSTREAM,
        "peers": [], "excluded": {},
    }
    try:
        if not quarter:
            raise ValueError("Chưa xác minh kỳ báo cáo hợp nhất")
        target = _row(bundle, symbol, session, quarter)
    except ValueError as exc:
        result["reason"] = str(exc)
    else:
        result["target"] = target
        for peer in BANKS:
            if peer == symbol:
                continue
            try:
                snapshot = load(peer + ".VN", day, cache_dir, multiples_only=True)
                if snapshot.get("analysis_date") != day:
                    raise ValueError("Ngày phân tích không khớp")
                result["peers"].append(_row(snapshot, peer, session, quarter))
            except ValueError as exc:
                result["excluded"][peer] = str(exc)
            except (OSError, RuntimeError, requests.RequestException, NoMarketDataError) as exc:
                result["excluded"][peer] = "Nguồn định giá không khả dụng · " + type(exc).__name__
        comparisons = {k: _multiple(target, result["peers"], k) for k in ("pb", "pe_ttm")}
        result["comparisons"] = comparisons
        if comparisons["pb"]["implied_change"] is not None and target["bvps_vnd"]:
            result["status"] = "available"
            peer_pb = comparisons["pb"]
            result["pb_sensitivity"] = {
                key: {"multiple": value, "implied_vnd": value * target["bvps_vnd"],
                      "change": value * target["bvps_vnd"] / target["price_vnd"] - 1}
                for key, value in ((key, peer_pb[key]) for key in ("low", "median", "high"))
            }
        else:
            result["reason"] = "Chưa có P/B của mã phân tích và ít nhất 3 ngân hàng đối chiếu đạt điều kiện"
    enriched = {**bundle, "relative_valuation": result, "base_snapshot_fingerprint": bundle["fingerprint"]}
    enriched["fingerprint"] = vietnam.digest({k: v for k, v in enriched.items() if k not in {"fingerprint", "sources"}})
    return enriched


def report(result):
    def fmt(value, kind="ratio"):
        if value is None:
            return "—"
        if kind == "currency":
            return f"{value:,.0f}".replace(",", ".")
        return (f"{value:.2%}" if kind == "percent" else f"{value:.2f}").replace(".", ",")

    text = "\n### Định giá tương đối với các ngân hàng Việt Nam\n\n"
    if not (target := result.get("target")):
        return text + result["reason"] + ".\n\n"
    year, quarter = result["statement_quarter"]
    text += f"Giá đóng cửa ngày **{result['quote_date']}** và báo cáo cùng quý **{quarter}/{year}**.\n\n"
    text += "| Mã | Nhóm | P/B | P/E TTM | ROE TTM |\n|---|---|---:|---:|---:|\n"
    for row in (target, *result["peers"]):
        ticker = f"[{row['ticker']}]({row['quote_source']})" if row.get("quote_source") else row["ticker"]
        text += f"| {ticker} | {row['group']} | {fmt(row['pb'])} | {fmt(row['pe_ttm'])} | {fmt(row['roe_ttm'], 'percent')} |\n"
    if target.get("valuation_basis") == "issuer_voting_shares_research_only":
        text += (
            f"\nBID dùng [số cổ phiếu có quyền biểu quyết do BIDV công bố]({target['equity_source']}) "
            "để so sánh định giá. Số đăng ký VSDC chưa thay đổi.\n"
        )
    if result["excluded"]:
        text += "\n" + "\n".join(f"- {symbol} · {reason}" for symbol, reason in result["excluded"].items()) + "\n"
    if result["status"] != "available":
        return text + "\n" + result["reason"] + ".\n\n"
    pe = result["comparisons"]["pe_ttm"]
    if pe["median"] is not None:
        text += f"\nTrung vị P/E TTM là **{fmt(pe['median'])}x**, từ {pe['peers']} ngân hàng đủ dữ liệu.\n"
    text += (
        f"\nĐộ nhạy theo P/B với giá trị sổ sách cố định **{fmt(target['bvps_vnd'], 'currency')} đồng/cp**. "
        "Các mức hàm ý được tính theo P/B thấp nhất, trung vị và cao nhất của mẫu.\n\n"
        "| Mức P/B của nhóm | Multiple | Giá hàm ý (đồng/cp) | Chênh với giá đóng cửa |\n|---|---:|---:|---:|\n"
    )
    for key, label in (("low", "Thấp nhất"), ("median", "Trung vị"), ("high", "Cao nhất")):
        row = result["pb_sensitivity"][key]
        text += f"| {label} | {fmt(row['multiple'])}x | {fmt(row['implied_vnd'], 'currency')} | {fmt(row['change'], 'percent')} |\n"
    return text + (
        "\nGiá hàm ý phản ánh mức thị trường đang trả cho nhóm so sánh. "
        "Cơ cấu vốn, chất lượng tài sản và sở hữu có thể giải thích chênh lệch giữa các ngân hàng. "
        f"[Phương pháp TradingAgents v1.0.1]({result['upstream_method']}).\n\n"
    )
