"""Published VSDC dividend notices, indexed by shareholder record date."""

import hashlib
import json
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from unicodedata import normalize

import requests
from bs4 import BeautifulSoup

from desktop.share_registry import (
    ROOT,
    _dated_registration,
    _notice_time,
    fetch_registry,
    integer,
    parse,
    response_text,
    sanitized_page,
)
from desktop.vietnam import TZ, symbol, write_json

SCOPE = (
    "Cash entitlements stated in public VSDC notices for record dates in the previous 365 days. "
    "Payment dates are scheduled; later amendments or realized payments are not verified. "
    "Amounts use the shares eligible at each record date, before tax and without corporate-action adjustment."
)
MAX_PAGES = 20
MAX_NOTICES = 12


def text(node):
    return normalize("NFC", " ".join(node.get_text(" ", strip=True).split())) if node else ""


def cash_title(title, ticker):
    return title.startswith(ticker + ":") and bool(re.search(r"cổ tức.*\btiền\b", title, re.I))


def stock_title(title, ticker):
    return title.startswith(ticker + ":") and (
        bool(re.search(r"cổ tức.*bằng cổ phiếu|phát hành cổ phiếu để chi trả cổ tức", title, re.I))
        or capitalization_title(title)
    )


def capitalization_title(title):
    return bool(re.search(
        r"(?:phát hành cổ phiếu để|nhận cổ phiếu phát hành (?:để|do thực hiện))"
        r" tăng vốn (?:cổ phần|điều lệ) từ nguồn vốn chủ sở hữu",
        title, re.I,
    ))


def parse_notice(raw, ticker, isin, record_date, cutoff, *, stock=False):
    page = sanitized_page(raw)
    title = text(page.select_one("h3.title-category"))
    published = _notice_time(page.select_one(".time-newstcph"))
    body = text(page.select_one(".content-category"))
    if published > cutoff:
        return None
    title_matches = stock_title if stock else cash_title
    if not title_matches(title, ticker) or not re.search(rf"Mã ISIN:\s*{re.escape(isin)}\b", body):
        raise ValueError("Dividend issuer identity differs from registry")
    if not re.search(rf"Mã chứng khoán:\s*{re.escape(ticker)}\b", body):
        raise ValueError("Dividend ticker differs from registry")
    record = re.findall(r"Ngày đăng ký cuối cùng:\s*(\d{2}/\d{2}/\d{4})", body)
    if len(record) != 1 or datetime.strptime(record[0], "%d/%m/%Y").date() != record_date:
        raise ValueError("Dividend record date differs from registry listing")
    common = {
        "title": title, "published": published.isoformat(), "record_date": record_date.isoformat(),
        "sha256": hashlib.sha256(str(page).encode()).hexdigest(),
    }
    if stock:
        ratio = re.findall(
            r"Tỷ lệ thực hiện:\s*(?:(?:\+\s*)?(Đối với cổ phiếu phổ thông):\s*)?"
            r"(\d+)\s*:\s*(\d+(?:,\d{1,6})?)(?![\d.,])", body, re.I,
        )
        if len(ratio) != 1:
            raise ValueError("Stock entitlement requires one unambiguous ratio")
        ordinary, held, issued_text = ratio[0]
        whole, _, fractional = issued_text.partition(",")
        held, issued = int(held) * 10 ** len(fractional), int(whole + fractional)
        if min(held, issued) <= 0:
            raise ValueError("Stock entitlement ratio must be positive")
        return {
            **common, "held": held, "issued": issued,
            "capitalization": capitalization_title(title),
            **({"eligible_share_class": "ordinary"} if ordinary else {}),
            "fractional_round_down": bool(re.search(
                r"làm tròn xuống đến hàng đơn vị.{0,125}phần lẻ.{0,125}hủy bỏ", body, re.I,
            )),
        }
    payment = re.findall(r"Ngày thanh toán:\s*(\d{1,2}/\d{1,2}/\d{4})", body)
    if not payment and not stock_title(title, ticker):
        payment = re.findall(r"Thời gian thực hiện:\s*(\d{1,2}/\d{1,2}/\d{4})", body)
    amounts = re.findall(r"\b0?1 cổ phiếu (?:được nhận|nhận được)\s+([\d.]+)\s+đồng\b", body, re.I)
    if len(payment) != 1 or len(amounts) != 1:
        raise ValueError("Missing or ambiguous cash entitlement fields")
    scheduled = datetime.strptime(payment[0], "%d/%m/%Y").date()
    amount = integer(amounts[0])
    if scheduled < record_date or amount <= 0:
        raise ValueError("Cash entitlement contradicts registry date or amount")
    return {
        **common, "scheduled_payment_date": scheduled.isoformat(), "cash_vnd_per_eligible_share": amount,
    }


