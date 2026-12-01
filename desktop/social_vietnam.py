"""Bounded public F247 RSS and search samples; never a census or measured investor sentiment.

Keep topic links/dates/excerpts, not author profiles or contact data. Current feeds
may contain edited old posts, so historical use requires a locally observed vintage.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from datetime import datetime, time, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from xml.etree import ElementTree

import requests
from bs4 import BeautifulSoup

from desktop import rss_archive
from desktop.vietnam import digest, symbol, write_json

TZ = rss_archive.TZ
LOCK = threading.Lock()
CONTEXT_LIMIT = 8
EXCERPT_WORDS = 100
SCOPE = "F247 public tag RSS sample only: first-post excerpts, not thread replies, not independently verified facts or representative investor sentiment. Tags may include other companies. Feed may omit older topics and edited text is not point-in-time. No bullish/bearish counts, sentiment score or unique-author estimate is inferred."
SEARCH_URL = "https://f247.com/search.json"
# Manually distinguish the listed issuers from words/brands with other meanings.
ISSUER_ALIASES = {"BID": "BIDV", "VCB": "Vietcombank"}
SEARCH_SCOPE = (
    "F247 public search snippets from posts or replies explicitly mentioning the ticker or verified issuer name. "
    "A mention is not necessarily a discussion of the stock or a sentiment signal. Search is bounded, "
    "and snippets and their timestamps do not establish unedited publication or market-wide coverage."
)


def timestamp(value):
    result = parsedate_to_datetime(value)
    if result.tzinfo is None:
        raise ValueError("RSS date has no timezone")
    return result.astimezone(TZ)


def text_excerpt(html, *, words):
    soup = BeautifulSoup(html or "", "html.parser")
    for el in soup.select("script,style,iframe,small,blockquote,.quote"):
        el.decompose()
    for a in soup.select("a"):
        if "Đọc toàn bộ chủ đề" in a.get_text():
            a.decompose()
    text = soup.get_text(" ", strip=True)
    text = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[contact omitted]", text)
    text = re.sub(r"https?://\S+", "[link omitted]", text)
    text = re.sub(r"(?<!\w)(?:\+?84|0)(?:[ .-]?\d){8,10}(?!\w)", "[contact omitted]", text)
    tokens = text.split()
    return " ".join(tokens[:words]), len(tokens) > words


def relevance(ticker, title, excerpt):
    text = title + " " + excerpt
    # A concrete collision in this feed: FPT Retail explicitly identifies FRT,
    # while its legal name contains FPT. Keep inspectable, exclude as direct FPT.
    if (
        ticker == "FPT"
        and re.search(r"\bFRT\b", text, re.I)
        and re.search(r"FPT\s+RETAIL|Bán lẻ Kỹ thuật số FPT", text, re.I)
    ):
        return "related_company_or_ambiguous"
    return (
        "ticker_in_excerpt_or_title"
        if re.search(r"(?<!\w)" + re.escape(ticker) + r"(?!\w)", text, re.I)
        else "tag_only_unverified"
    )


def parse_feed(raw, ticker, asof, now):
    if len(raw) > 3_000_000 or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("Unsupported RSS size/entities")
    channel = ElementTree.fromstring(raw).find("channel")
    if (
        channel is None
        or channel.findtext("link", "").rstrip("/").lower()
        != ("https://f247.com/tag/" + ticker).lower()
    ):
        raise ValueError("RSS channel differs from requested ticker")
    rows, issues, seen = [], [], set()
    cutoff = min(
        now, datetime.combine(datetime.fromisoformat(asof).date(), datetime.max.time(), TZ)
    )
    for item in channel.findall("item"):
        try:
            link = item.findtext("link", "")
            parsed = urlparse(link)
            if (
                parsed.scheme != "https"
                or parsed.netloc != "f247.com"
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError("Unexpected topic URL")
            match = re.fullmatch(r"/t/[^/]+/(\d+)", parsed.path.rstrip("/"))
            if not match:
                raise ValueError("Unexpected topic path")
            topic_id = "f247:" + match[1]
            if topic_id in seen:
                raise ValueError("Duplicate RSS topic ID")
            seen.add(topic_id)
            published = timestamp(item.findtext("pubDate", ""))
            if published > cutoff:
                continue
            title, title_cut = text_excerpt(item.findtext("title"), words=24)
            excerpt, excerpt_cut = text_excerpt(item.findtext("description"), words=EXCERPT_WORDS)
            if not title or not excerpt:
                raise ValueError("Missing topic title or text")
            rows.append(
                {
                    "id": topic_id,
                    "title": title,
                    "url": link,
                    "published": published.isoformat(),
                    "excerpt": excerpt,
                    "title_truncated": title_cut,
                    "excerpt_truncated": excerpt_cut,
                    "relevance": relevance(ticker, title, excerpt),
                    "coverage": "RSS first-post excerpt only; replies/images not read; date is RSS pubDate, not proven edit-publication date",
                }
            )
        except (ValueError, TypeError, OverflowError, IndexError) as exc:
            issues.append(type(exc).__name__ + ": " + str(exc))
    rows.sort(key=lambda r: (r["published"], r["id"]), reverse=True)
    return rows, issues, len(channel.findall("item"))


def _load_tag(ticker, asof, cache_dir, *, session=None, now=None):
    name = symbol(ticker)
    fixed_now = now is not None
    now = (now or datetime.now(TZ)).astimezone(TZ)
    target = datetime.fromisoformat(asof).date()
    end = min(now, datetime.combine(target, time.max, TZ))
    base = {
        "ticker": name + ".VN",
        "asof": asof,
        "source": "F247 public tag RSS",
        "source_url": f"https://f247.com/tag/{name}.rss",
        "scope": SCOPE,
        "records": [],
        "warnings": [],
    }
    if target > now.date():
        return {**base, "status": "withheld", "reason": "Future analysis date"}
    folder = Path(cache_dir) / "vn-social" / name
    folder.mkdir(parents=True, exist_ok=True)
    with LOCK:
        path = folder / "latest.json"
        cached = rss_archive.read(path)
        error = None
        if target < now.date():
            cached = rss_archive.replay(folder, end, cached)
            if not cached:
                return {
                    **base,
                    "status": "withheld",
                    "reason": "No observed RSS vintage by analysis date; current text may contain later edits",
                }
        elif (
            not cached
            or now.timestamp() - datetime.fromisoformat(cached["retrieved_at"]).timestamp() >= 1800
        ):
            session = session or requests.Session()
            session.headers.update(
                {"User-Agent": "TradingAgents-Research/0.8", "Accept": "application/rss+xml"}
            )
            try:
                response = session.get(base["source_url"], timeout=(8, 25))
                response.raise_for_status()
                retrieved = now if fixed_now else datetime.now(TZ)
                if retrieved.date() != target:
                    raise ValueError("RSS retrieval crossed the analysis date cutoff")
                rows, issues, total = parse_feed(response.content, name, asof, now)
                # Raw source hash, but persist only projected topic evidence: no creators,
                # profile URLs, avatars, email/contact fields or tracking markup.
                version = digest({"records": rows, "issues": issues, "source_item_count": total})
                snapshot = folder / (version + ".snapshot.json")
                old = rss_archive.read(snapshot)
                observed = {
                    "records": rows,
                    "issues": issues,
                    "source_item_count": total,
                    "source_sha256": hashlib.sha256(response.content).hexdigest(),
                    "version": version,
                    "retrieved_at": retrieved.isoformat(),
                    "first_observed_at": old["first_observed_at"] if old else retrieved.isoformat(),
                }
                rss_archive.save(folder, snapshot, old, cached, observed)
                cached = observed
            except (requests.RequestException, ValueError, ElementTree.ParseError) as exc:
                if not cached:
                    return {
                        **base,
                        "status": "unavailable",
                        "reason": type(exc).__name__,
                        "warnings": [
                            "Community source unavailable; no observed sentiment, not neutral/zero activity"
                        ],
                    }
                error = type(exc).__name__
        start = target - timedelta(days=7)
        rows = [
            r
            for r in cached["records"]
            if start <= datetime.fromisoformat(r["published"]).astimezone(TZ).date()
            and datetime.fromisoformat(r["published"]) <= end
        ]
        rows = [{**r, "relevance": relevance(name, r["title"], r["excerpt"])} for r in rows]
        context = [r for r in rows if r["relevance"] == "ticker_in_excerpt_or_title"][
            :CONTEXT_LIMIT
        ]
        return {
            **base,
            "status": "partial"
            if cached["issues"]
            else "cached_source_error"
            if error
            else "available",
            "records": rows,
            "source_item_count": cached["source_item_count"],
            "source_sha256": cached["source_sha256"],
            "retrieved_at": cached["retrieved_at"],
            "first_observed_at": cached["first_observed_at"],
            "window_start": start.isoformat(),
            "window_end": asof,
            "context_records": context,
            "context_omitted_count": len(rows) - len(context),
            "context_policy": "At most eight newest records explicitly mentioning ticker in supplied title/excerpt; tag-only records retained for inspection but excluded from model context",
            "warnings": [
                *cached["issues"],
                *(["Cached source retained after " + error] if error else []),
                "Bounded RSS sample; a tag is not proof of company relevance; excerpts are opinions, not verified facts. Zero retained rows means no observed sample, not no discussion.",
            ],
        }


def search_records(payload, ticker, alias, start, cutoff):
    if not isinstance(payload, dict) or not all(isinstance(payload.get(k), list) for k in ("posts", "topics")):
        raise ValueError("Invalid public search response")
    if max(len(payload["posts"]), len(payload["topics"])) > 100:
        raise ValueError("Search response exceeded record limit")
    topics = {
        row["id"]: row for row in payload["topics"]
        if isinstance(row, dict) and type(row.get("id")) is int
    }
    hits = {}
    for row in payload["posts"]:
        if not isinstance(row, dict):
            continue
        ident, topic_id, post_number = (row.get(k) for k in ("id", "topic_id", "post_number"))
        if any(type(n) is not int or n <= 0 for n in (ident, topic_id, post_number)):
            continue
        topic = topics.get(topic_id) or {}
        slug = topic.get("slug")
        if not isinstance(slug, str) or not re.fullmatch(r"[\w-]{1,200}", slug):
            continue
        try:
            published = rss_archive.stamp(row["created_at"])
        except (KeyError, ValueError, TypeError):
            continue
        if published.date() < start or published > cutoff:
            continue
        if not isinstance(topic.get("title"), str) or not isinstance(row.get("blurb"), str):
            continue
        title, title_cut = text_excerpt(topic["title"], words=24)
        excerpt, excerpt_cut = text_excerpt(row["blurb"], words=EXCERPT_WORDS)
        if not title or not excerpt:
            continue
        # A topic title or tag alone does not establish the contents of a reply.
        context = excerpt if post_number > 1 else title + " " + excerpt
        direct = relevance(ticker, "", context)
        alias_match = bool(alias and re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", context, re.I))
        if direct == "related_company_or_ambiguous" or not (direct == "ticker_in_excerpt_or_title" or alias_match):
            continue
        key = f"f247-post:{ident}"
        candidate = {
            "id": key,
            "published": published.isoformat(),
            "title": title,
            "url": f"https://f247.com/t/{slug}/{topic_id}/{post_number}",
            "excerpt": excerpt,
            "title_truncated": title_cut,
            "excerpt_truncated": excerpt_cut,
            "relevance": direct if not alias_match else "verified_issuer_name_mention",
            "coverage": "Bounded public search snippet; opinion or repost, not verified fact",
        }
        if key in hits and hits[key] != candidate:
            raise ValueError("Conflicting duplicate post in search results")
        hits[key] = candidate
    return sorted(hits.values(), key=lambda row: (row["published"], row["id"]), reverse=True)


def _load_search(ticker, asof, cache_dir, now, session, *, fixed_now):
    target = datetime.fromisoformat(asof).date()
    path = Path(cache_dir) / "vn-social" / ticker / (asof + ".public-search-v1.json")
    cutoff = min(now, datetime.combine(target, time.max, TZ))
    start = target - timedelta(days=7)
    cached = rss_archive.read(path)
    if cached and cached.get("ticker") == ticker and cached.get("window_end") == asof:
        retrieved = rss_archive.stamp(cached["retrieved_at"])
        if retrieved <= cutoff and (
            target < now.date() or (now - retrieved).total_seconds() < 1800
        ):
            return cached
    if target != now.date():
        return None
    query_name = ISSUER_ALIASES.get(ticker)
    query = f"{query_name or ticker} after:{(start - timedelta(days=1)).isoformat()}"
    session = session or requests.Session()
    with session.get(
        SEARCH_URL, params={"q": query}, headers={"Accept": "application/json"},
        timeout=(6, 15), stream=True,
    ) as response:
        response.raise_for_status()
        endpoint = urlparse(response.url)
        if (
            (endpoint.scheme, endpoint.netloc, endpoint.path) != ("https", "f247.com", "/search.json")
            or parse_qs(endpoint.query).get("q") != [query]
        ):
            raise ValueError("Public search redirected to another endpoint")
        raw = bytearray()
        for chunk in response.iter_content(65536):
            raw.extend(chunk)
            if len(raw) > 1_000_000:
                raise ValueError("Oversized public search response")
    retrieved = now if fixed_now else datetime.now(TZ)
    if retrieved.date() != target:
        raise ValueError("Public search retrieval crossed the analysis date cutoff")
    payload = json.loads(raw)
    rows = search_records(payload, ticker, query_name, start, retrieved)
    observed = {
        "records": rows, "issues": [],
        "source_item_count": len(payload["posts"]),
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "source_url": response.url,
        "retrieved_at": retrieved.isoformat(), "first_observed_at": retrieved.isoformat(),
        "ticker": ticker, "query": query, "window_start": start.isoformat(), "window_end": asof,
    }
    write_json(path, observed)
    return observed


def load(ticker, asof, cache_dir, *, session=None, now=None):
    fixed = now is not None
    now = (now or datetime.now(TZ)).astimezone(TZ)
    result = _load_tag(ticker, asof, cache_dir, session=session, now=now if fixed else None)
    if result.get("context_records"):
        return result
    try:
        with LOCK:
            search = _load_search(symbol(ticker), asof, cache_dir, now, session, fixed_now=fixed)
    except (OSError, ValueError, requests.RequestException) as exc:
        result["warnings"].append("F247 public search unavailable: " + type(exc).__name__)
        return result
    if not search:
        return result
    result["public_search"] = {
        **{k: v for k, v in search.items() if k not in {"records", "issues"}},
        "matched_records": len(search["records"]),
        "scope": SEARCH_SCOPE,
    }
    if search["records"]:
        result["tag_feed_status"] = result["status"]
        result["status"] = "available"
        result["scope"] = SCOPE + " Fallback: " + SEARCH_SCOPE
        result["records"] = [*result["records"], *search["records"]]
        result["context_records"] = search["records"][:CONTEXT_LIMIT]
        result["context_omitted_count"] = len(result["records"]) - len(result["context_records"])
        result["context_policy"] = "Public search fallback; include latest eligible snippets with exact name/ticker mentions."
        for key in ("window_start", "window_end"):
            result.setdefault(key, search[key])
    return result


def summary(bundle):
    return {k: v for k, v in bundle.items() if k != "records"} | {
        "retained_record_count": len(bundle.get("records", []))
    }
