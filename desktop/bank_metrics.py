"""Bank-specific statement arithmetic; observed provider ratios stay separate."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import requests

from desktop.financial_metrics import number, period, ttm
from desktop.issuer_governance import verified_document

TZ = ZoneInfo("Asia/Ho_Chi_Minh")
STOCKS = {
    "bank_customer_loans_gross": "Loans and advances to customers",
    "bank_customer_loans_net": "Loans and advances to customers, net",
    "bank_customer_loan_allowance_signed": "Less: Provision for losses on loans and advances to customers",
    "bank_customer_deposits": "Deposits from customers",
    "bank_interbank_placements_loans": "Placements with and loans to other credit institutions",
    "bank_sbv_balances": "Balances with the SBV",
    "bank_valuable_papers_issued": "Convertible bonds/CDs and other valuable papers issued",
}
FLOWS = {
    "bank_net_interest_income_ttm": "Net Interest Income",
    "bank_interest_income_ttm": "Interest and Similar Income",
    "bank_interest_expense_signed_ttm": "Interest and Similar Expenses",
    "bank_net_fee_income_ttm": "Net Fee and Commission Income",
    "bank_operating_income_ttm": "Total Operating Income",
    "bank_operating_expense_signed_ttm": "General and Admin Expenses",
    "bank_preprovision_profit_ttm": "Net Operating Profit Before Allowance for Credit Loss",
    "bank_credit_provision_signed_ttm": "Provision for Credit Losses",
}
CASH_INTEREST = {
    "bank_interest_cash_receipts_ttm": "Interest and similar receipts",
    "bank_interest_cash_payments_signed_ttm": "Interest and similar payments",
}
PROVIDER = {
    "bank_provider_nim_observed": "netInterestMargin",
    "bank_provider_casa_observed": "casaRatio",
    "bank_provider_npl_observed": "npl",
    "bank_provider_ldr_observed": "ldrLoanDepositRatio",
    "bank_provider_cost_income_signed_observed": "costToIncome",
    "bank_provider_npl_coverage_signed_observed": "loansLossReservesToNPLs",
    "bank_provider_loan_allowance_ratio_observed": "loansLossReserveToLoans",
}
BID_EARNINGS_CALL_Q3_2026 = {
    "name": "BIDV · Cập nhật kết quả kinh doanh 9 tháng 2026",
    "url": (
        "https://bidv.com.vn/wps/wcm/connect/29a5e3d3-40a5-422f-95d7-7d52ed91855a/"
        "BIDV%2B-%2BEarnings%2BCall%2B9M2026.pdf?MOD=AJPERES"
    ),
    "event_source": "https://bidv.com.vn/vn/quan-he-nha-dau-tu/lich-su-kien/",
    "sha256": "f1d0ecf11441c6bd0ad18b64281ace12a872ece6afd9564e5e866f7f63b7ff41",
    "published": "2026-11-11",
    "period_end": "2026-09-30",
    "pdf_pages": [5, 10, 13, 20],
}


def bid_capital_and_ownership(ticker, asof, cache_dir, proof):
    from desktop.depreciation_notes import BID_Q3_2026

    metrics, sources, warnings = {}, [], []
    if ticker != "BID" or proof.get("balance_period") != [2026, 3]:
        return metrics, sources, warnings
    ownership = {
        key: BID_Q3_2026[key] for key in ("url", "sha256", "published", "period_end")
    } | {"name": "BIDV · Thuyết minh I.2 về cơ cấu vốn", "pdf_pages": [10]}
    capital_vnd = 77_782_294_730_000
    stakes_vnd = {
        "state_charter_capital_share": 59_684_313_650_000,
        "hana_charter_capital_share": 11_054_299_390_000,
        "other_charter_capital_share": 7_043_681_690_000,
    }
    if sum(stakes_vnd.values()) != capital_vnd:
        raise ValueError("BIDV disclosed charter-capital components do not balance")
    ownership_fields = {
        field: (
            amount / capital_vnd, "fraction", 10,
            f"Thuyết minh I.2: {amount} VND / {capital_vnd} VND vốn điều lệ. Phân nhóm sở hữu doanh nghiệp, chưa xác định free float.",
        )
        for field, amount in stakes_vnd.items()
    }
    call_fields = {
        "car_consolidated": (0.1013, "fraction", 20, "CAR hợp nhất do BIDV công bố tại cuối quý; tăng khoảng 80 điểm cơ bản so với cuối 2025."),
        "tier1_ratio": (0.0714, "fraction", 20, "Tỷ lệ vốn cấp 1 được trình bày cùng CAR, so với 6,49% cuối 2025."),
        "casa_customer_deposits": (0.199, "fraction", 10, "Tỷ trọng tiền gửi không kỳ hạn trong cơ cấu tiền gửi khách hàng do BIDV trình bày, so với 21,1% cuối 2025."),
        "nim_disclosed": (0.021, "fraction", 5, "NIM của BIDV trong bảng so sánh 9 tháng; chưa tự kiểm chứng cửa sổ bình quân hoặc quy đổi năm."),
        "npl_circular31_bank_only": (0.0158, "fraction", 13, "Tỷ lệ nợ nhóm 3–5 riêng ngân hàng theo Thông tư 31 như BIDV công bố; mẫu số rộng hơn dư nợ khách hàng hợp nhất."),
    }
    for filing, fields in ((ownership, ownership_fields), (BID_EARNINGS_CALL_Q3_2026, call_fields)):
        if filing["published"] > asof:
            continue
        try:
            verified_document(filing, cache_dir, max_bytes=20_000_000)
        except (OSError, ValueError, requests.RequestException) as exc:
            warnings.append(f"{filing['name']}: {type(exc).__name__}")
            continue
        sources.append({**filing, "status": "verified"})
        for name, (value, unit, page, formula) in fields.items():
            metrics[f"bank_issuer_{name}"] = {
                "value": value, "unit": unit, "status": "available",
                "formula": formula, "source": f"{filing['url']}#page={page}",
                "asof": filing["period_end"], "published": filing["published"],
            }
    return metrics, sources, warnings


# BIDV consolidated Q3 2026, note 3, PDF p.22. Transcribed from the
# image, not parsed from OCR (the 2025 "other" cell has a spurious digit).
BID_LOAN_SECTORS = (
    ("Nông, lâm nghiệp và thủy sản", 94_246_039, 85_494_051),
    ("Công nghiệp chế biến, chế tạo", 386_519_406, 350_377_788),
    ("Điện, khí đốt và nước", 118_474_699, 107_931_215),
    ("Xây dựng", 103_438_817, 103_863_347),
    ("Bán buôn, bán lẻ và sửa chữa xe", 538_765_207, 573_299_742),
    ("Dịch vụ", 580_406_031, 444_190_319),
    ("Ngành khác", 739_944_982, 707_798_612),
)
BID_LOAN_PDF_HASH = "f925deaf7ca18d3119ed292a9fa30f587b96b0685aeae7113aa8b207a431e9dc"


def bid_sector_table():
    """Amounts in millions of VND. Require both totals from the signed edition."""
    totals = (2_561_795_181, 2_372_955_074)
    if tuple(sum(row[col] for row in BID_LOAN_SECTORS) for col in (1, 2)) != totals:
        raise ValueError("BID sector loans do not reconcile to the two reported totals")
    table = [
        "Dư nợ khách hàng hợp nhất theo ngành, triệu đồng. Bảng đối chiếu từ trang 22.",
        "",
        "| Nhóm | 30/09/2026 | Tỷ trọng | 31/12/2025 | Tỷ trọng |",
        "|---|---:|---:|---:|---:|",
    ]
    for name, current, prior in (*BID_LOAN_SECTORS, ("Tổng", *totals)):
        table.append(f"| {name} | {current} | {current / totals[0]:.2%} | {prior} | {prior / totals[1]:.2%} |")
    return "\n".join(table) + "\n\nNgành khác gồm nhiều lĩnh vực. Bảng không cho biết dư nợ từng khách hàng."


def bid_credit_quality(ticker, asof, cache_dir, proof, metrics):
    from desktop.depreciation_notes import BID_Q3_2026

    if ticker != "BID" or asof < BID_Q3_2026["published"] or proof.get("balance_period") != [2026, 3]:
        return None
    source = {
        key: BID_Q3_2026[key] for key in ("url", "sha256", "published", "period_end")
    } | {"name": "BIDV · Phân loại nợ và dự phòng cho vay khách hàng", "pdf_page": 21,
         "pdf_pages": [21, 22], "status": "verified"}
    verified_document(source, cache_dir, max_bytes=20_000_000)
    periods = []
    for day, groups, gross, general, specific in (
        ("2026-09-30", (2_474_803_969, 39_505_202, 13_047_116, 7_465_547, 26_973_347),
         2_561_795_181, 18_967_424, 15_903_880),
        ("2025-12-31", (2_306_515_484, 31_462_771, 4_473_881, 4_677_985, 25_824_953),
         2_372_955_074, 17_577_903, 17_367_650),
    ):
        if sum(groups) != gross:
            raise ValueError("BID loan groups do not reconcile to gross customer loans")
        npl = sum(groups[2:])
        periods.append({
            "asof": day, "loan_groups_vnd": {f"group_{i}": v * 1_000_000 for i, v in enumerate(groups, 1)},
            "gross_loans_vnd": gross * 1_000_000, "npl_vnd": npl * 1_000_000,
            "general_allowance_vnd": general * 1_000_000, "specific_allowance_vnd": specific * 1_000_000,
            "total_allowance_vnd": (general + specific) * 1_000_000,
            "npl_ratio": npl / gross, "allowance_to_npl": (general + specific) / npl,
        })
    current, previous = periods
    if source["sha256"] == BID_LOAN_PDF_HASH:
        for index, entry in enumerate(periods, 1):
            amounts = {row[0]: row[index] * 1_000_000 for row in BID_LOAN_SECTORS}
            if sum(amounts.values()) != entry["gross_loans_vnd"]:
                raise ValueError("BID industry amounts disagree with customer loan groups")
            entry["sector_loans_vnd"] = amounts
            entry["sector_fractions"] = {k: v / entry["gross_loans_vnd"] for k, v in amounts.items()}
    conflicts = []
    for key, expected in (
        ("bank_customer_loans_gross", current["gross_loans_vnd"]),
        ("bank_customer_loan_allowance_signed", -current["total_allowance_vnd"]),
    ):
        observed = metrics.get(key, {}).get("value")
        if observed is not None and observed != expected:
            conflicts.append(key)
    return {
        "periods": periods, "source": source, "provider_statement_conflicts": conflicts,
        "npl_ratio_change": current["npl_ratio"] - previous["npl_ratio"],
        "allowance_to_npl_change": current["allowance_to_npl"] - previous["allowance_to_npl"],
        "scope": "BIDV consolidated customer loans only. NPL = groups 3–5; coverage uses general plus specific customer-loan allowances as positive amounts. These accounting ratios do not establish regulatory capital adequacy or provision sufficiency.",
    }


def extend(book, add, *, valuation_raw=None, asof, observed_at):
    balance = book["balance"].get("quarters", [])
    income = book["income"].get("quarters", [])
    if not balance or not income:
        return {}
    last = max(balance, key=period)
    end = period(last)
    latest_income = max(income, key=period)

    def key(kind, title):
        keys = [
            k
            for k, label in book[kind]["fields"].items()
            if label.strip().casefold() == title.casefold()
        ]
        return keys[0] if len(keys) == 1 else None

    nii = key("income", FLOWS["bank_net_interest_income_ttm"])
    dep = key("balance", STOCKS["bank_customer_deposits"])
    if (
        not nii
        or not dep
        or number(latest_income.get(nii)) is None
        or number(last.get(dep)) is None
    ):
        return {}
    stamp = f"{end[0]}-Q{end[1]} public:{str(last.get('publicDate', ''))[:10]}"
    source = "Vietcap published banking statements; Python arithmetic"
    proof = {
        "sector": "bank",
        "balance_period": list(end),
        "flows": {},
        "scope": "Accounting balance-sheet ratios are not SBV regulatory ratios; provider NIM/CASA/NPL are observed comparison data, not independently reconstructed from notes.",
    }
    ambiguous_balance = sum(period(r) == end for r in balance) != 1
    proof["ambiguous_balance_period"] = ambiguous_balance
    stocks = {}
    for name, title in STOCKS.items():
        k = key("balance", title)
        value = number(last.get(k)) if k and not ambiguous_balance else None
        stocks[name] = value
        add(
            name,
            value,
            "VND",
            f"Provider field {k}: {title}; published period-end stock",
            source,
            stamp,
        )
    gross = stocks["bank_customer_loans_gross"]
    net = stocks["bank_customer_loans_net"]
    allowance = stocks["bank_customer_loan_allowance_signed"]
    reconcile = (
        all(v is not None for v in (gross, net, allowance))
        and gross > 0
        and allowance <= 0
        and abs(gross + allowance - net) <= max(1, gross * 1e-9)
    )
    proof["loan_net_reconciliation"] = {
        "verified": reconcile,
        "gross": gross,
        "allowance_signed": allowance,
        "net": net,
        "formula": "gross + non-positive allowance = net within max(1 VND,1e-9 gross)",
    }
    deposits = stocks["bank_customer_deposits"]
    ratio = (
        gross / deposits
        if gross is not None and gross > 0 and deposits is not None and deposits > 0
        else None
    )
    add(
        "bank_accounting_loan_deposit_ratio",
        ratio,
        "fraction",
        "Gross customer loans / customer deposits at same period-end; excludes interbank and issued papers; NOT SBV regulatory LDR or a test against regulatory limits",
        source,
        stamp,
    )
    add(
        "bank_loan_allowance_ratio",
        -allowance / gross if reconcile else None,
        "fraction",
        "Negative loan allowance / gross customer loans; requires gross + signed allowance = net; not NPL ratio or NPL coverage",
        source,
        stamp,
    )
    values, windows = {}, {}
    for name, title in FLOWS.items():
        k = key("income", title)
        value, check, window = ttm(book["income"], k)
        periods = [period(r) for r in income]
        if len(periods) != len(set(periods)):
            value = None
            check = {
                **check,
                "basis": "unverified",
                "reason": "Duplicate income statement periods; do not select a row or sum",
            }
        proof["flows"][name] = check
        values[name], windows[name] = value, window
        dated = f"{period(latest_income)[0]}-Q{period(latest_income)[1]} public:{str(latest_income.get('publicDate', ''))[:10]}"
        add(
            name,
            value,
            "VND",
            "TTM four contiguous quarters; quarter/FY reconciliation basis "
            + check["basis"]
            + "; "
            + title
            + "; preserves accounting sign. "
            + check["reason"],
            source,
            dated,
        )

    def same(*names):
        return (
            all(values[n] is not None for n in names)
            and len({tuple(windows[n]) for n in names}) == 1
        )

    toi, opex, nii_name = (
        "bank_operating_income_ttm",
        "bank_operating_expense_signed_ttm",
        "bank_net_interest_income_ttm",
    )
    cir = (
        -values[opex] / values[toi]
        if same(toi, opex) and values[toi] > 0 and values[opex] <= 0
        else None
    )
    add(
        "bank_cost_income_ratio_ttm",
        cir,
        "fraction",
        "-Signed operating expense TTM / operating income TTM; requires aligned reconciled flows and non-positive expense; accounting CIR, not an adjusted issuer measure",
        source,
        dated,
    )
    noninterest = values[toi] - values[nii_name] if same(toi, nii_name) else None
    add(
        "bank_noninterest_income_ttm",
        noninterest,
        "VND",
        "Operating income TTM - net interest income TTM; same reconciled window; can be negative",
        source,
        dated,
    )

    cash = book.get("cash", {})
    cash_rows = cash.get("quarters", [])
    if cash_rows and any(key("cash", title) for title in CASH_INTEREST.values()):
        cash_row = max(cash_rows, key=period)
        cash_date = f"{period(cash_row)[0]}-Q{period(cash_row)[1]} public:{str(cash_row.get('publicDate', ''))[:10]}"
        quarters = [period(row) for row in cash_rows]
        years = [row["yearReport"] for row in cash.get("years", [])]
        unambiguous = len(set(quarters)) == len(quarters) and len(set(years)) == len(years)
        proof["cash_interest_flows"] = {}
        for name, title in CASH_INTEREST.items():
            if unambiguous:
                value, check, _ = ttm(cash, key("cash", title))
            else:
                value, check = None, {"basis": "unverified", "reason": "Duplicate cash-flow periods."}
            proof["cash_interest_flows"][name] = check
            add(
                name,
                value,
                "VND",
                f"{title}; signed cash-flow statement TTM over four contiguous quarters. "
                f"{check['reason']} Distinct from income-statement interest income/expense.",
                source,
                cash_date,
            )

    candidates = []
    raw = (valuation_raw or {}).get("data") or []
    if isinstance(raw, list):
        for row in raw:
            try:
                if (int(row["yearReport"]), int(row["quarter"])) == end:
                    candidates.append(row)
            except (KeyError, TypeError, ValueError):
                pass
    observed = (
        observed_at if isinstance(observed_at, datetime) else datetime.fromisoformat(observed_at)
    )
    current = observed.tzinfo is not None and observed.astimezone(TZ).date().isoformat() == asof
    chosen = (
        candidates[0]
        if current
        and not ambiguous_balance
        and len(candidates) == 1
        and period(latest_income) == end
        else {}
    )
    proof["provider_comparison"] = {
        "status": "observed_unverified_methodology" if chosen else "withheld",
        "observed_at": observed.isoformat(),
        "period": list(end),
        "matching_rows": len(candidates),
        "reason": "Current observation only, same published balance/income period, unique provider row; provider lookback, adjustments and note denominators not independently verified. Signed ratios preserved; no silent abs/percentage conversion.",
    }
    for name, k in PROVIDER.items():
        add(
            name,
            number(chosen.get(k)) if chosen else None,
            "fraction",
            f"Provider {k} at {end[0]}-Q{end[1]}, observed {observed.isoformat()}; definition/lookback not independently verified; signed source ratio, not canonical reconstructed ratio",
            "Vietcap statistics-financial current observation",
            stamp,
        )
    return proof
