"""Dated cross-sectional statement screens for the HOSE VNFIN SELECT banking subset."""

import json
import time
from datetime import date, datetime
from pathlib import Path
from typing import Literal

import requests
from langchain_core.tools import tool

from desktop import vietnam
from desktop.issuer_governance import verified_document

UNIVERSE = {
    "name": "Ngân hàng trong danh mục VNFIN SELECT kỳ 10/2026",
    "url": "https://staticfile.hsx.vn/Uploads/UploadDocuments/2510735/2.%2020261102%20VNFIN%20SELECT%20ky%2010.2026%20.pdf",
    "sha256": "d55e85721576689a3d21c8c996b3849a157a3081a86d554cf5d6a5e0ff794e71",
    "available_by": "2026-11-03",
    "members": (
        "ACB", "BID", "CTG", "EIB", "HDB", "LPB", "MBB", "MSB", "NAB", "OCB",
        "SHB", "SSB", "STB", "TCB", "TPB", "VAB", "VCB", "VIB", "VPB",
    ),
}
LINES = {
    "total_assets": ("balance", "TOTAL ASSETS", "Tổng tài sản"),
    "pretax_profit": ("income", "Net Accounting Profit/(loss) before tax", "Lợi nhuận trước thuế"),
    "net_profit": ("income", "Net profit/(loss) after tax", "Lợi nhuận sau thuế"),
    "net_interest_income": ("income", "Net Interest Income", "Thu nhập lãi thuần"),
}
UPSTREAM = "https://github.com/tauricresearch/TradingAgents/blob/121265d18d467ac717f7af99cb0d669c15d2e73c/src/tools/screen.ts"
SCOPE = (
    "Fixed HOSE banking subset in the 10/2026 VNFIN SELECT edition. No whole-market rank or claim of "
    "current membership. Vietcap annual statement rows in VND, with a shared analysis-date cutoff. "
    "Dates are provider labels. Exact fiscal year-ends are shown only if served, and revisions "
    "and consolidation scope can differ by issuer. "
    "Rankings are accounting comparisons rather than investment ratings."
)


def _date_prefix(value):
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10]).isoformat()
        except ValueError:
            pass
    return None


def _annual_lines(book, ticker, years, asof, observed, urls, *, issuer_code=None):
    issuer_code = issuer_code or ticker
    result, missing = {}, {}
    for term, (kind, title, _) in LINES.items():
        statement = book.get(kind) or {}
        keys = [
            key for key, name in statement.get("fields", {}).items()
            if isinstance(name, str) and name.strip().casefold() == title.casefold()
        ]
        result[term], missing[term] = {}, {}
        for year in years:
            values = []
            if len(keys) == 1:
                for row in statement.get("years", ()):
                    if (
                        row.get("ticker") != ticker or row.get("organCode") != issuer_code
                        or row.get("yearReport") != year or row.get("lengthReport") != 5
                    ):
                        continue
                    published = _date_prefix(row.get("publicDate"))
                    revised = _date_prefix(row.get("updateDate"))
                    raw_value = row.get(keys[0])
                    value = vietnam._number(raw_value) if type(raw_value) is not bool else None
                    if (
                        not published or published > asof
                        or row.get("updateDate") and not revised
                        or revised and revised > asof
                        or not revised and observed[:10] != asof
                        or value is None or term == "total_assets" and value <= 0
                    ):
                        continue
                    values.append({
                        "value": value, "period_end": _date_prefix(row.get("periodEnd")), "published": published,
                        "provider_update": revised, "source_url": urls[kind], "unit": "VND",
                    })
            # Duplicate identical rows are harmless. Conflicting versions of one period are withheld.
            unique = {json.dumps(row, sort_keys=True): row for row in values}
            if len(unique) == 1:
                result[term][str(year)], = unique.values()
            else:
                missing[term][str(year)] = (
                    "Conflicting annual rows" if unique else
                    "No dated eligible annual value" if len(keys) == 1 else "Statement field not identified"
                )
    return {"values": result, "missing": missing}