def _stock_notices(candidates, ticker, isin, cutoff, session):
    rights = {"records": [], "warnings": [], "unverified_record_dates": []}
    if len(candidates) > MAX_NOTICES:
        rights["warnings"].append("VSDC stock-dividend notice limit reached")
        rights["unverified_record_dates"].extend(day.isoformat() for _, day in candidates[MAX_NOTICES:])
    for url, day in candidates[:MAX_NOTICES]:
        try:
            raw = response_text(session.get(url, timeout=(8, 20)))
            notice = parse_notice(raw, ticker, isin, day, cutoff, stock=True)
            if notice is not None:
                rights["records"].append({**notice, "url": url})
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            rights["warnings"].append("VSDC stock-dividend notice withheld: " + type(exc).__name__)
            rights["unverified_record_dates"].append(day.isoformat())
    return rights


def load(ticker, asof, cache_dir, *, now=None, session=None, issuer_page=None):
    ticker = symbol(ticker)
    now = (now or datetime.now(TZ)).astimezone(TZ)
    target = date.fromisoformat(asof)
    start = target - timedelta(days=365)
    cutoff = min(now, datetime.combine(target, time.max, TZ))
    path = Path(cache_dir) / "vn-registry" / ticker / (asof + ".cash-dividends-v8.json")
    result = {"status": "unavailable", "asof": asof, "scope": SCOPE, "records": [],
              "warnings": [], "record_window_start": start.isoformat(), "observed_at": now.isoformat()}
    if target > now.date():
        return {**result, "status": "withheld"}
    if path.is_file() and not path.is_symlink():
        try:
            cached = json.loads(path.read_text())
            observed = datetime.fromisoformat(cached["observed_at"]).astimezone(TZ)
            if cached["asof"] == asof and observed <= now and (
                observed.date() == target < now.date() and observed_empty_sample(cached)
                or now - observed < timedelta(hours=6)
            ):
                return cached
        except (OSError, TypeError, KeyError, ValueError):
            pass
    session = session or requests.Session()
    try:
        issuer_url, raw = (issuer_page or fetch_registry)(ticker, session)
        identity = parse(raw, ticker, now.date().isoformat())
        result["source_url"] = issuer_url
        page = BeautifulSoup(raw, "html.parser")
        listing = page.select_one("#divlistArticlesTCPH_THQ")
        if listing is None:
            raise ValueError("Missing VSDC corporate-rights listing")
        token = page.select_one('meta[name="__VPToken"]')
        headers = {"__VPToken": token["content"]} if token else {}
        candidates = {}
        historical_candidates = {}
        stock_candidates = {}
        upcoming_candidates = {}
        listing_warnings = []
        seen_pages = set()
        listing_hash = hashlib.sha256()
        rows_reviewed = 0
        oldest_record_date = None
        listing_complete = False
        for index in range(1, MAX_PAGES + 1):
            table = listing.select_one("table")
            if table is None:
                raise ValueError("Missing VSDC corporate-rights table")
            entries = [row.find_all("td", recursive=False) for row in table.select("tbody tr")]
            if not entries and index > 1:
                listing_warnings.append("VSDC corporate-rights pagination returned an empty continuation")
                break
            page_key = tuple(tuple(text(cell) for cell in cells[1:]) for cells in entries)
            if page_key in seen_pages:
                listing_warnings.append("VSDC corporate-rights pagination repeated a page")
                break
            seen_pages.add(page_key)
            rows_reviewed += len(entries)
            for cells in entries:
                if len(cells) != 3:
                    raise ValueError("Invalid VSDC corporate-rights row")
                day = datetime.strptime(text(cells[1]), "%d/%m/%Y").date()
                oldest_record_date = min(oldest_record_date, day) if oldest_record_date else day
                link = cells[2].select_one("a[href]")
                title = text(link)
                if not title.startswith(ticker + ":"):
                    raise ValueError("VSDC corporate-rights row lacks the requested ticker")
                href = link["href"]
                listing_hash.update(json.dumps([day.isoformat(), title, href]).encode() + b"\n")
                cash, stock = cash_title(title, ticker), stock_title(title, ticker)
                buckets = (
                    (candidates, cash and start < day <= target),
                    (historical_candidates, cash and day <= start),
                    (stock_candidates, stock and start < day <= target),
                    (upcoming_candidates, stock and day > target),
                )
                for bucket, matches in buckets:
                    if not matches:
                        continue
                    if not re.fullmatch(r"/(?:vi/)?ad1?/[1-9]\d{0,8}", href):
                        raise ValueError("Invalid VSDC dividend notice link")
                    url = ROOT + href
                    if any(url in seen and seen[url] != day for seen, _ in buckets):
                        raise ValueError("Conflicting VSDC dividend record dates")
                    bucket[url] = day
            if not listing.select_one("#next"):
                listing_complete = True
                break
            if index == MAX_PAGES:
                listing_warnings.append("VSDC corporate-rights page limit reached")
                break
            try:
                fragment = response_text(session.post(
                    ROOT + "/isuisser-thq/search",
                    json={"SearchKey": issuer_url.rsplit("/", 1)[-1], "CurrentPage": index + 1, "RecordOnPage": 10},
                    headers=headers, timeout=(8, 20),
                ))
            except (requests.RequestException, ValueError) as exc:
                listing_warnings.append(f"VSDC corporate-rights page {index + 1} unavailable: {type(exc).__name__}")
                break
            listing = BeautifulSoup(fragment, "html.parser")
        result["listing_pages_reviewed"] = len(seen_pages)
        result["listing_rows_reviewed"] = rows_reviewed
        result["listing_coverage"] = {
            "terminal_page_reached": listing_complete,
            "oldest_record_date": oldest_record_date.isoformat() if oldest_record_date else None,
            "cash_candidates_in_window": len(candidates),
            "listing_sha256": listing_hash.hexdigest(),
            "scope": "Public VSDC corporate-rights listing reviewed by record date; it may omit notices or later revisions.",
        }
        result["warnings"].extend(listing_warnings)
        if len(candidates) > MAX_NOTICES:
            result["warnings"].append("VSDC cash-dividend notice limit reached")
        for url, day in list(candidates.items())[:MAX_NOTICES]:
            try:
                raw = response_text(session.get(url, timeout=(8, 20)))
                notice = parse_notice(raw, ticker, identity["isin"], day, cutoff)
                if notice is not None:
                    result["records"].append({**notice, "url": url})
            except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
                result["warnings"].append("VSDC cash-dividend notice withheld: " + type(exc).__name__)
        stock_rights = _stock_notices(
            sorted(stock_candidates.items(), key=lambda item: item[1], reverse=True), ticker, identity["isin"], cutoff, session,
        )
        stock_rights["warnings"].extend(listing_warnings)
        stock_rights["status"] = (
            "partial" if stock_rights["warnings"] else "available" if stock_rights["records"] else "empty_sample"
        )
        stock_rights["scope"] = (
            "Published VSDC stock distributions with record dates in the previous 365 days. "
            "Ratios and record dates describe the notices. The notices do not verify the resulting registered balance."
        )
        first_cash = min((row["record_date"] for row in result["records"]), default=None)
        if (
            first_cash
            and any(row["record_date"] >= first_cash for row in stock_rights["records"])
            and not any(day >= first_cash for day in stock_rights["unverified_record_dates"])
        ):
            try:
                balance, _ = _dated_registration(page, identity, ticker, asof, session)
                if datetime.fromisoformat(balance["notice_published"]) <= cutoff:
                    stock_rights["balance_notice"] = balance
            except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
                stock_rights["registration_warning"] = "VSDC stock-dividend registration unconfirmed: " + type(exc).__name__
        result["stock_rights"] = stock_rights
        upcoming = _stock_notices(
            sorted(upcoming_candidates.items(), key=lambda item: item[1]), ticker, identity["isin"], cutoff, session,
        )
        upcoming["warnings"].extend(listing_warnings)
        upcoming["status"] = (
            "partial" if upcoming["warnings"] else "available" if upcoming["records"] else "empty_sample"
        )
        upcoming["scope"] = (
            "Published VSDC stock distributions with future record dates, as observed in the issuer listing. "
            "Scheduled entitlements only. Excluded from registered shares, valuation and trailing cash yield. "
            "An empty sample does not establish absence of future distributions."
        )
        result["upcoming_stock_rights"] = upcoming
        result["status"] = "partial" if result["warnings"] else "available" if result["records"] else "empty_sample"
        if observed_empty_sample(result) and historical_candidates:
            latest_day = max(historical_candidates.values())
            links = [url for url, day in historical_candidates.items() if day == latest_day]
            history = {"status": "unverified", "record_date": latest_day.isoformat(), "urls": links}
            if len(links) == 1:
                url, = links
                try:
                    raw = response_text(session.get(url, timeout=(8, 20)))
                    notice = parse_notice(raw, ticker, identity["isin"], latest_day, cutoff)
                    if notice:
                        history = {"status": "verified", **notice, "url": url}
                except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
                    history["reason"] = "Historical cash notice withheld: " + type(exc).__name__
            result["latest_historical_cash"] = history
        write_json(path, result)
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        result["warnings"].append("VSDC cash-dividend listing unavailable: " + reason)
    return result


