"""List verified issuer documents and retrieve bounded, cited PDF text."""

import hashlib
import json
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

import requests
from langchain_core.tools import tool

from desktop.bank_metrics import BID_EARNINGS_CALL_Q3_2026, BID_LOAN_PDF_HASH, bid_sector_table
from desktop.depreciation_notes import BID_Q3_2026
from desktop.issuer_governance import verified_document

FILES = {
    "BID.VN": (
        {
            "accession": "bidv-2026-9m-presentation",
            "form": "investor_presentation",
            "title": "BIDV · Cập nhật kết quả kinh doanh 9 tháng 2026",
            "source": BID_EARNINGS_CALL_Q3_2026,
            "sections": {
                "sector_comparison": ("So sánh ngành ngân hàng", [5]),
                "funding": ("Tiền gửi khách hàng và huy động", [10]),
                "credit_quality": ("Nợ xấu và bao phủ nợ xấu", [13]),
                "capital_adequacy": ("CAR, vốn cấp 1 và cổ tức", [20]),
            },
        },
        {
            "accession": "bidv-2026-q3-consolidated",
            "form": "interim_consolidated",
            "title": "BIDV · Báo cáo tài chính hợp nhất quý III/2026",
            "source": BID_Q3_2026,
            "sections": {
                "balance_sheet": ("Bảng cân đối kế toán", [4, 5, 6]),
                "income_statement": ("Kết quả hoạt động kinh doanh", [7]),
                "cash_flow": ("Lưu chuyển tiền tệ trực tiếp", [8, 9]),
                "ownership": ("Cơ cấu vốn điều lệ", [10]),
                "customer_loans": ("Phân nhóm dư nợ và dự phòng cho vay khách hàng", [21, 22]),
                "depreciation": ("Chi phí khấu hao tài sản cố định", [30]),
            },
        },
    ),
}
MAX_PDF_BYTES = 20_000_000
CHARACTERS_PER_PART = 3_400
VI_TRAINEDDATA_SHA256 = "79df64caf7bcfb2a27df5042ecb6121e196eada34da774956995747636d5bfa1"
ENGINE_CACHE = Path(__file__).resolve().parents[1] / "work/runtime/cache"
PDFIUM_LOCK = Lock()
SCOPE = (
    "Selected dated editions of public issuer documents with indexed PDF pages. "
    "This catalogue does not establish coverage of all issuer or exchange filings."
)


def catalog(ticker, asof, cache_dir):
    rows, warnings = [], []
    for filing in FILES.get(ticker, ()):
        source = filing["source"]
        if source["published"] > asof:
            continue
        try:
            verified_document(source, cache_dir, max_bytes=MAX_PDF_BYTES)
        except (OSError, ValueError, requests.RequestException) as exc:
            warnings.append(f"{filing['title']} · chưa xác minh được PDF: {type(exc).__name__}")
            continue
        rows.append({
            **{key: filing[key] for key in ("accession", "form", "title")},
            **{key: source[key] for key in ("url", "sha256", "published", "period_end")},
            "sections": [
                {"section": key, "title": label, "pdf_pages": pages}
                for key, (label, pages) in filing["sections"].items()
            ],
        })
    if not (rows or warnings):
        return None
    return {
        "ticker": ticker,
        "asof": asof,
        "status": "partial" if rows and warnings else "available" if rows else "unavailable",
        "filings": rows,
        "scope": SCOPE,
        "warnings": warnings,
    }


def _tesseract():
    for path in ("/opt/homebrew/bin/tesseract", "/usr/local/bin/tesseract", shutil.which("tesseract")):
        if path and Path(path).is_file():
            return path
    return None


def _verified_language_dir(cache_dir):
    """Share only the pinned Vietnamese dictionary across isolated analysis caches."""
    for root in dict.fromkeys((Path(cache_dir), ENGINE_CACHE)):
        directory = root / "issuer-governance" / "tessdata"
        trained = directory / "vie.traineddata"
        try:
            if (
                not directory.is_symlink() and not trained.is_symlink()
                and trained.is_file() and trained.stat().st_size <= 1_000_000
                and hashlib.sha256(trained.read_bytes()).hexdigest() == VI_TRAINEDDATA_SHA256
            ):
                return directory
        except OSError:
            continue
    return None


def _ocr(image, language_dir):
    program = _tesseract()
    if not program:
        return "pdf_image_only", ""
    if language_dir:
        language_args = ["--tessdata-dir", str(language_dir), "-l", "vie"]
    else:
        languages = subprocess.run(
            [program, "--list-langs"], capture_output=True, text=True, timeout=5, check=True,
        ).stdout.splitlines()
        if "vie" not in languages:
            return "pdf_image_only", ""
        language_args = ["-l", "vie"]
    text = subprocess.run(
        [program, str(image), "stdout", *language_args, "--psm", "6",
         "-c", "preserve_interword_spaces=1"],
        capture_output=True, text=True, encoding="utf-8", timeout=18, check=True,
    ).stdout
    clean = "\n".join(re.sub(r" {4,}", "   ", line).strip() for line in text.splitlines())
    return ("ocr_vi", clean) if clean.strip() else ("pdf_image_only", "")


