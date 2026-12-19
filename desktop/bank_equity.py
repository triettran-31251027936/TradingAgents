"""Use bank-appropriate equity scenarios on a verified quote and share basis."""

import json
from math import isclose, isfinite

from langchain_core.tools import tool

SCENARIO_SOURCE = (
    "https://github.com/tauricresearch/TradingAgents/blob/"
    "121265d18d467ac717f7af99cb0d669c15d2e73c/specs/skills/scenario-analysis/SKILL.md"
)
SCOPE = (
    "One-stage justified P/B with constant long-run equity returns and growth. "
    "Illustrative sensitivities apply the stated assumptions to the observed book value per share."
)
STRESS_POINTS = 1.0


def _num(value):
    return type(value) in (int, float) and isfinite(value)


def scenario(basis, roe_pct, cost_of_equity_pct, growth_pct):
    if not all(_num(rate) for rate in (roe_pct, cost_of_equity_pct, growth_pct)):
        raise ValueError("Assumptions must be finite annual percentages.")
    if not 0 <= growth_pct < cost_of_equity_pct <= 100 or not growth_pct < roe_pct <= 100:
        raise ValueError("Use percentages. Growth must be below ROE and cost of equity.")
    spread = cost_of_equity_pct - growth_pct
    multiple = (roe_pct - growth_pct) / spread
    value = basis["book_value_per_share"] * multiple
    return {
        "roe_pct": roe_pct, "cost_of_equity_pct": cost_of_equity_pct, "growth_pct": growth_pct,
        "justified_pb": multiple, "implied_vnd_per_share": value,
        "difference_to_close_pct": 100 * (value / basis["close_vnd"] - 1),
        "breakeven_roe_pct": growth_pct + basis["pb"] * spread,
    }


def _source(report):
    valuation = report["valuation_assumptions"]
    return {
        "firm": report["firm"], "published": report["published"], "sha256": report["sha256"],
        "source_url": f"{report['url']}#page={valuation['pdf_page']}",
    }


def _reported_ri(report):
    stated = report["valuation_assumptions"]
    equity = (
        stated["initial_book_billion_vnd"] + stated["explicit_ri_pv_billion_vnd"]
        + stated["terminal_ri_pv_billion_vnd"]
    )
    per_share = round(equity / stated["reported_shares_billion"])
    blended = round((
        stated["reported_ri_per_share_vnd"] * stated["ri_weight_pct"]
        + stated["reported_pb_per_share_vnd"] * stated["pb_weight_pct"]
    ) / 100)
    reconciled = (
        equity == stated["reported_equity_billion_vnd"]
        and per_share == stated["reported_ri_per_share_vnd"]
        and blended == stated["reported_blended_vnd"]
    )
    return {
        **_source(report), **stated, "aggregate_arithmetic_reconciled": reconciled,
        "pb_multiple_conflict": stated["pb_in_text"] != stated["pb_in_table"],
        "scope": "Checks the published present-value totals, share count and valuation weights "
                 "on the broker's original share basis.",
    }


def _share_basis_matches(bundle, proof, price_day):
    registry = bundle.get("share_registry") or {}
    count = proof.get("registered_shares")
    if type(count) is not int or count <= 0 or registry.get("registered_shares") != count:
        return False
    registration_day = registry.get("latest_registration_date")
    if not registration_day or registration_day > price_day:
        return False
    events = (bundle.get("stock_actions") or {}).get("records", ())
    for event in events:
        if event["ex_date"] > bundle["analysis_date"]:
            continue
        rights = (bundle.get("cash_dividends") or {}).get("stock_rights") or {}
        matching = [
            row for row in rights.get("records", ())
            if row["record_date"] == event["record_date"]
            and row["issued"] * event["existing_shares"] == event["new_shares"] * row["held"]
        ]
        balance = rights.get("balance_notice") or {}
        change = balance.get("notice_registration_change") or {}
        issued = change.get("change")
        if (
            price_day < event["ex_date"] or not registration_day > event["record_date"]
            or change.get("date") != registration_day
            or (change.get("reason") or "").casefold() != "trả cổ tức bằng cổ phiếu"
            or len(matching) != 1
            or not registration_day <= (balance.get("notice_published") or "")[:10] <= bundle["analysis_date"]
            or type(issued) is not int or not 0 < issued < count
            or issued * event["existing_shares"] > (count - issued) * event["new_shares"]
            or issued > event["proposed_issuance"]
        ):
            return False
    return True