def observed_empty_sample(data):
    """Qualify an empty observation only for the observed record-date window."""
    coverage = data.get("listing_coverage", {})
    oldest = coverage.get("oldest_record_date")
    start = data.get("record_window_start")
    return bool(
        data.get("status") == "empty_sample" and data.get("records") == []
        and data.get("warnings") == [] and data.get("source_url")
        and (data.get("observed_at") or "")[:10] == data.get("asof")
        and coverage.get("terminal_page_reached") is True
        and oldest and start and oldest <= start
        and coverage.get("cash_candidates_in_window") == 0
    )


def metrics(data):
    rows = data["records"]
    day = max((row["record_date"] for row in rows), default=None)
    latest = [row for row in rows if row["record_date"] == day]
    row = latest[0] if len(latest) == 1 and data["status"] == "available" else None
    empty = observed_empty_sample(data)
    historical = data.get("latest_historical_cash") or {}
    formula = "Latest uniquely identified VSDC cash entitlement per share at its record date, before tax."
    status = "available" if row else "missing"
    if not row and empty:
        if historical.get("status") == "verified":
            row, day, status = historical, historical["record_date"], "available"
            formula += " Historical amount on the original share basis; outside the trailing 365-day window."
        elif not historical:
            status = "not_applicable"
            formula += " No matching cash-entitlement notice in the reviewed VSDC listing."
    return {
        "latest_cash_dividend_per_eligible_share": {
            "value": row["cash_vnd_per_eligible_share"] if row else None,
            "unit": "VND/share",
            "formula": formula,
            "source": row["url"] if row else data.get("source_url", ROOT),
            "asof": day or data["asof"],
            "status": status,
        }
    }


