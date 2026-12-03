"""Point-in-time evidence from an issuer's public disclosure index."""

from __future__ import annotations

import hashlib
import json
import re
from contextlib import nullcontext
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import requests

from desktop.company_profile import plain
from desktop.insider_vietnam import folded
from desktop.vietnam import TZ, write_json

BIDV_INDEX = "https://bidv.com.vn/vn/quan-he-nha-dau-tu/thong-tin-co-dong"
BIDV_PATH = "/bidv/quan-he-nha-dau-tu/thong-tin-co-dong/congbothongtin/"
MAX_BYTES = 3_000_000
SUMMARY_LIMIT = 20

INDEX_ROW = re.compile(r"(?ms)\bvar item\s*=\s*\{(.*?)^\s*\};\s*tempData\.push\(item\);")
PUSH_ROW = re.compile(r"tempData\.push\(item\);")
TRADE_TITLE = re.compile(
    r"\b(?:giao dich co phieu|giao dich co phan|(?:ket qua|dang ky) giao dich|"
    r"bao cao ve ngay tro thanh|bao cao ve thay doi so huu|thay doi ty le so huu)\b"
)
HOLDERS = re.compile(
    r"\b(?:nguoi noi bo|co dong noi bo|co dong lon|nguoi co lien quan cua nguoi noi bo)\b"
)
SCOPE = (
    "BIDV official dated disclosure index, as observed on the analysis date. Counts are "
    "publication titles in the requested window. Candidate titles are leads, not verified "
    "trade results. Issuer-level related-party dealings are separate from trades in BID shares. "
    "No matching title cannot establish zero insider activity or universal publication coverage."
)


def parse_bidv_index(raw, observed, asof):
    target = date.fromisoformat(asof)
    if observed.tzinfo is None or observed.astimezone(TZ).date() != target:
        raise ValueError("BIDV disclosure index requires a same-day observation")
    if len(raw) > MAX_BYTES:
        raise ValueError("Oversized BIDV disclosure index")
    text = raw.decode("utf-8")
    if not (
        "<title>Thông tin cổ đông</title>" in text
        and "var tempData = [];" in text
        and "for(var j in tempData)" in text
    ):
        raise ValueError("BIDV disclosure index identity or schema changed")
    rows = INDEX_ROW.findall(text)
    if not rows or len(rows) != len(PUSH_ROW.findall(text)):
        raise ValueError("The BIDV index contains unreadable disclosure rows")
    parsed = []
    paths = set()
    for row in rows:
        title = re.search(r"(?m)^\s*title:\s*formatTitle\('(.*)'\),\s*$", row)
        published = re.search(r"(?m)^\s*publishdate:\s*'(\d{2}/\d{2}/\d{4})',\s*$", row)
        path = re.search(r"(?m)^\s*path:\s*'([^'\r\n]+)'\s*$", row)
        if not title or not published or not path:
            raise ValueError("Disclosure row misses title, publication date or path")
        day = datetime.strptime(published[1], "%d/%m/%Y").date()
        suffix = path[1].removeprefix(BIDV_PATH)
        if not re.fullmatch(r"[a-zA-Z0-9+_.-]+/[a-zA-Z0-9+_.%-]+", suffix):
            raise ValueError("Disclosure row has an unexpected path")
        key = path[1]
        clean_title = plain(title[1])
        if key in paths or not clean_title or len(clean_title) > 500:
            raise ValueError("Duplicate or invalid issuer disclosure title")
        paths.add(key)
        parsed.append({
            "published": day.isoformat(),
            "title": clean_title,
            "url": "https://bidv.com.vn" + quote(key, safe="/+%_-"),
        })
    dates = [row["published"] for row in parsed]
    if dates != sorted(dates, reverse=True):
        raise ValueError("BIDV disclosure date sorting changed")
    start = (target - timedelta(days=365)).isoformat()
    observed_rows = [row for row in parsed if start <= row["published"] <= asof]
    candidates, issuer_dealings = [], []
    for row in observed_rows:
        title = folded(row["title"])
        if TRADE_TITLE.search(title) or ("giao dich" in title and HOLDERS.search(title)):
            candidates.append(row)
        elif "giao dich voi ben co lien quan" in title:
            issuer_dealings.append(row)
    return {
        "ticker": "BID.VN",
        "asof": asof,
        "status": "observed" if dates[-1] <= start and observed_rows else "partial",
        "source_url": BIDV_INDEX,
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "observed_at": observed.astimezone(TZ).isoformat(),
        "window_start": start,
        "window_end": asof,
        "oldest_index_publication": dates[-1],
        "newest_eligible_publication": next((d for d in dates if d <= asof), None),
        "index_record_count": len(parsed),
        "window_record_count": len(observed_rows),
        "window_publications": observed_rows,
        "candidate_notice_count": len(candidates),
        "candidate_notices": candidates,
        "related_party_title_count": len(issuer_dealings),
        "related_party_title_examples": issuer_dealings[:3],
        "scope": SCOPE,
    }