def reconcile_ex_rights(bundle):
    """Apply the same registered-share check to the profile, comps and equity scenarios."""
    from desktop.stock_actions import BID_NOTICE

    if bundle["ticker"] != BID_NOTICE["ticker"] or bundle["analysis_date"] < BID_NOTICE["ex_date"]:
        return
    actions = bundle.get("stock_actions") or {}
    valuation = bundle["valuation_reconciliation"]
    proof = valuation.get("registered_share_reconciliation") or {}
    metrics = bundle["metrics"]
    day = metrics["close"]["asof"]
    matched = (
        actions.get("status") == "available"
        and any(all(row.get(key) == value for key, value in BID_NOTICE.items())
                for row in actions.get("records", ()))
        and proof.get("verified") is True and _share_basis_matches(bundle, proof, day)
    )
    valuation["post_rights_basis_verified"] = matched
    if matched:
        return
    reason = (
        "BID · Chưa đối chiếu được giá và số cổ phiếu sau ngày không hưởng quyền "
        + BID_NOTICE["ex_date"] + ". Tạm ẩn vốn hóa, P/B, P/E và BVPS hiện tại."
    )
    if valuation.get("reason"):
        valuation["prior_valuation_reason"] = valuation["reason"]
    valuation.update(status="withheld", reason=reason)
    bundle["warnings"].append(reason)
    for name in ("market_cap_at_canonical_close", "pb", "pe_ttm", "book_value_per_common_share"):
        if name in metrics:
            metrics[name].update(value=None, status="missing", formula=reason)


def evidence(bundle):
    if bundle["ticker"] != "BID.VN":
        return None
    day = bundle["analysis_date"]
    outlook = bundle.get("issuer_outlook") or {}
    sample = outlook.get("analyst_sample") or {}
    reports = {
        item["firm"]: item for item in sample.get("records", ())
        if item.get("valuation_assumptions") and item["published"] <= day
    }
    shs = reports.get("SHS")
    result = {"status": "unavailable", "asof": day, "scope": SCOPE,
              "scenario_method": SCENARIO_SOURCE}
    if shinhan := reports.get("Shinhan"):
        result["shinhan_ri"] = _reported_ri(shinhan)
    if not shs:
        return {**result, "reason": "Chưa có bộ giả định vốn chủ sở hữu đã đối chiếu của SHS."}
    proof = (bundle.get("valuation_reconciliation") or {}).get("registered_share_reconciliation") or {}
    metrics = bundle.get("metrics", {})
    close, book, pb = (metrics.get(name) or {} for name in ("close", "book_value_per_common_share", "pb"))
    price_day = close.get("asof")
    anchor = bundle.get("price_basis") or {}
    if anchor.get("status") != "anchored":
        anchor = (bundle.get("cash_dividends") or {}).get("yield_close_basis") or {}
    if not (
        price_day and anchor.get("status") == "anchored" and anchor.get("date") == price_day <= day
        and pb.get("asof") == book.get("asof") == price_day
        and all(metric.get("status") == "available" and _num(metric.get("value")) and metric["value"] > 0
                for metric in (close, book, pb))
        and anchor.get("observed_close_vnd") == close["value"]
        and isclose(close["value"] / book["value"], pb["value"], rel_tol=1e-8)
        and proof.get("verified") and _share_basis_matches(bundle, proof, price_day)
    ):
        return {**result, "reason": "Chưa xác minh cùng cơ sở cổ phiếu cho giá đóng cửa và giá trị sổ sách."}
    basis = {
        "quote_date": price_day, "close_vnd": close["value"], "quote_source": anchor.get("source_url"),
        "pb": pb["value"], "book_value_per_share": book["value"], "book_source": book.get("source"),
        "statement_period": proof.get("statement_period"), "registered_shares": proof["registered_shares"],
    }
    stated = shs["valuation_assumptions"]
    roe, ke, growth = (stated[key] for key in ("long_run_roe_pct", "cost_of_equity_pct", "growth_pct"))
    downside, base, upside = (
        scenario(basis, roe + offset, ke - offset, growth) for offset in (-STRESS_POINTS, 0, STRESS_POINTS)
    )
    return {
        **result, "status": "available", "basis": basis, "shs_assumptions": {**_source(shs), **stated},
        "roe_ttm_observed": metrics.get("roe_ttm"),
        "stress_points": STRESS_POINTS,
        "scenarios": {"downside": downside, "base": base, "upside": upside},
    }


