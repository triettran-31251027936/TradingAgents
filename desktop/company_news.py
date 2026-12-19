"""Dated coverage when the primary Vietnamese company-news feed is sparse."""

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

from desktop.company_profile import plain
from desktop.rss_archive import stamp as observation_time

TZ = ZoneInfo("Asia/Ho_Chi_Minh")
ET = ZoneInfo("America/New_York")
CAFEF = "https://cafef.vn"
PRN = "https://www.prnewswire.com"
VINFAST_PATH = "/news/vinfast/"
# PR Newswire lists English and translated editions of this release under the same publisher.
TRANSLATED_HEADLINES = {
    "vinfast anuncia la adquisición de una planta de fabricación en méxico a mercedes-benz y nissan":
    "vinfast announces acquisition of manufacturing facility in mexico from mercedes-benz and nissan",
}
MAX_BYTES = 1_000_000
MAX_RELEASES = 6
SOURCE_ERRORS = (OSError, ValueError, requests.RequestException)
ARTICLE_ERRORS = SOURCE_ERRORS + (KeyError, TypeError, AttributeError)


def text(node):
    return " ".join(node.get_text(" ", strip=True).split()) if node else ""


def read(session, url, label):
    with session.get(url, timeout=(5, 9), allow_redirects=False, stream=True) as response:
        response.raise_for_status()
        if response.status_code != 200 or response.url != url:
            raise ValueError("Unexpected news response URL or status")
        data = bytearray()
        for chunk in response.iter_content(32768):
            data.extend(chunk)
            if len(data) > MAX_BYTES:
                raise ValueError("Oversized news document")
    return BeautifulSoup(bytes(data), "html.parser", from_encoding="utf-8"), {
        "name": label, "url": url, "retrieved_at": datetime.now(TZ).isoformat(),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def cafef_news(session, ticker, start, cutoff):
    url = f"{CAFEF}/du-lieu/tin-doanh-nghiep/{ticker.lower()}/event.chn"
    page, receipt = read(session, url, "CafeF · Danh mục tin theo mã")
    marker = page.select_one("#hdSymbol")
    if not marker or marker.get("value") != ticker:
        raise ValueError("CafeF news ticker mismatch")
    rows = []
    for item in page.select("#divEvents li"):
        link = item.select_one("a.docnhanhTitle[href]")
        if not link:
            raise ValueError("CafeF news index row changed")
        href = urlsplit(link["href"])
        if href.scheme or href.netloc or not re.fullmatch(r"/(?:du-lieu/[A-Za-z0-9-]+/)?[a-zA-Z0-9%-]+\.chn", href.path):
            raise ValueError("Unexpected CafeF article link")
        stamp = datetime.strptime(text(item.select_one(".timeTitle")), "%d/%m/%Y %H:%M").replace(tzinfo=TZ)
        headline = plain(link.get("title") or text(link))
        if not headline or len(headline) > 450:
            raise ValueError("Invalid CafeF headline")
        rows.append((stamp, CAFEF + href.path, headline))
    if not rows or sorted((r[0] for r in rows), reverse=True) != [r[0] for r in rows]:
        raise ValueError("CafeF news index empty or unordered")
    records = [
        {"id": link, "published": stamp.isoformat(), "headline": headline, "url": link,
         "summary": None, "source": "CafeF", "coverage": "Company-tagged editorial headline only"}
        for stamp, link, headline in rows if stamp <= cutoff and stamp.date().isoformat() >= start
    ]
    return records, {
        "label": "CafeF", "pages_received": 1, "rows_scanned": len(rows),
        "reached_window_start": rows[-1][0].date().isoformat() < start,
        "sources": [receipt], "warnings": [],
    }


def vinfast_article(page, url, expected, cutoff):
    authors = page.select(".swaping-class-left a[href='/news/vinfast/']")
    if [text(node) for node in authors] != ["VinFast"]:
        raise ValueError("Press release byline does not match VinFast")
    for tag in page.select("script[type='application/ld+json']"):
        try:
            info = json.loads(tag.get_text())
        except ValueError:
            continue
        if isinstance(info, dict) and info.get("@type") == "NewsArticle":
            break
    else:
        raise ValueError("Press release metadata is missing")
    if info.get("mainEntityOfPage", {}).get("@id") != url:
        raise ValueError("Press release URL mismatch")
    published = datetime.fromisoformat(info["datePublished"])
    modified = datetime.fromisoformat(info.get("dateModified") or info["datePublished"])
    if published.tzinfo is None or modified.tzinfo is None or abs((published - expected).total_seconds()) >= 60:
        raise ValueError("Press release publication time does not match the index")
    if not published <= modified <= cutoff:
        return None
    headline = plain(info["headline"])
    if not headline or len(headline) > 450:
        raise ValueError("Invalid press release headline")
    body = text(page.select_one(".release-body"))
    deal = {}
    if "manufacturing facility in mexico" in headline.casefold() and "COMPAS" in body:
        price = re.search(r"approximately\s+US\$(\d+(?:\.\d+)?)\s+million\b", body, re.I)
        close = re.search(r"expected to close in the (first|second|third|fourth) quarter of (20\d{2})", body, re.I)
        if price and close and "stock purchase agreement" in body.casefold() and "subject to" in body.casefold():
            quarter = ("first", "second", "third", "fourth").index(close[1].casefold()) + 1
            deal = {
                "subject": "VinFast Auto Ltd. and VinFast Auto México",
                "target": "COMPAS manufacturing facility in Mexico",
                "announced_consideration_usd_approx": int(float(price[1]) * 1_000_000),
                "expected_close_period": f"{close[2]}-Q{quarter}",
                "status": "purchase_agreement_signed_subject_to_closing_conditions_and_approvals",
            }
    return {
        "id": url, "published": published.astimezone(TZ).isoformat(), "headline": headline,
        "summary": " ".join(plain(info.get("description") or "").split()[:22]), "url": url,
        "source": "VinFast", "distributor": "PR Newswire", "subject": "VinFast",
        "coverage": "Company-issued press release summary about a related business, not a VIC exchange disclosure",
        **({"announced_acquisition": deal} if deal else {}),
    }


def vinfast_news(session, start, cutoff, limit):
    page, receipt = read(session, PRN + VINFAST_PATH, "PR Newswire · Danh mục thông cáo VinFast")
    title = page.select_one("h1")
    if title and (description := title.find("small", recursive=False)):
        description.extract()
    if text(title).casefold() != "news from vinfast":
        raise ValueError("VinFast press-release index identity changed")
    rows = []
    for link in page.select(".newsCards a.newsreleaseconsolidatelink[href]"):
        path = link["href"]
        if not re.fullmatch(r"/news-releases/[a-z0-9-]+-\d+\.html", path):
            continue  # Other language editions and regional wire links.
        date_text = text(link.select_one("h3 small"))
        stamp = datetime.strptime(date_text, "%b %d, %Y, %H:%M ET").replace(tzinfo=ET).astimezone(TZ)
        heading_part = link.select_one("h3")
        heading_part.select_one("small").extract()
        rows.append((stamp, path, text(heading_part)))
    if not rows:
        raise ValueError("VinFast press-release index has no dated English links")

    records, sources, warnings = [], [receipt], []
    candidates = {}
    for stamp, path, heading in sorted(rows):
        if start <= stamp.date().isoformat() and stamp <= cutoff:
            normalized = heading.casefold()
            candidates.setdefault(TRANSLATED_HEADLINES.get(normalized, normalized), (stamp, path))
    cap = min(limit, MAX_RELEASES)
    if len(candidates) > cap:
        warnings.append("VinFast press-release inspection limit reached")
    for stamp, path in sorted(candidates.values(), reverse=True)[:cap]:
        try:
            article, source = read(session, PRN + path, "PR Newswire · Thông cáo VinFast")
            record = vinfast_article(article, PRN + path, stamp, cutoff)
        except ARTICLE_ERRORS as exc:
            warnings.append(f"VinFast press release: {type(exc).__name__}")
        else:
            if record:
                records.append(record)
                sources.append(source)
            else:
                warnings.append("VinFast press release revised after the analysis cutoff")
    return records, {
        "label": "VinFast (PR Newswire)", "pages_received": 1, "rows_scanned": len(rows),
        "reached_window_start": min(r[0] for r in rows).date().isoformat() < start,
        "sources": sources, "warnings": warnings,
    }


def prior_observation(path, cutoff):
    if path is None or not path.is_file() or path.is_symlink():
        return None
    try:
        row = json.loads(path.read_text())
        if (
            observation_time(row["observed_at"]) <= cutoff
            and isinstance(row["records"], list)
            and {"label", "pages_received", "rows_scanned", "reached_window_start", "sources"} <= row["receipt"].keys()
        ):
            return row
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return None


def supplement(session, ticker, cutoff, articles, coverage, *, cache_dir=None):
    from desktop.vietnam import write_json

    start, limit = coverage["start_date"], coverage["article_limit"]
    readers = []
    if not articles:
        readers.append(("cafef", "CafeF", cafef_news, (session, ticker, start, cutoff)))
    if ticker == "VIC":
        readers.append(("vinfast", "VinFast (PR Newswire)", vinfast_news, (session, start, cutoff, limit)))
    supplemental, receipts, sources = [], [], []
    for key, label, reader, args in readers:
        path = (
            Path(cache_dir) / "vn-company-news" / ticker / f"{cutoff.date()}-{start}-{limit}-{key}.json"
            if cache_dir is not None else None
        )
        try:
            try:
                records, receipt = reader(*args)
            except requests.Timeout:
                records, receipt = reader(*args)
        except SOURCE_ERRORS as exc:
            records, receipt = [], {"label": label, "pages_received": 0, "rows_scanned": 0,
                                     "reached_window_start": False, "sources": [], "warnings": [type(exc).__name__]}
        if not records and receipt["warnings"] and (cached := prior_observation(path, cutoff)):
            records = cached["records"]
            receipt = {**cached["receipt"], "cached_observed_at": cached["observed_at"],
                       "warnings": [*receipt["warnings"], "Using a verified earlier observation of the same window"]}
        elif path is not None and not receipt["warnings"]:
            try:
                write_json(path, {"records": records, "receipt": receipt, "observed_at": datetime.now(TZ).isoformat()})
            except (ValueError, OSError) as exc:
                receipt["warnings"].append(f"News observation could not be saved: {type(exc).__name__}")
        sources.extend(receipt.pop("sources"))
        receipts.append({**receipt, "items_retained": len(records)})
        supplemental.extend(records)
    if not receipts:
        return articles, coverage, sources

    articles = list({row["url"]: row for row in (*articles, *supplemental)}.values())
    articles.sort(key=lambda row: row["published"], reverse=True)
    warning = any(r["warnings"] or not r["reached_window_start"] for r in receipts)
    scope = "Mẫu tin có giới hạn theo ngày, gồm tiêu đề Vietcap, tin CafeF gắn mã và thông cáo được ghi rõ chủ thể khi có."
    status = coverage["status"]
    if articles:
        status = "partial" if warning or status in {"partial", "unavailable"} else "available"
    chosen = articles[:limit]
    return chosen, {
        **coverage,
        "status": status,
        "source_label": ", ".join([coverage.get("source_label", "Vietcap"), *(r["label"] for r in receipts)]),
        "coverage": scope,
        "pages_received": coverage["pages_received"] + sum(r["pages_received"] for r in receipts),
        "raw_rows_received": coverage["raw_rows_received"] + sum(r["rows_scanned"] for r in receipts),
        "items_retained": len(chosen),
        "ticker_items_retained": sum(row.get("source") != "VinFast" for row in chosen),
        "limit_reached": coverage["limit_reached"] or len(articles) > limit,
        "supplemental_sources": receipts,
    }, sources


def bid_disclosures(rows, asof, cache_dir):
    """Match issuer documents to retained news IDs, not to a fuzzy company name."""
    from desktop.issuer_governance import verified_document
    from desktop.stock_actions import BID_RESULT

    documents = {
        12264401: {
            **{k: BID_RESULT[k] for k in ("url", "sha256", "published", "page")},
            "headline_prefix": "BID: Báo cáo kết quả đợt phát hành cổ phiếu để trả cổ tức",
            "feed_date": "2026-12-15", "event_date": "2026-12-14", "event_type": "dividend",
            "summary": "Thông báo 11343 của BIDV ghi nhận 9.175.440.719 cổ phiếu có quyền biểu quyết sau phát hành, không có cổ phiếu quỹ.",
            "figures": {"Cổ phiếu trước phát hành": BID_RESULT["before"],
                        "Cổ phiếu phân phối": BID_RESULT["distributed"],
                        "Cổ phiếu có quyền biểu quyết sau phát hành": BID_RESULT["outstanding"]},
        },
        12264603: {
            "url": "https://bidv.com.vn/wps/wcm/connect/d5751f86-e17f-4149-930e-37769824bff4/20261215%2B-%2BBID%2B-%2BGiao%2Bdich%2Bvoi%2Bben%2Bco%2Blien%2Bquan%2BBIDC.pdf?MOD=AJPERES",
            "sha256": "efe9dd4b2ca12492b8196cd37603fd0d6fcc7c8e38988492d41be0b65e4abb49",
            "headline_prefix": "BID: CBTT giao dịch với bên có liên quan BIDC",
            "published": "2026-12-15", "feed_date": "2026-12-15", "page": 1,
            "event_date": "2026-12-14", "event_type": "related_party_transaction",
            "summary": "Quyết định 1475 của HĐQT BIDV thông qua việc chuyển nhượng tài sản và chuyển giao quyền, nghĩa vụ với công ty con BIDC. Đây là giao dịch giữa hai tổ chức, chưa có căn cứ ghi nhận giao dịch cổ phiếu của người nội bộ.",
            "figures": {},
        },
        12267735: {
            "url": "https://bidv.com.vn/wps/wcm/connect/bb5acc66-d740-4199-8479-50ee7a448111/20261216%2B-%2BBID%2B-%2BCBTT%2BVB12406%2Bcua%2BUBCKNN.pdf?MOD=AJPERES",
            "sha256": "f7290eceb52a2410b59d5bfe03b4f89a41579a8148976071941e2776fbf496f9",
            "headline_prefix": "BID: Thông báo nhận được Văn bản của UBCKNN về báo cáo kết quả đợt phát hành",
            "published": "2026-12-16", "feed_date": "2026-12-17", "page": 3,
            "event_date": "2026-12-15", "event_type": "regulation",
            "summary": "Văn bản 12406 của UBCKNN ghi nhận báo cáo kết quả phân phối. BIDV còn phải làm thủ tục đăng ký, lưu ký và niêm yết bổ sung. Văn bản này chưa xác nhận cổ phiếu về tài khoản.",
            "figures": {"Cổ phiếu phân phối": 1_397_211_246},
        },
    }
    for row in rows:
        doc = documents.get(row.get("id"))
        if (
            not doc or not row["headline"].startswith(doc["headline_prefix"])
            or not doc["published"] <= row["published"][:10] == doc["feed_date"] <= asof
        ):
            continue
        try:
            verified_document(doc, cache_dir, max_bytes=6_000_000)
        except SOURCE_ERRORS:
            continue
        row.update(
            source="BIDV", issuer_detail=doc, feed_url=row.get("url"),
            url=f"{doc['url']}#page={doc['page']}", summary=doc["summary"],
            coverage="Selected facts from the cited issuer PDF, matched to a Vietcap headline.",
        )
        yield {"name": doc["headline_prefix"], "status": "verified",
               **{key: doc[key] for key in ("url", "sha256", "published")}}