def rebase_entitlements(rows, registry, rights, asof):
    first = min(row["record_date"] for row in rows)
    changes = [
        event for event in registry["registration_history"]
        if event["change"] != 0 and first <= event["date"] <= asof
    ]
    notices = [row for row in rights.get("records", []) if first <= row["record_date"] <= asof]
    unverified = rights.get("unverified_record_dates")
    if (any(first <= day <= asof for day in unverified) if unverified is not None else rights.get("warnings")):
        raise ValueError("Stock-dividend rights could not be verified")
    if not changes and not notices:
        return sum(row["cash_vnd_per_eligible_share"] for row in rows), None
    if len(changes) != 1 or len(notices) != 1:
        raise ValueError("Intervening registration changes and stock-dividend rights do not match")
    event, = changes
    notice, = notices
    balance = rights.get("balance_notice") or {}
    change = event["change"]
    after = registry["registered_shares"]
    record = notice["record_date"]
    capitalization = notice.get("capitalization", False)
    issue_reason = event.get("reason", "").casefold()
    matching_reason = (
        capitalization_title(issue_reason) if capitalization else issue_reason == "trả cổ tức bằng cổ phiếu"
    )
    if (
        balance.get("notice_registration_change") != event
        or not matching_reason
        or notice.get("eligible_share_class") == "ordinary"
        or type(change) is not int or not 0 < change < after
        or not first < record < event["date"] <= balance["notice_published"][:10] <= asof
        or any(record <= row["record_date"] <= event["date"] for row in rows)
    ):
        raise ValueError("Stock entitlement timing or registered-share change does not reconcile")
    nominal = (after - change) * notice["issued"]
    realized = change * notice["held"]
    if realized != nominal and not (
        capitalization and notice.get("fractional_round_down") and realized < nominal
    ):
        raise ValueError("Stock entitlement ratio does not reconcile to the registered issue")
    factor = (after - change) / after
    total = sum(
        row["cash_vnd_per_eligible_share"] * (factor if row["record_date"] < record else 1)
        for row in rows
    )
    return total, factor