def _fetch_member(session, ticker, years, asof, observed, target):
    endpoint = f"{vietnam.FINANCE}/{ticker}/financial-statement"
    urls = {
        "income": endpoint + "?section=INCOME_STATEMENT",
        "balance": endpoint + "?section=BALANCE_SHEET",
    }
    if target.get("ticker") == ticker + ".VN" and all(target.get("statements", {}).get(k) for k in urls):
        book = target["statements"]
    else:
        schema = vietnam._request(session, endpoint + "/metrics").get("data")
        if not isinstance(schema, dict):
            raise ValueError("Vietcap statement field metadata unavailable")
        raw = {key: vietnam._request(session, url) for key, url in urls.items()}
        book = vietnam.statements(raw, schema, asof)
    issuer_codes = {
        row["organCode"] for kind in urls for row in book[kind].get("years", ())
        if row.get("ticker") == ticker and isinstance(row.get("organCode"), str)
    }
    if not issuer_codes.difference({ticker}):
        return _annual_lines(book, ticker, years, asof, observed, urls)
    identity_url = f"{vietnam.FINANCE}/details?ticker={ticker}"
    identity = vietnam._request(session, identity_url).get("data") or {}
    code = identity.get("organCode")
    if identity.get("ticker") != ticker or not isinstance(code, str) or code not in issuer_codes:
        raise ValueError("Vietcap issuer code could not be reconciled with the ticker")
    return {
        **_annual_lines(book, ticker, years, asof, observed, urls, issuer_code=code),
        "issuer_identity": {"provider_issuer_code": code, "source_url": identity_url},
    }


def load(target, cache_dir, *, now=None):
    if (
        target.get("provider") != "Vietcap public market data"
        or vietnam.symbol(target["ticker"]) not in UNIVERSE["members"]
    ):
        return None
    asof = target["analysis_date"]
    if asof < UNIVERSE["available_by"]:
        return None
    now = (now or datetime.now(vietnam.TZ)).astimezone(vietnam.TZ)
    if asof > now.date().isoformat():
        return None
    path = Path(cache_dir) / "industry-screen" / f"VNFINSELECT_202610_{asof}_v2.json"
    if path.is_file() and not path.is_symlink():
        try:
            previous = json.loads(path.read_text())
            stamp = datetime.fromisoformat(previous["observed_at"])
            valid = previous["asof"] == asof and previous["universe"]["sha256"] == UNIVERSE["sha256"]
            if valid and 0 <= (now - stamp).total_seconds() < (3600 if previous["read_complete"] else 300):
                return previous
        except (OSError, ValueError, KeyError, TypeError):
            pass

    year = date.fromisoformat(asof).year - 1
    years = tuple(range(year - 2, year + 1))
    dataset = {
        "universe": {**UNIVERSE, "members": list(UNIVERSE["members"])}, "asof": asof,
        "observed_at": now.isoformat(), "fiscal_years": list(years[1:]), "latest_fiscal_year": year,
        "members": {}, "unread": {}, "read_complete": False, "scope": SCOPE, "upstream_method": UPSTREAM,
    }
    try:
        verified_document(UNIVERSE, cache_dir)
    except (OSError, ValueError, requests.RequestException) as exc:
        dataset["reason"] = "Danh mục HOSE chưa xác minh được · " + type(exc).__name__
        return dataset

    deadline = time.monotonic() + 75
    consecutive_failures = 0
    with requests.Session() as session:
        session.headers.update(vietnam.VIETCAP_HEADERS)
        for ticker in UNIVERSE["members"]:
            if time.monotonic() >= deadline or consecutive_failures >= 3:
                dataset["unread"][ticker] = "Nguồn chậm hoặc không khả dụng, đã dừng lượt đọc"
                continue
            try:
                dataset["members"][ticker] = _fetch_member(session, ticker, years, asof, now.isoformat(), target)
                consecutive_failures = 0
            except (OSError, ValueError, TypeError, KeyError, requests.RequestException) as exc:
                dataset["unread"][ticker] = "Không đọc được bảng · " + type(exc).__name__
                consecutive_failures += 1
                if isinstance(exc, requests.HTTPError) and getattr(exc.response, "status_code", None) in (403, 429):
                    consecutive_failures = 3
    dataset["read_complete"] = not dataset["unread"]
    available = {
        int(year)
        for ticker in dataset["members"].values()
        for line in ticker["values"].values()
        for year in line
    }
    dated_years = available.intersection(dataset["fiscal_years"])
    dataset["latest_fiscal_year"] = max(dated_years, default=year)
    vietnam.write_json(path, dataset)
    return dataset