def load(ticker, asof, cache_dir, *, now=None, session=None):
    if ticker != "BID":
        return None
    fixed_clock = now is not None
    now = (now or datetime.now(TZ)).astimezone(TZ)
    target = date.fromisoformat(asof)
    path = Path(cache_dir) / "issuer-disclosures" / "BID" / (asof + ".v1.json")
    prior = None
    if target <= now.date() and path.is_file() and not path.is_symlink():
        try:
            cached = json.loads(path.read_text())
            observed = datetime.fromisoformat(cached["observed_at"])
            if (
                cached["ticker"] == "BID.VN" and cached["asof"] == asof
                and cached["source_url"] == BIDV_INDEX and observed.tzinfo is not None
                and observed.astimezone(TZ).date() == target and observed <= now
            ):
                prior = cached
                if target < now.date() or now - observed < timedelta(hours=1):
                    return cached
        except (OSError, KeyError, TypeError, ValueError):
            pass
    if target != now.date():
        return {
            "ticker": "BID.VN", "asof": asof, "source_url": BIDV_INDEX,
            "status": "withheld", "scope": SCOPE,
            "reason": "No same-day index observation. Later index edits and new records are withheld.",
        }
    try:
        with (
            nullcontext(session) if session else requests.Session() as client,
            client.get(BIDV_INDEX, stream=True, timeout=(6, 18)) as response,
        ):
            response.raise_for_status()
            if response.url != BIDV_INDEX:
                raise ValueError("Unexpected BIDV disclosure index redirect")
            data = bytearray()
            for chunk in response.iter_content(65_536):
                data.extend(chunk)
                if len(data) > MAX_BYTES:
                    raise ValueError("Oversized BIDV disclosure index")
        observed = now if fixed_clock else datetime.now(TZ)
        receipt = parse_bidv_index(data, observed, asof)
        write_json(path, receipt)
        return receipt
    except (OSError, ValueError, requests.RequestException) as exc:
        if prior:
            return {**prior, "status": "cached_source_error", "reason": type(exc).__name__}
        return {
            "ticker": "BID.VN", "asof": asof, "source_url": BIDV_INDEX,
            "status": "unavailable", "scope": SCOPE, "reason": type(exc).__name__,
        }


def summary(receipt, *, full=False):
    context = {key: value for key, value in receipt.items() if key != "window_publications"}
    if not full:
        context["candidate_notices"] = receipt.get("candidate_notices", [])[:SUMMARY_LIMIT]
        context["candidate_notice_limit"] = SUMMARY_LIMIT
    return context


def verified_empty_notices(index, transfers, registry, ticker, start, asof):
    """Verify a bounded empty sample from both the issuer and VSDC."""
    rows = index.get("window_publications", [])
    return bool(
        index.get("status") == "observed"
        and index.get("ticker") == registry.get("ticker") == ticker
        and index.get("source_url") == BIDV_INDEX
        and len(index.get("source_sha256") or "") == 64
        and index.get("asof") == index.get("window_end") == asof
        and index.get("window_start") == start
        and (index.get("observed_at") or "")[:10] == asof
        and (index.get("oldest_index_publication") or "9999") <= start
        and 0 < len(rows) == index.get("window_record_count")
        and index.get("candidate_notice_count") == 0
        and index.get("candidate_notices") == []
        and registry.get("status") == "available"
        and transfers.get("source_url") and transfers["source_url"] == registry.get("source_url")
        and transfers.get("status") == "available"
        and transfers.get("published_window_start") == start
        and (transfers.get("observed_at") or "")[:10] == asof
        and transfers.get("warnings") == transfers.get("records") == []
    )