def make_tool(data):
    @tool
    def bank_equity_scenario(roe_pct: float, cost_of_equity_pct: float, growth_pct: float) -> str:
        """Apply explicit annual assumptions (15 means 15%) to BID's verified closing price and book value."""
        return json.dumps({
            "ticker": "BID.VN", "basis": data["basis"], "scope": data["scope"],
            "result": scenario(data["basis"], roe_pct, cost_of_equity_pct, growth_pct),
        }, ensure_ascii=False)

    return bank_equity_scenario


def report(data):
    def vnd(value):
        return f"{value:,.0f}".replace(",", ".")

    def pct(value):
        return f"{value:.2f}%".replace(".", ",")

    text = "\n### Kịch bản định giá vốn chủ sở hữu BID\n\n"
    if data["status"] == "available":
        basis = data["basis"]
        base = data["scenarios"]["base"]
        shs = data["shs_assumptions"]
        book_date = f" tại kỳ {basis['statement_period']}" if basis.get("statement_period") else ""

        text += (
            f"Giá đóng cửa **{vnd(basis['close_vnd'])} đồng/cp** phiên {basis['quote_date']}. "
            f"Giá trị sổ sách đã đối chiếu **{vnd(basis['book_value_per_share'])} đồng/cp**{book_date}. "
            f"Với chi phí vốn và tăng trưởng của kịch bản cơ sở, giá đóng cửa hàm ý ROE dài hạn "
            f"**{pct(base['breakeven_roe_pct'])}**. [Giả định SHS]({shs['source_url']})\n\n"
            "| Kịch bản | ROE dài hạn | Chi phí vốn chủ | Tăng trưởng | Giá hàm ý (đồng/cp) | Chênh lệch với giá đã đóng |\n"
            "|---|---:|---:|---:|---:|---:|\n"
        )
        for key, label in (("downside", "Bất lợi"), ("base", "Cơ sở"), ("upside", "Thuận lợi")):
            row = data["scenarios"][key]
            text += (
                f"| {label} | {pct(row['roe_pct'])} | {pct(row['cost_of_equity_pct'])} | "
                f"{pct(row['growth_pct'])} | {vnd(row['implied_vnd_per_share'])} | "
                f"{pct(row['difference_to_close_pct'])} |\n"
            )
        text += (
            "\nP/B hàm ý = (ROE − tăng trưởng) / (chi phí vốn chủ − tăng trưởng). "
            f"Hai kịch bản độ nhạy thay đổi ROE và chi phí vốn chủ ngược chiều **{data['stress_points']:g} điểm phần trăm**. "
            "Bảng giữ giá trị sổ sách hiện tại cố định. Giá mục tiêu của SHS dùng giá trị sổ sách dự phóng 2027.\n"
        )
    else:
        text += data["reason"] + "\n"
    if ri := data.get("shinhan_ri"):
        text += (
            f"\nShinhan công bố **{vnd(ri['reported_ri_per_share_vnd'])} đồng/cp** theo thu nhập thặng dư "
            f"và **{vnd(ri['reported_pb_per_share_vnd'])} đồng/cp** theo P/B. "
        )
        if ri["aggregate_arithmetic_reconciled"]:
            text += (
                f"Các cấu phần và tỷ trọng công bố cho kết quả **{vnd(ri['reported_blended_vnd'])} đồng/cp** "
                "theo cơ sở của báo cáo. "
            )
        if ri["pb_multiple_conflict"]:
            text += (
                f"Thuyết minh ghi P/B **{str(ri['pb_in_text']).replace('.', ',')} lần**, "
                f"bảng tổng hợp ghi **{str(ri['pb_in_table']).replace('.', ',')} lần**. "
            )
        text += f"[Bảng định giá Shinhan]({ri['source_url']})\n"
    return text
