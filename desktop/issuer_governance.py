"""Period-specific insider coverage verified against an issuer's official filing."""

import hashlib
import tempfile
from contextlib import nullcontext
from datetime import date
from pathlib import Path

import requests

DOCS = {
    "BID": {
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
    },
}
MAX_BYTES = 4 * 1024 * 1024


def load(ticker, asof, cache_dir, *, session=None):
    doc = DOCS.get(ticker)
    cutoff = date.fromisoformat(asof)
    if not doc or date.fromisoformat(doc["published"]) > cutoff:
        return None
    verified_document(doc, cache_dir, session=session)
    return {**doc, "status": "verified"}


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