@lru_cache(maxsize=24)
def _page_text(sha256, page_number, cache_dir, language_dir):
    from pypdfium2 import PdfDocument

    path = Path(cache_dir) / "issuer-governance" / (sha256 + ".pdf")
    if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_PDF_BYTES:
        return "source_unavailable", ""
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha256:
        return "source_unavailable", ""
    with TemporaryDirectory(prefix="ta-filing-page-") as folder:
        image = Path(folder) / "page.png"
        with PDFIUM_LOCK, closing(PdfDocument(data)) as pdf, closing(pdf[page_number - 1]) as page:
            with closing(page.get_textpage()) as layer:
                text = layer.get_text_bounded()
            if len(text.strip()) > 150:
                return "embedded_pdf_text", text.replace("\r\n", "\n").strip()
            with closing(page.render(scale=3.0)) as bitmap:
                bitmap.to_pil().save(image)
        return _ocr(image, language_dir)


def _read_page(filing, page, cache_dir):
    try:
        from pypdfium2 import PdfiumError
    except ImportError:
        return "extraction_unavailable", ""
    try:
        method, text = _page_text(filing["sha256"], page, str(cache_dir), _verified_language_dir(cache_dir))
        if filing["sha256"] == BID_LOAN_PDF_HASH and page == 22 and method == "ocr_vi" and text:
            # Keep unrelated notes and remove unreliable OCR of this exact table.
            rest = re.split(r"(?im)^(?=.{0,8}DỰ PHÒNG RỦI RO CHO VAY)", text, maxsplit=1)
            text = bid_sector_table() + ("\n\nOCR phần dự phòng\n" + rest[1] if len(rest) == 2
                                         else "\n\nOCR gốc, ưu tiên bảng đã đối chiếu ở trên\n" + text)
        return method, text
    except (OSError, ImportError, IndexError, ValueError, PdfiumError, subprocess.SubprocessError):
        return "extraction_unavailable", ""


def archived_excerpts(evidence, cache_dir):
    """Export bounded text from the same verified and indexed PDFs as filing_section."""
    indexed = {
        (filing["sha256"], page)
        for filing in evidence["filings"]
        for section in filing["sections"]
        for page in section["pdf_pages"]
    }

    def extract(key):
        sha256, page = key
        method, text = _read_page({"sha256": sha256}, page, cache_dir)
        return {"sha256": sha256, "page": page, "method": method, "text": text[:20_000]}

    with ThreadPoolExecutor(max_workers=3) as workers:
        return list(workers.map(extract, sorted(indexed)[:100]))


def tools_for(evidence, cache_dir):
    expected = evidence["ticker"]
    catalog_rows = evidence["filings"]

    def validate_symbol(symbol):
        if symbol.strip().upper().removesuffix(".VN") + ".VN" != expected:
            raise ValueError(f"Available filing catalogue is for {expected}.")

    @tool
    def filings(symbol: str, form: str | None = None, limit: int = 10, after: str | None = None) -> str:
        """List verified Vietnam filings with accession, publication date and readable section IDs."""
        validate_symbol(symbol)
        if not 1 <= limit <= 20:
            raise ValueError("limit must be between 1 and 20")
        rows = [row for row in catalog_rows if form is None or row["form"] == form]
        if after is not None:
            ids = [row["accession"] for row in rows]
            if after not in ids:
                raise ValueError("Use the next_cursor from filings with the same filters.")
            rows = rows[ids.index(after) + 1:]
        return json.dumps({
            "ticker": expected, "asof": evidence["asof"], "scope": SCOPE,
            "filings": rows[:limit],
            "next_cursor": rows[limit - 1]["accession"] if len(rows) > limit else None,
        }, ensure_ascii=False)

    @tool
    def filing_section(symbol: str, accession: str, section: str, page: int | None = None, offset: int = 0) -> str:
        """Read one indexed PDF section, bounded by page and offset. Copy the returned next page and offset."""
        validate_symbol(symbol)
        filing = next((row for row in catalog_rows if row["accession"] == accession), None)
        selected = next((row for row in filing["sections"] if row["section"] == section), None) if filing else None
        if selected is None:
            raise ValueError("Use an accession and section ID listed by filings.")
        pages = selected["pdf_pages"]
        page = pages[0] if page is None else page
        if page not in pages or offset < 0:
            raise ValueError("Use a page in the selected section and a nonnegative offset.")
        method, text = _read_page(filing, page, cache_dir)
        if offset and offset >= len(text):
            raise ValueError("Offset exceeds this page; use the continuation from filing_section.")
        stop = min(len(text), offset + CHARACTERS_PER_PART)
        next_page = pages.index(page) + 1
        continuation = (
            {"page": page, "offset": stop} if stop < len(text)
            else {"page": pages[next_page], "offset": 0} if next_page < len(pages)
            else None
        )
        return json.dumps({
            "ticker": expected, "accession": accession, "section": section, "page": page,
            "published": filing["published"], "period_end": filing["period_end"],
            "source_url": f"{filing['url']}#page={page}", "source_sha256": filing["sha256"],
            "extraction_method": method,
            "text_scope": (
                "Extracted text may lose rows and column alignment. Cross-check exact values against "
                "the PDF and canonical metrics." if text else "Page text unavailable. Open the original source_url."
            ),
            "offset": offset, "end": stop, "text": text[offset:stop], "next": continuation,
        }, ensure_ascii=False)

    return filings, filing_section


def report(evidence):
    if not evidence["filings"]:
        return ""
    text = "\n### Hồ sơ doanh nghiệp đã đối chiếu\n\n"
    for filing in evidence["filings"]:
        parts = [
            f"[{row['title']}]({filing['url']}#page={row['pdf_pages'][0]})"
            for row in filing["sections"]
        ]
        text += f"- **{filing['title']}** · công bố {filing['published']} · " + " · ".join(parts) + "\n"
    return text
