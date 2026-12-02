"""Dated NHNN briefing facts published by Deposit Insurance of Vietnam.

This is a release adapter, not a daily policy-rate series or a vintage archive.
Missing or changed prose never becomes a guessed number.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from desktop.vietnam import TZ, write_json

ROOT = "https://div.gov.vn/"
SEED = (
    ROOT
    + "ngan-hang-nha-nuoc-hop-bao-ve-ket-qua-dieu-hanh-chinh-sach-tien-te-va-hoat-dong-ngan-hang-9-thang-thuc-day-ngan-hang-so-bao-dam-quyen-loi-hop-phap-cua-nguoi-gui-tien"
)
# Dated reports of the same briefings. A historical fact must match both
# publications, including the comparison base and observation period.
HISTORICAL_BRIEFINGS = (
    ("2026-10-08", SEED, "2026-10-07", "https://vov.gov.vn/tang-truong-tin-dung-1669-lai-suat-van-chiu-suc-ep-dtnew-1168485"),
    (
        "2026-07-02",
        ROOT + "ngan-hang-nha-nuoc-hop-bao-ve-ket-qua-dieu-hanh-chinh-sach-tien-te-va-hoat-dong-ngan-hang-6-thang-dau-nam-2026",
        "2026-07-02",
        "https://vov.gov.vn/du-no-tin-dung-toan-he-thong-dat-tren-1997-trieu-ty-dong-dtnew-1152291",
    ),
)
# Two dated reports of the same NHNN observation. Neither is a daily rate feed.
OCTOBER_DEPOSIT_BRIEFINGS = (
    (
        "2026-10-20",
        "https://baophapluat.vn/ngan-hang-nha-nuoc-yeu-cau-giam-lai-suat-thuc-chat.html",
        ".article__body",
    ),
    (
        "2026-10-31",
        "https://tapchikinhtetaichinh.vn/lai-suat-ty-gia-hom-nay-hon-20-ngan-hang-giam-lai-suat-usd-ha-nhiet-171170.html",
        ".__MASTERCMS_CONTENT",
    ),
)
OCTOBER_CREDIT_BRIEFINGS = (
    OCTOBER_DEPOSIT_BRIEFINGS[0],
    (
        "2026-10-19",
        "https://tapchikinhtetaichinh.vn/thong-doc-yeu-cau-giam-lai-suat-thuc-chat-ngan-hang-chap-nhan-chia-se-loi-nhuan-169948.html",
        ".__MASTERCMS_CONTENT",
    ),
)
OCTOBER_PAIRS = {
    "deposit": (OCTOBER_DEPOSIT_BRIEFINGS, "2026-10-10"),
    "credit": (OCTOBER_CREDIT_BRIEFINGS, "2026-10-14"),
}
UNITS = {
    "vn_credit_stock": "VND",
    "vn_credit_ytd": "fraction",
    "vn_credit_yoy": "fraction",
    "vn_new_deposit_rate": "fraction/year",
}
MAX_BYTES = 2_000_000


def trusted(url, *, corroboration=False):
    p = urlparse(url)
    host = "vov.gov.vn" if corroboration else "div.gov.vn"
    return p.scheme == "https" and p.netloc == host and not p.query and not p.fragment


def parse(raw, url, observed, *, corroboration=False):
    if observed.tzinfo is None:
        raise ValueError("Monetary observation requires timezone")
    if not trusted(url, corroboration=corroboration) or len(raw.encode()) > MAX_BYTES:
        raise ValueError("Untrusted or oversized monetary release")
    soup = BeautifulSoup(raw, "html.parser")
    body, stamp, title = (
        soup.select_one(".entry-content"),
        soup.select_one(".date_post_core"),
        soup.find("h1"),
    )
    if corroboration:
        parts = soup.select(".muc03, .chiTietTinBai")
        stamp = soup.select_one(".text-2 span")
        title = soup.find("title")
    else:
        parts = [body] if body is not None else []
    if not parts or stamp is None or title is None:
        raise ValueError("Monetary release schema changed")
    published = re.search(r"\b(\d{2})/(\d{2})/(20\d{2})\b", stamp.get_text())
    title_text = title.get_text(" ", strip=True)
    if not published or (
        not corroboration and (
            "ngân hàng nhà nước" not in title_text.lower()
            or "họp báo" not in title_text.lower()
        )
    ):
        raise ValueError("Not a dated NHNN briefing")
    published = date(int(published[3]), int(published[2]), int(published[1]))
    if published > observed.date():
        raise ValueError("Future monetary release")
    text = " ".join(" ".join(part.get_text(" ", strip=True).split()) for part in parts)
    digest = hashlib.sha256(raw.encode()).hexdigest()
    candidates = {k: [] for k in UNITS}

    def add(alias, value, period):
        if period > published:
            return
        candidates[alias].append((value, period.isoformat()))

    def projected(match):
        start = text.rfind(". ", 0, match.start()) + 2
        return bool(
            re.search(
                r"dự kiến|mục tiêu|phấn đấu|kỳ vọng|dự báo",
                text[max(0, start - 2) : match.start()],
                re.I,
            )
        )

    number = r"\d+(?:,\d+)?"
    # Fully dated subject and explicit comparison years are required. Do not
    # pick up an individual bank, a credit programme, or a target for next year.
    pattern = rf"đến ngày (\d{{1,2}})/(\d{{1,2}})/(20\d{{2}}), dư nợ tín dụng toàn hệ thống đạt (trên |khoảng )?({number}) triệu tỷ đồng, tăng ({number})% so với cuối năm (20\d{{2}})(?: và |[,;]\s*)tăng ({number})% so với cùng kỳ năm (20\d{{2}})"
    for m in re.finditer(pattern, text, re.I):
        if projected(m):
            continue
        period = date(int(m[3]), int(m[2]), int(m[1]))
        if int(m[7]) != period.year - 1 or int(m[9]) != period.year - 1:
            continue
        if m[4] is None:  # "trên" is a lower bound, not the outstanding balance.
            add("vn_credit_stock", float(m[5].replace(",", ".")) * 1e15, period)
        add("vn_credit_ytd", float(m[6].replace(",", ".")) / 100, period)
        add("vn_credit_yoy", float(m[8].replace(",", ".")) / 100, period)
    pattern = rf"Đến ngày (\d{{1,2}})/(\d{{1,2}})/(20\d{{2}}), lãi suất tiền gửi bình quân của các giao dịch phát sinh mới ở mức ({number})%/năm"
    for m in re.finditer(pattern, text, re.I):
        if projected(m):
            continue
        add(
            "vn_new_deposit_rate",
            float(m[4].replace(",", ".")) / 100,
            date(int(m[3]), int(m[2]), int(m[1])),
        )
    metrics, conflicts = {}, []
    for alias, rows in candidates.items():
        if not rows:
            continue
        periods = sorted({p for _, p in rows})
        latest = periods[-1]
        values = {v for v, p in rows if p == latest}
        if len(values) != 1:
            conflicts.append(alias)
            continue
        value = values.pop()
        if value < 0 or (alias != "vn_credit_stock" and value > 1):
            continue
        metrics[alias] = {
            "value": value,
            "unit": UNITS[alias],
            "asof": latest,
            "source": url,
            "published": published.isoformat(),
            "observed_at": observed.isoformat(),
            "source_sha256": digest,
            "status": "available",
            "formula": "Exact dated NHNN briefing fact published by DIV; percent /100 or million-billion VND *1e15; new-deposit average is NOT a policy rate",
        }
    return {
        "url": url,
        "title": title_text,
        "published": published.isoformat(),
        "observed_at": observed.isoformat(),
        "sha256": digest,
        "metrics": metrics,
        "conflicts": conflicts,
    }


def parse_october_report(raw, source, observed, kind):
    published, url, selector = source
    if len(raw.encode()) > MAX_BYTES:
        raise ValueError("Oversized October monetary release")
    soup = BeautifulSoup(raw, "html.parser")
    stamp = soup.select_one('meta[property="article:published_time"]')
    title = soup.select_one("h1")
    body = soup.select_one(selector)
    try:
        published_at = datetime.fromisoformat(stamp["content"])
    except (TypeError, KeyError, ValueError) as exc:
        raise ValueError("October monetary publication date missing") from exc
    if (
        published_at.tzinfo is None or not title or not body
        or published_at.astimezone(TZ).date().isoformat() != published
        or published_at > observed
    ):
        raise ValueError("October monetary release identity or publication date mismatch")
    text = " ".join(body.get_text(" ", strip=True).split())
    if kind == "credit":
        # Match a measured system-wide balance with both explicit comparison
        # bases, keeping the VND bn scale. Exclude indicative targets.
        matches = set(re.findall(
            r"đến ngày 14/10/2026, dư nợ tín dụng đối với nền kinh tế đạt "
            r"(\d{1,3}(?:\.\d{3}){2}) tỷ đồng, tăng (\d{1,2},\d{2})% "
            r"so với cuối năm (?:2025|trước) và tăng (\d{1,2},\d{2})% so với cùng kỳ",
            text,
            flags=re.I,
        ))
        if len(matches) != 1:
            raise ValueError("No unique October NHNN credit observation")
        amount, ytd, yoy = matches.pop()
        values = {
            "vn_credit_stock": int(amount.replace(".", "")) * 10**9,
            "vn_credit_ytd": float(ytd.replace(",", ".")) / 100,
            "vn_credit_yoy": float(yoy.replace(",", ".")) / 100,
        }
    else:
        rates = set(re.findall(
            r"đến ngày 10/10/2026, lãi suất tiền gửi bình quân của các giao dịch phát sinh mới "
            r"(?:ở mức|đạt) (\d{1,2},\d{2})%/năm, tăng 1,21 điểm phần trăm so với cuối năm 2025",
            text,
            flags=re.I,
        ))
        if len(rates) != 1:
            raise ValueError("No unique October NHNN new-deposit observation")
        values = {"vn_new_deposit_rate": float(rates.pop().replace(",", ".")) / 100}
    return {
        "url": url,
        "title": title.get_text(" ", strip=True),
        "published": published,
        "observed_at": observed.isoformat(),
        "sha256": hashlib.sha256(raw.encode()).hexdigest(),
        "values": values,
    }


def read_october_pair(path, now, kind):
    briefings, _ = OCTOBER_PAIRS[kind]
    if not path.is_file() or path.is_symlink():
        return []
    try:
        hashes = json.loads(path.read_text())
        if len(hashes) != len(briefings):
            return []
        records = []
        for checksum, source in zip(hashes, briefings, strict=True):
            if not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-f]{64}", checksum):
                return []
            archive = path.with_name("raw_" + checksum + ".json")
            if not archive.is_file() or archive.is_symlink():
                return []
            stored = json.loads(archive.read_text())
            observed = datetime.fromisoformat(stored["observed_at"])
            if observed.tzinfo is None or observed > now or stored["url"] != source[1]:
                return []
            record = parse_october_report(stored["html"], source, observed, kind)
            if record["sha256"] != checksum:
                return []
            records.append(record)
        return records
    except (OSError, TypeError, KeyError, ValueError):
        return []


def load(asof, cache_dir, *, now=None, session=None):
    now = (now or datetime.now(TZ)).astimezone(TZ)
    target = date.fromisoformat(asof)
    path = Path(cache_dir) / "vn-macro" / "monetary" / (asof + ".json")
    cached = json.loads(path.read_text()) if path.is_file() and not path.is_symlink() else None
    result = {
        "asof": asof,
        "metrics": {
            k: {
                "value": None,
                "unit": u,
                "asof": asof,
                "source": ROOT,
                "status": "missing",
                "formula": "No eligible dated NHNN briefing fact; no estimate",
            }
            for k, u in UNITS.items()
        },
        "sources": [],
        "releases": [],
        "warnings": [],
        "scope": "Selected NHNN briefings published by DIV and paired dated accounts; coverage/latest-release completeness not guaranteed. No daily policy rate, credit limit, individual-bank growth or historical revision archive.",
    }
    if target > now.date():
        result["warnings"].append("Future monetary query withheld")
        return result
    historical = target < now.date()
    eligible_pairs = {
        kind: (briefings, day)
        for kind, (briefings, day) in OCTOBER_PAIRS.items()
        if all(source[0] <= asof for source in briefings)
    }
    can_replay = cached and all(f"october_{kind}_checked" in cached for kind in eligible_pairs)
    if historical and can_replay and (
        datetime.fromisoformat(cached["observed_at"]).astimezone(TZ).date() <= target
        or cached.get("source_basis") == "cross_checked_dated_briefings"
    ):
        return with_last_observations(cached)
    if not historical and can_replay and (now - datetime.fromisoformat(cached["observed_at"])).total_seconds() < 21600:
        return with_last_observations(cached)
    session = session or requests.Session()
    session.headers.update({"User-Agent": "TradingAgents-Research/0.8", "Accept": "text/html"})

    def fetch(url, *, corroboration=False):
        r = session.get(url, timeout=(8, 20))
        r.raise_for_status()
        if not trusted(r.url, corroboration=corroboration) or len(r.content) > MAX_BYTES:
            raise ValueError("Unexpected monetary source redirect or size")
        return r.text

    def archive(raw, record):
        receipt = path.parent / ("raw_" + record["sha256"] + ".json")
        if not receipt.is_file() or receipt.is_symlink():
            write_json(
                receipt,
                {"url": record["url"], "observed_at": record["observed_at"], "html": raw},
            )
        result["sources"].append(
            {k: record[k] for k in ("url", "published", "observed_at", "sha256")}
        )

    if historical:
        result["scope"] += " Historical facts require matching DIV and VOV dated reports, retrieved later."
        for published, url, witness_date, witness_url in HISTORICAL_BRIEFINGS:
            if not 0 <= (target - date.fromisoformat(published)).days <= 62:
                continue
            try:
                raw = fetch(url)
                record = parse(raw, url, now)
                witness_raw = fetch(witness_url, corroboration=True)
                witness = parse(witness_raw, witness_url, now, corroboration=True)
                if record["published"] != published or witness["published"] != witness_date:
                    raise ValueError("Dated reports do not match the curated publication dates")
                for alias, metric in list(record["metrics"].items()):
                    other = witness["metrics"].get(alias)
                    if other is None or (other["asof"], other["value"]) != (metric["asof"], metric["value"]):
                        del record["metrics"][alias]
                        result["warnings"].append("Historical monetary fact not corroborated: " + alias)
                    else:
                        metric["corroborating_source"] = witness_url
                        metric["corroborating_sha256"] = witness["sha256"]
                        metric["formula"] += "; matched to the dated VOV report, retrieved after analysis date"
                archive(raw, record)
                archive(witness_raw, witness)
                result["releases"].append(record)
            except (requests.RequestException, ValueError) as exc:
                result["warnings"].append("Historical monetary release: " + type(exc).__name__)
        if not result["releases"]:
            result["warnings"].append("No eligible corroborated historical NHNN release")
    else:
        urls = [SEED]
        try:
            homepage = BeautifulSoup(fetch(ROOT), "html.parser")
            for a in homepage.find_all("a", href=True):
                title = a.get_text(" ", strip=True).lower()
                url = urljoin(ROOT, a["href"])
                if (
                    "ngân hàng nhà nước" in title
                    and "họp báo" in title
                    and trusted(url)
                    and url not in urls
                ):
                    urls.append(url)
            urls = urls[:4]
        except (requests.RequestException, ValueError) as exc:
            result["warnings"].append("Monetary release discovery: " + type(exc).__name__)
        for url in urls:
            try:
                raw = fetch(url)
                record = parse(raw, url, now)
                archive(raw, record)
                result["releases"].append(record)
                result["warnings"].extend(
                    "Conflicting monetary fact withheld: " + k for k in record["conflicts"]
                )
            except (requests.RequestException, ValueError) as exc:
                result["warnings"].append("Monetary release: " + type(exc).__name__)
    for kind, (briefings, period_day) in eligible_pairs.items():
        flag = f"october_{kind}_checked"
        try:
            pair_path = path.parent / f"october-{kind}-pair-v1.json"
            records = read_october_pair(pair_path, now, kind)
            fresh = []
            if not records:
                for source in briefings:
                    url = source[1]
                    response = session.get(url, timeout=(6, 15))
                    response.raise_for_status()
                    if response.url != url or len(response.content) > MAX_BYTES:
                        raise ValueError("Unexpected October monetary response")
                    raw = response.content.decode("utf-8")
                    fresh.append(raw)
                    records.append(parse_october_report(raw, source, now, kind))
            primary, witness = records
            if primary["values"] != witness["values"]:
                raise ValueError("October monetary observation sources disagree")
            if fresh:
                for raw, record in zip(fresh, records, strict=True):
                    archive(raw, record)
                write_json(pair_path, [record["sha256"] for record in records])
            else:
                result["sources"].extend(
                    {k: record[k] for k in ("url", "published", "observed_at", "sha256")}
                    for record in records
                )
            facts = {}
            for alias, value in primary["values"].items():
                scope = (
                    "System-wide credit outstanding; YTD and YoY denominators are distinct."
                    if kind == "credit" else "New-deposit average is NOT a policy rate."
                )
                facts[alias] = {
                    "value": value,
                    "unit": UNITS[alias],
                    "asof": period_day,
                    "source": primary["url"],
                    "published": max(primary["published"], witness["published"]),
                    "observed_at": max(primary["observed_at"], witness["observed_at"]),
                    "source_sha256": primary["sha256"],
                    "corroborating_source": witness["url"],
                    "corroborating_sha256": witness["sha256"],
                    "status": "available",
                    "formula": "NHNN observation matched across two dated reports. "
                               "Use only after both reports were public. " + scope,
                }
            result["releases"].append({
                **{k: v for k, v in primary.items() if k != "values"},
                "metrics": facts, "conflicts": [],
            })
            result[flag] = True
        except (OSError, ValueError, requests.RequestException) as exc:
            result[flag] = False
            result["warnings"].append(f"October NHNN {kind} pair: {type(exc).__name__}")
    for alias in UNITS:
        if any(alias in r["conflicts"] for r in result["releases"]):
            continue
        rows = [r["metrics"][alias] for r in result["releases"] if alias in r["metrics"]]
        if not rows:
            continue
        latest = max(r["asof"] for r in rows)
        rows = [r for r in rows if r["asof"] == latest]
        if len({r["value"] for r in rows}) != 1:
            result["warnings"].append("Cross-release conflict withheld: " + alias)
            continue
        metric = rows[0]
        metric["lag_days"] = (target - date.fromisoformat(metric["asof"])).days
        if metric["lag_days"] > 62:
            metric = {
                **metric,
                "value": None,
                "status": "stale",
                "last_observation": {"value": metric["value"], "asof": metric["asof"]},
                "formula": metric["formula"] + "; older than 62 days, withheld",
            }
        result["metrics"][alias] = metric
    result["sources"] = list({(row["url"], row["sha256"]): row for row in result["sources"]}.values())
    result["observed_at"] = now.isoformat()
    if not result["releases"] and cached:
        return with_last_observations({
            **cached,
            "warnings": cached["warnings"]
            + result["warnings"]
            + ["Cached monetary snapshot after source failure"],
        })
    if historical and any(m["value"] is not None for m in result["metrics"].values()):
        result["source_basis"] = "cross_checked_dated_briefings"
    write_json(path, result)
    return result


def with_last_observations(bundle):
    """Restore separately labelled stale data from archived release receipts."""
    for name, metric in bundle.get("metrics", {}).items():
        if metric["status"] != "stale" or metric.get("last_observation") or not metric.get("source_sha256"):
            continue
        matched = set()
        for release in bundle.get("releases", []):
            original = release.get("metrics", {}).get(name)
            if (
                original and original.get("value") is not None
                and all(original.get(key) == metric.get(key) for key in ("asof", "source_sha256"))
            ):
                matched.add(original["value"])
        if len(matched) == 1:
            metric["last_observation"] = {"value": matched.pop(), "asof": metric["asof"]}
    return bundle


def tool(bundle, indicator):
    metric = bundle.get("metrics", {}).get(indicator)
    return json.dumps(
        {
            "indicator": indicator,
            "metric": metric,
            "scope": bundle.get("scope"),
            "status": metric["status"] if metric and (
                metric.get("value") is not None or metric.get("last_observation")
            ) else "unavailable",
            "warnings": bundle.get("warnings", []),
        },
        ensure_ascii=False,
    )