def trailing_yield(data, registry, share_proof, close_basis, *, quote_date=None):
    """Price-relative entitlement yield on the reconciled closing share basis."""
    asof = data["asof"]
    price_day = quote_date or asof
    rows = data["records"]
    empty = observed_empty_sample(data)
    record_dates = [row["record_date"] for row in rows]
    rights = data.get("stock_rights", {})
    reason = None
    total = None
    factor = None
    close = close_basis.get("observed_close_vnd")
    if not empty and (data["status"] != "available" or not rows):
        reason = "No complete parsed VSDC cash-entitlement sample"
    elif len(set(record_dates)) != len(record_dates):
        reason = "Multiple notices share a record date; potential amendments or overlapping rights"
    elif any(row["scheduled_payment_date"] > asof for row in rows):
        reason = "At least one published payment is still scheduled after the analysis date"
    elif not share_proof.get("verified") or not registry or not registry.get("registration_history"):
        reason = "Common-share basis is unverified"
    elif (
        price_day > asof or close_basis.get("status") != "anchored"
        or close_basis.get("date") != price_day or not close or close <= 0
    ):
        reason = "No independently anchored price for the canonical completed session"
    elif price_day < asof and (
        registry.get("status") != "available"
        or not registry.get("latest_registration_date") or registry["latest_registration_date"] > price_day
        or not registry.get("registered_shares")
        or registry.get("registered_shares") != share_proof.get("registered_shares")
    ):
        reason = "Cannot reconcile the closing and analysis date share basis"
    elif price_day < asof and (
        any(price_day < day <= asof for day in record_dates)
        or any(price_day < row["record_date"] <= asof for row in rights.get("records", ()))
    ):
        reason = "A shareholder record date falls after the latest completed close"
    elif empty:
        total = 0
    else:
        try:
            total, factor = rebase_entitlements(rows, registry, rights, asof)
        except ValueError as exc:
            reason = str(exc)
    formula = (
        "Sum of pre-tax VSDC cash entitlements with record dates in the prior 365 days "
        "and scheduled payment by analysis date / independently anchored closing price. "
        "Requires a stable share basis or a proportional share issue reconciled to a VSDC registration notice. "
        "Scheduled entitlements are not proof of receipt or reinvestment."
    )
    if factor is not None:
        formula += (
            f" Pre-event entitlements multiplied by the registered pre/post share factor {factor:.10g}; "
            f"rebased cash total {total:.10g} VND/share. Aggregate basis; holder-specific rounding can differ."
        )
    if empty:
        formula += " Zero in the fully paged, same-day VSDC sample; older cash and stock rights are excluded."
    if total is not None:
        formula += f" Cash-entitlement window ends {asof}. The independently anchored close is from {price_day}."
    return {
        "value": total / close if total is not None else None,
        "unit": "fraction",
        "formula": formula if reason is None else formula + " Withheld: " + reason,
        "source": "VSDC corporate-rights notices and share registry; "
        + (close_basis.get("source") or "CafeF") + " actual session close",
        "asof": asof,
        "price_date": price_day if total is not None else None,
        "status": "available" if total is not None else "missing",
    }
