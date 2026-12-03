"""Public Petrolimex company news, verified against dated article pages."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

HOST = "www.petrolimex.com.vn"
BASE = "https://" + HOST
CHANNELS = {
    "thong-cao-bao-chi": "Thông cáo báo chí",
    "minh-bach-xang-dau": "Minh bạch xăng dầu",
}
TZ = ZoneInfo("Asia/Ho_Chi_Minh")
MAX_BYTES = 1_000_000
MAX_PAGES = 3
MAX_ARTICLES = 12
BOG_LABELS = {
    "Ước trích": "levy",
    "Ước chi từ nguồn tạm ứng ngân sách": "budget_advance_disbursement",
    "Ước tồn Quỹ BOG tại tài khoản tạm ứng từ ngân sách": "budget_advance_balance",
    "Ước tồn quỹ BOG": "fund_balance",
}
FUEL_NOTICE_REFERENCE = re.compile(
    r"Theo văn bản số (\d+/BCT-TTTN) ngày (\d{1,2}\.\d{1,2}\.\d{4}) của Bộ Công Thương",
    re.I,
)


def text(node):
    return " ".join(node.get_text(" ", strip=True).split()) if node else ""


def read_source(session, url, name="Petrolimex issuer news"):
    with session.get(url, timeout=(5, 10), allow_redirects=False, stream=True) as response:
        response.raise_for_status()
        if response.status_code != 200:
            raise requests.HTTPError(f"Unexpected HTTP status {response.status_code}", response=response)
        if response.url != url:
            raise ValueError("Unexpected source URL")
        body = bytearray()
        for chunk in response.iter_content(32768):
            body.extend(chunk)
            if len(body) > MAX_BYTES:
                raise ValueError("Petrolimex response exceeds limit")
    receipt = {
        "name": name,
        "url": url,
        "retrieved_at": datetime.now(TZ).isoformat(),
        "sha256": hashlib.sha256(body).hexdigest(),
    }
    return bytes(body), receipt


def read(session, url):
    body, receipt = read_source(session, url)
    return BeautifulSoup(body, "html.parser", from_encoding="utf-8"), receipt


def listing(page, channel):
    index = page.select_one(".post-detail-list.category-thongcao")
    if not index:
        raise ValueError("Petrolimex news listing missing")
    result = []
    for card in index.select(".post-default"):
        link = card.select_one(".post-default__title a[href]")
        heading = text(link)
        meta = text(card.select_one(".post-default__meta"))
        stamp = re.fullmatch(re.escape(CHANNELS[channel]) + r"\s*\|\s*(\d{2}/\d{2}/\d{4})", meta)
        href = link.get("href") if link else None
        if not heading or not stamp or not href or not re.fullmatch(
            rf"/ndi/{channel}/[a-zA-Z0-9%._-]+\.html", href,
        ):
            raise ValueError("Petrolimex listing card lacks a dated internal article link")
        result.append((datetime.strptime(stamp[1], "%d/%m/%Y").date().isoformat(), BASE + href, heading))
    if not result or [row[0] for row in result] != sorted((row[0] for row in result), reverse=True):
        raise ValueError("Petrolimex listing empty or not date ordered")
    return result


def bog_facts(heading, body, published, url):
    if not heading.startswith("Ước tồn Quỹ BOG tại Petrolimex ngày "):
        return {}
    cycle = re.findall(
        r"Ước quỹ BOG chu kỳ từ (\d{2}/\d{2}/\d{4}) đến trước thời điểm điều chỉnh giá ngày (\d{2}/\d{2}/\d{4})",
        text(body),
    )
    if len(cycle) != 1:
        return {}
    start, end = (datetime.strptime(day, "%d/%m/%Y").date().isoformat() for day in cycle[0])
    if not start < end == published[:10]:
        return {}
    facts = {}
    for label, alias in BOG_LABELS.items():
        values = {
            int(match[1].replace(".", ""))
            for entry in body.select("p")
            if (match := re.fullmatch(
                rf"[a-d]\.\s*{re.escape(label)}\s*:\s*(\d{{1,3}}(?:\.\d{{3}})*)\s*tỷ đồng",
                text(entry), re.I,
            ))
        }
        if len(values) == 1:
            amount, = values
            facts[alias] = amount * 1_000_000_000
    if len(facts) != len(BOG_LABELS):
        return {}
    return {
        "fuel_price_stabilization_fund": {
            "status": "issuer_rounded_estimate",
            "cycle_start": start,
            "cycle_end_before_price_change": end,
            "unit": "VND",
            "values": facts,
            "source": url,
            "published": published,
            "scope": "Quỹ bình ổn giá xăng dầu theo công bố Petrolimex. Số ước tính làm tròn, không dùng làm tiền mặt, doanh thu hay lợi nhuận.",
        },
    }


def saf_facts(heading, body, published, url):
    if not all(part in heading for part in ("SCIC", "Keppel", "(SAF) tại Việt Nam")):
        return {}
    capacities = {
        int(match[1].replace(".", ""))
        for p in body.select("p")
        if (match := re.search(
            r"phối hợp nghiên cứu[^.]*?dự án nhà máy sản xuất SAF sử dụng công nghệ "
            r"[^.]*?với công suất lên đến (\d{1,3}(?:\.\d{3})*) tấn/năm tại Việt Nam\.",
            text(p), re.I,
        ))
    }
    if len(capacities) != 1:
        return {}
    capacity, = capacities
    return {
        "saf_studied_capacity": {
            "status": "research_stage",
            "maximum_proposed_annual_capacity": capacity,
            "unit": "tonnes/year",
            "source": url,
            "published": published,
            "scope": "Công suất tối đa được nêu trong hợp tác nghiên cứu dự án SAF tại Việt Nam.",
        },
    }


def article(page, candidate, channel, cutoff, receipt):
    listed_day, url, heading = candidate
    canonical = page.select_one('link[rel="canonical"]')
    header = page.select_one(".blogDetail__header")
    body = page.select_one(".entry-detail")
    if (
        not canonical or canonical.get("href") != url or not header or body is None
        or text(header.select_one(".blogDetail__title")) != heading
        or text(header.select_one(".f-author")) != "Petrolimex"
    ):
        raise ValueError("Petrolimex article identity differs from listing")
    stamp = re.fullmatch(
        r"(\d{1,2}):(\d{2}) (SA|CH) @ [^-]+ - (\d{1,2}) tháng (\d{1,2}), (\d{4})",
        text(header.select_one(".f-date")),
    )
    if not stamp or not 1 <= int(stamp[1]) <= 12:
        raise ValueError("Petrolimex article publication time missing")
    hour = int(stamp[1]) % 12 + (12 if stamp[3] == "CH" else 0)
    published = datetime(int(stamp[6]), int(stamp[5]), int(stamp[4]), hour, int(stamp[2]), tzinfo=TZ)
    if published.date().isoformat() != listed_day:
        raise ValueError("Petrolimex article publication day differs from listing")
    if published > cutoff:
        return None
    lead = next((value for p in body.select("p") if len(value := text(p)) >= 30), "")
    summary = lead if len(lead) <= 600 else lead[:600].rsplit(" ", 1)[0] + "…"
    row = {
        "id": "plx:" + hashlib.sha256(url.encode()).hexdigest()[:20],
        "published": published.isoformat(),
        "headline": heading,
        "summary": summary or None,
        "url": url,
        "source": "Petrolimex",
        "category": CHANNELS[channel],
        "source_sha256": receipt["sha256"],
        "coverage": "Issuer article heading and introductory excerpt; attached tables are linked.",
    }
    if channel == "minh-bach-xang-dau" or "điều chỉnh giá xăng dầu" in heading.casefold():
        links = [urljoin(url, i["src"]) for i in body.select("img[src]")]
        attachments = [
            link for link in links
            if urlsplit(link).scheme == "https" and urlsplit(link).netloc == "files.petrolimex.com.vn"
        ]
        if attachments:
            row["table_images"] = attachments
    if "điều chỉnh giá xăng dầu" in heading.casefold():
        references = {
            ref for ref, day in FUEL_NOTICE_REFERENCE.findall(text(body))
            if tuple(map(int, day.split("."))) == (published.day, published.month, published.year)
        }
        if len(references) == 1:
            row["regulation_reference"], = references
    facts = (
        bog_facts(heading, body, row["published"], url)
        if channel == "minh-bach-xang-dau"
        else saf_facts(heading, body, row["published"], url)
    )
    if facts:
        row["operating_facts"] = facts
    return row


def inspect_article(session, candidate, channel, cutoff):
    from desktop import petrolimex_price_images, petrolimex_rate_images, petrolimex_retail, petrolimex_tables, petrolimex_volume
    from desktop.image_table_ocr import decode_image

    page, receipt = read(session, candidate[1])
    sources = [receipt]
    record = article(page, candidate, channel, cutoff, receipt)
    images = record.get("table_images", ()) if record else ()
    if not images:
        return record, sources, []
    facts, verified_sources, issues = petrolimex_tables.enrich(
        record, lambda url: read_source(session, url, "Petrolimex verified table image"),
    )
    sources.extend(verified_sources)
    if petrolimex_volume.KEY not in facts and len(images) == 1 and petrolimex_volume.HEADING.fullmatch(record["headline"]):
        try:
            raw, attachment = read_source(session, images[0], "Petrolimex OCR source image")
            facts[petrolimex_volume.KEY] = petrolimex_volume.observe(raw, record, images[0], attachment)
            sources.append(attachment)
            issues = [warning for warning in issues if warning != "Petrolimex: có ảnh bảng chưa được đối chiếu số liệu"]
        except (requests.RequestException, ValueError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            issues.append("Bảng nhập–xuất Petrolimex: " + reason)
    if petrolimex_retail.NOTICE.fullmatch(record["headline"]):
        readers = {
            petrolimex_price_images.KEY: petrolimex_price_images.observe,
            petrolimex_rate_images.TABLE_KEY: petrolimex_rate_images.observe,
        }
        for image in images[:2]:
            missing = readers.keys() - facts.keys()
            if not missing or any(fact["source"] == image for fact in facts.values()):
                continue
            try:
                raw, attachment = read_source(session, image, "Petrolimex OCR fuel adjustment image")
                decoded = decode_image(raw, minimum_size=(350, 150))
            except (requests.RequestException, ValueError) as exc:
                reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
                issues.append("Ảnh điều chỉnh Petrolimex: " + reason)
                continue
            errors = []
            for key, reader in readers.items():
                if key not in missing:
                    continue
                try:
                    facts[key] = reader(raw, record, image, attachment, cutoff, decoded=decoded)
                except ValueError as exc:
                    errors.append(str(exc))
                else:
                    sources.append(attachment)
                    break
            else:
                issues.extend("Ảnh điều chỉnh Petrolimex: " + error for error in errors)
        if set(images) <= {fact["source"] for fact in facts.values()}:
            issues = [i for i in issues if i != "Petrolimex: có ảnh bảng chưa được đối chiếu số liệu"]
    record["table_coverage"] = {
        "images_linked": len(images),
        "tables_verified": len(facts),
        "warnings": issues,
    }
    if facts:
        record.setdefault("operating_facts", {}).update(facts)
    return record, sources, issues


def collect(session, start, cutoff, limit):
    from desktop.petrolimex_volume import HEADING

    end = cutoff.date().isoformat()
    candidates, volume_candidates = {}, {}
    sources, warnings, table_warnings = [], [], []
    pages_received = raw_rows = 0
    for channel in CHANNELS:
        prior_oldest = None
        try:
            for number in range(1, MAX_PAGES + 1):
                suffix = ".html" if number == 1 else f"/{number}.html"
                page, receipt = read(session, f"{BASE}/ndi/{channel}{suffix}")
                sources.append(receipt)
                rows = listing(page, channel)
                oldest = rows[-1][0]
                if prior_oldest and oldest >= prior_oldest:
                    raise ValueError("Petrolimex pagination did not advance")
                prior_oldest = oldest
                pages_received += 1
                raw_rows += len(rows)
                for row in rows:
                    if start <= row[0] <= end:
                        candidates[row[1]] = (row, channel)
                    if channel == "minh-bach-xang-dau" and row[0] <= end and HEADING.fullmatch(row[2]):
                        volume_candidates[row[1]] = row
                needs_periodic = channel == "minh-bach-xang-dau" and not volume_candidates
                if (oldest < start and not needs_periodic) or not page.select_one(".pagination a[href]"):
                    break
            else:
                warnings.append(channel + ": pagination cap reached")
        except (requests.RequestException, ValueError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            warnings.append(channel + ": " + reason)

    selected = sorted(candidates.values(), key=lambda item: item[0][0], reverse=True)
    cap = min(limit, MAX_ARTICLES)
    if len(selected) > cap:
        warnings.append("Petrolimex article inspection cap reached")
    records = []
    for candidate, channel in selected[:cap]:
        try:
            record, receipts, issues = inspect_article(session, candidate, channel, cutoff)
            sources.extend(receipts)
            table_warnings.extend(issues)
            if record:
                records.append(record)
        except (requests.RequestException, ValueError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            warnings.append("Petrolimex article: " + reason)

    periodic = None
    for candidate in sorted(volume_candidates.values(), key=lambda row: row[0], reverse=True):
        if any(row["url"] == candidate[1] for row in records):
            break
        try:
            periodic, receipts, issues = inspect_article(session, candidate, "minh-bach-xang-dau", cutoff)
            sources.extend(receipts)
            table_warnings.extend(issues)
            if periodic:
                break
        except (requests.RequestException, ValueError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            table_warnings.append("Báo cáo nhập–xuất định kỳ: " + reason)
    records.sort(key=lambda row: row["published"], reverse=True)
    price_sources, price_warnings = collect_price_sources(session, records, cutoff)
    sources.extend(price_sources)
    table_warnings.extend(price_warnings)
    return records, {
        "label": "Petrolimex",
        "pages_received": pages_received,
        "raw_rows_received": raw_rows,
        "items_retained": len(records),
        "sources": sources,
        "warnings": warnings,
        "table_warnings": table_warnings,
        **({"latest_periodic_volume": periodic} if periodic else {}),
    }


def collect_price_sources(session, records, cutoff):
    from desktop import fuel_regulation, petrolimex_retail

    sources, warnings = [], []
    for article in records:
        try:
            effective = petrolimex_retail.effective_at(article)
        except ValueError as exc:
            warnings.append(str(exc))
            continue
        if effective is not None and effective <= cutoff:
            break
    else:
        return sources, warnings
    try:
        table, receipt = petrolimex_retail.load(
            article, effective, cutoff,
            lambda url: read_source(session, url, petrolimex_retail.SOURCE_NAME),
        )
        sources.append(receipt)
        petrolimex_retail.add_to_notice(article, table)
    except (requests.RequestException, ValueError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        warnings.append("Bảng giá bán lẻ Petrolimex: " + reason)
    try:
        receipts, issues = fuel_regulation.add_to_notice(
            article, effective, cutoff, lambda url: read_source(session, url, fuel_regulation.SOURCE_NAME),
        )
        sources.extend(receipts)
        warnings.extend(issues)
    except (requests.RequestException, ValueError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        warnings.append("Mức Quỹ Bình ổn: " + reason)
    return sources, warnings


def combine(aggregated, coverage, disclosed, receipt):
    """Keep the original aggregator receipt and prefer the issuer on duplicate items."""
    keys = {(" ".join(row["headline"].casefold().split()), row["published"][:10]) for row in disclosed}
    urls = {row["url"] for row in disclosed}
    merged = disclosed + [
        row for row in aggregated
        if row["url"] not in urls
        and (" ".join(row["headline"].casefold().split()), row["published"][:10]) not in keys
    ]
    merged.sort(key=lambda row: row["published"], reverse=True)
    limit = coverage["article_limit"]
    chosen = merged[:limit]
    status = coverage["status"]
    if chosen:
        status = (
            "partial" if receipt["warnings"] or status in ("partial", "unavailable") else "available"
        )
    return chosen, {
        **coverage,
        "source_label": "Vietcap và kênh công bố Petrolimex",
        "status": status,
        "items_retained": len(chosen),
        "pages_received": coverage["pages_received"] + receipt["pages_received"],
        "raw_rows_received": coverage["raw_rows_received"] + receipt["raw_rows_received"],
        "limit_reached": coverage["limit_reached"] or len(merged) > limit,
        "coverage": "Tiêu đề và trích đoạn có ngày công bố từ Vietcap và Petrolimex. Mẫu dữ liệu có giới hạn.",
        "aggregator": coverage,
        "issuer": {
            key: value for key, value in receipt.items() if key != "sources"
        } | {"items_in_snapshot": sum(row.get("source") == "Petrolimex" for row in chosen)},
    }