def rank(data, line, fiscal_year, rank_by="value", order="desc", top=10, *, ticker=None):
    if line not in LINES or fiscal_year not in data["fiscal_years"]:
        raise ValueError("Choose a supported statement line and completed fiscal year.")
    if rank_by not in ("value", "change") or order not in ("desc", "asc") or not 1 <= top <= 25:
        raise ValueError("Choose value/change, asc/desc and top from 1 to 25.")
    current, previous = str(fiscal_year), str(fiscal_year - 1)
    results, excluded = [], {}
    for symbol, book in data["members"].items():
        records = book["values"][line]
        if current not in records:
            excluded[symbol] = book["missing"][line][current]
            continue
        row = {"ticker": symbol, **records[current]}
        if book.get("issuer_identity"):
            row["issuer_identity"] = book["issuer_identity"]
        before = records.get(previous)
        if before and before["value"] > 0 and before["unit"] == row["unit"]:
            row["change_pct"] = round((row["value"] - before["value"]) / before["value"] * 100, 2)
        else:
            row["change_pct"] = None
            if rank_by == "change":
                excluded[symbol] = "Prior annual value unavailable or nonpositive"
                continue
        row["prior"] = before
        results.append(row)
    key = "change_pct" if rank_by == "change" else "value"
    results.sort(key=lambda row: ((-1 if order == "desc" else 1) * row[key], row["ticker"]))
    previous_score, place = None, None
    for index, row in enumerate(results, 1):
        if row[key] != previous_score:
            place, previous_score = index, row[key]
        row["rank"] = place
    return {
        "line": line, "fiscal_year": fiscal_year, "rank_by": rank_by, "order": order,
        "eligible": len(results), "ranked": results[:top],
        "target": next((row for row in results if row["ticker"] == ticker), None),
        "unit": "VND", "asof": data["asof"], "scope": data["scope"],
        "universe_name": data["universe"]["name"], "universe_source": data["universe"]["url"],
        "members_expected": len(data["universe"]["members"]), "members_read": len(data["members"]),
        "members_withheld": excluded, "members_unread": data["unread"],
        "read_complete": data["read_complete"], "complete": data["read_complete"] and not excluded,
    }


def compact(data, ticker):
    symbol = vietnam.symbol(ticker)
    year = data["latest_fiscal_year"]
    def row_summary(row):
        return {key: row[key] for key in ("ticker", "value", "rank", "change_pct")} if row else None

    summary = {}
    for key in LINES:
        options = {}
        for direction in ("value", "change"):
            row = rank(data, key, year, direction, top=2, ticker=symbol)
            options[direction] = {
                "eligible": row["eligible"], "target": row_summary(row["target"]),
                "ranked": [row_summary(item) for item in row["ranked"]],
            }
        summary[key] = options
    return {
        "fiscal_year": year, "asof": data["asof"], "observed_at": data["observed_at"], "scope": data["scope"],
        "universe": data["universe"], "read_complete": data["read_complete"], "unread": data["unread"],
        "lines": summary, **({"reason": data["reason"]} if "reason" in data else {}),
    }


def make_tool(data, ticker):
    symbol = vietnam.symbol(ticker)

    @tool
    def screen(
        line: Literal["total_assets", "pretax_profit", "net_profit", "net_interest_income"],
        fiscal_year: int,
        rank_by: Literal["value", "change"] = "value",
        order: Literal["desc", "asc"] = "desc",
        top: int = 10,
    ) -> str:
        """Rank banks in the dated HOSE VNFIN SELECT sample by one annual VND statement line or year-on-year percent change."""
        return json.dumps(rank(data, line, fiscal_year, rank_by, order, top, ticker=symbol), ensure_ascii=False)

    return screen


def report(data, ticker):
    evidence = compact(data, ticker)
    text = (
        f"\n### Sàng lọc ngân hàng theo báo cáo năm {evidence['fiscal_year']}\n\n"
        f"Mẫu [{data['universe']['name']}]({data['universe']['url']}) có "
        f"{len(data['universe']['members'])} mã. Bảng đọc được {len(data['members'])} mã. "
        f"Ngày giới hạn công bố {data['asof']}. Chỉ tiêu xếp theo thứ tự giảm dần.\n\n"
    )
    if data.get("reason"):
        return text + data["reason"] + ".\n"
    text += "| Chỉ tiêu | Giá trị của mã (tỷ đồng) | Hạng giá trị | Tăng trưởng năm | Hạng tăng trưởng |\n"
    text += "|---|---:|---:|---:|---:|\n"
    for line, (_, _, label) in LINES.items():
        size, change = (evidence["lines"][line][key] for key in ("value", "change"))
        target, prior = size["target"], change["target"]
        amount = f"{target['value'] / 1e9:,.1f}".replace(",", " ").replace(".", ",") if target else "—"
        size_rank = f"{target['rank']}/{size['eligible']}" if target else "—"
        growth = f"{prior['change_pct']:.2f}%".replace(".", ",") if prior else "—"
        growth_rank = f"{prior['rank']}/{change['eligible']}" if prior else "—"
        text += f"| {label} | {amount} | {size_rank} | {growth} | {growth_rank} |\n"
    unread = ", ".join(data["unread"])
    if unread:
        text += f"\nChưa đọc được bảng số liệu của {unread}.\n"
    return text + (
        "\nHạng tăng trưởng chỉ tính khi có số cùng chỉ tiêu và năm trước dương. "
        f"[Phương pháp sàng lọc TradingAgents]({data['upstream_method']}).\n"
    )
