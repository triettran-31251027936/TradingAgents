"""Period-specific insider coverage verified against an issuer's official filing."""

import hashlib
import tempfile
from contextlib import nullcontext
from datetime import date, timedelta
from pathlib import Path

import requests

MAX_BYTES = 4 * 1024 * 1024
DOCS = {
    "BID": ({
        "title": "BIDV · Báo cáo tình hình quản trị công ty năm 2025",
        "period_start": "2025-01-01",
        "period_end": "2025-12-31",
        "published": "2026-01-30",
        "url": (
            "https://bidv.com.vn/wps/wcm/connect/2e20cebe-b809-44a8-a201-69b1c7936f76/"
            "20260130+-+BID+-+CBTT+BC71+Quan+tri+cong+ty+nam+2025+theo+Thong+tu+96.pdf?MOD=AJPERES"
        ),
        "issuer_index": "https://bidv.com.vn/vn/quan-he-nha-dau-tu/quan-tri-doanh-nghiep/",
        "sha256": "ecdc6de010289a0d3e5850aff8c5fcd18c78cb17454e9555fd3aba6a228bce73",
        "max_bytes": 12 * 1024 * 1024,
        "pdf_page": 17,
        "printed_page": 15,
        "section": "VIII.2",
        "reported_transactions": 0,
        "scope": "BIDV reports no transactions in BID shares by insiders and related persons within the stated period.",
    }, {
        "title": "BIDV · Báo cáo tình hình quản trị công ty 6 tháng đầu năm 2026",
        "period_start": "2026-01-01",
        "period_end": "2026-06-30",
        "published": "2026-07-30",
        "url": (
            "https://bidv.com.vn/wps/wcm/connect/56f916a0-0efb-42fa-ae21-1b29956d3e03/"
            "20260730+-+BID+-+CBTT+BC964+Quan+tri+cong+ty+6+thang+dau+nam+2026.pdf?MOD=AJPERES"
        ),
        "issuer_index": "https://bidv.com.vn/vn/quan-he-nha-dau-tu/quan-tri-doanh-nghiep/",
        "sha256": "7b71a223e28d4b8553cabafd3939f247b539e0b4bde4275eb4e7ee7c46e336e3",
        "pdf_page": 18,
        "printed_page": 16,
        "section": "VIII.2",
        "reported_transactions": 0,
        "scope": "BIDV reports no transactions in BID shares by insiders and related persons within the stated period.",
    }),
}


def load(ticker, asof, cache_dir, *, session=None):
    start = (date.fromisoformat(asof) - timedelta(days=365)).isoformat()
    records, warnings = [], []
    for doc in DOCS.get(ticker, ()):
        if doc["published"] > asof or doc["period_end"] < start:
            continue
        try:
            verified_document(doc, cache_dir, session=session, max_bytes=doc.get("max_bytes", MAX_BYTES))
        except (OSError, ValueError, requests.RequestException) as exc:
            warnings.append(f"{doc['title']}: {exc if isinstance(exc, ValueError) else type(exc).__name__}")
        else:
            records.append({key: value for key, value in doc.items() if key != "max_bytes"} | {"status": "verified"})
    return records, warnings


def period_reports(insider):
    reports = insider.get("issuer_period_reports")
    if reports is None:
        # Saved evidence prior to v59 carried one verified filing.
        old = insider.get("issuer_period_coverage")
        reports = [old] if old else []
    return [row for row in reports if row.get("status") == "verified"]


def uncovered_periods(reports, start, end):
    remaining = date.fromisoformat(start)
    cutoff = date.fromisoformat(end)
    one_day = timedelta(days=1)
    gaps = []
    for row in sorted(reports, key=lambda item: item["period_start"]):
        first = date.fromisoformat(row["period_start"])
        last = min(date.fromisoformat(row["period_end"]), cutoff)
        if last < remaining or first > cutoff:
            continue
        if first > remaining:
            gaps.append({"start": remaining.isoformat(), "end": (first - one_day).isoformat()})
        remaining = last + one_day
    if remaining <= cutoff:
        gaps.append({"start": remaining.isoformat(), "end": end})
    return gaps


def verified_document(doc, cache_dir, *, session=None, max_bytes=MAX_BYTES):
    """Check the PDF edition before using facts transcribed from its pages."""
    folder = Path(cache_dir) / "issuer-governance"
    folder.mkdir(parents=True, exist_ok=True)
    pdf = folder / (doc["sha256"] + ".pdf")
    if pdf.is_symlink():
        raise ValueError("Invalid issuer filing cache path")
    if pdf.is_file() and pdf.stat().st_size <= max_bytes and _matches(pdf.read_bytes(), doc):
        return
    with (
        nullcontext(session) if session else requests.Session() as client,
        client.get(doc["url"], stream=True, timeout=(6, 15)) as response,
    ):
        response.raise_for_status()
        if response.url != doc["url"]:
            raise ValueError("Unexpected issuer filing URL")
        data = bytearray()
        for chunk in response.iter_content(65_536):
            data.extend(chunk)
            if len(data) > max_bytes:
                raise ValueError("Issuer filing exceeds the download limit")
    if not _matches(data, doc):
        raise ValueError("Issuer filing differs from the verified edition")
    with tempfile.NamedTemporaryFile(dir=folder, suffix=".tmp", delete=False) as handle:
        path = Path(handle.name)
        try:
            handle.write(data)
            handle.close()
            path.replace(pdf)
        finally:
            path.unlink(missing_ok=True)


def _matches(data, doc):
    return data.startswith(b"%PDF") and hashlib.sha256(data).hexdigest() == doc["sha256"]
