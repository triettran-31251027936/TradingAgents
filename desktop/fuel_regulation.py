"""Dated fuel stabilization rates from public Ministry of Industry and Trade releases."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime

import requests
from bs4 import BeautifulSoup

from desktop.petrolimex_tables import RATE_COLUMNS

ROOT = "https://moit.gov.vn/tin-tuc/"
SOURCE_NAME = "Vietnam Ministry of Industry and Trade fuel regulation"
STATUS = "official_regulatory_release"
GROUPS = {
    "Xăng sinh học": "VND/lít",
    "Dầu điêzen": "VND/lít",
    "Dầu madút": "VND/kg",
}
PRICE_IMAGE_GROUP = {
    "Xăng E5 và E10": "Xăng sinh học",
    "Điêzen 0,05 S-II": "Dầu điêzen",
    "Điêzen 0,001 S-V": "Dầu điêzen",
    "Mazut": "Dầu madút",
}
TABLE_KEY = "fuel_stabilization_unit_rates"
FUND = "Quỹ bình ổn giá xăng dầu"
PREVIOUS_CYCLE = re.compile(
    r"giữa kỳ điều hành giá ngày (\d{1,2}/\d{1,2}/\d{4}) và kỳ điều hành ngày (\d{1,2}/\d{1,2}/\d{4})",
    re.I,
)
RATE = re.compile(
    r"^-\s*(Xăng sinh học|Dầu điêzen|Dầu madút):\s*"
    r"(\d{1,3}(?:\.\d{3})*) đồng/(lít|kg)[;.]?$",
    re.I,
)


def normalize(node):
    return unicodedata.normalize("NFC", " ".join(node.get_text(" ", strip=True).split())) if node else ""


def parse_rates(lines, heading):
    anchor = re.compile(
        rf"(?:\d+\s*\.\s*)*{heading} {FUND} \(nguồn tạm ứng từ ngân sách nhà nước\)",
        re.I,
    )
    starts = [index for index, line in enumerate(lines) if anchor.fullmatch(line)]
    if len(starts) != 1:
        raise ValueError("Không có đề mục mức quỹ duy nhất")
    start, = starts
    group_names = {name.casefold(): name for name in GROUPS}
    rates = {}
    for line in lines[start + 1:]:
        match = RATE.fullmatch(line)
        if not match:
            if line.startswith("-"):
                raise ValueError("Dòng mức quỹ có sản phẩm hoặc đơn vị chưa xác minh")
            break
        name = group_names[match[1].casefold()]
        if GROUPS[name] != "VND/" + match[3].casefold() or name in rates:
            raise ValueError("Bảng mức quỹ trùng nhóm hoặc sai đơn vị")
        rates[name] = int(match[2].replace(".", ""))
    if rates.keys() != GROUPS.keys():
        raise ValueError("Bảng mức quỹ thiếu nhóm xăng dầu")
    return rates


def parse(raw, url, day, cutoff):
    soup = BeautifulSoup(raw, "html.parser", from_encoding="utf-8")
    canonical = soup.select_one('link[rel="canonical"]')
    article = soup.select_one("article.article-new")
    heading = normalize(article.select_one("h1.article-title")) if article else ""
    title = re.fullmatch(
        r"Thông tin về việc điều hành giá xăng dầu ngày (\d{1,2}/\d{1,2}/\d{4})", heading,
    )
    if not canonical or canonical.get("href") != url or not title:
        raise ValueError("Trang Bộ Công Thương không xác nhận đúng công bố")
    if datetime.strptime(title[1], "%d/%m/%Y").date() != day:
        raise ValueError("Tiêu đề Bộ Công Thương không khớp ngày điều hành")
    publication = soup.select_one('meta[property="article:published_time"][content]')
    if publication is None:
        raise ValueError("Thiếu thời điểm Bộ Công Thương đăng công bố")
    published = datetime.fromisoformat(publication["content"])
    if not published.tzinfo or published > cutoff or published.date() != day:
        raise ValueError("Công bố Bộ Công Thương nằm ngoài thời điểm phân tích")

    lines = [line for p in article.select(".article-content.common-content p") if (line := normalize(p))]
    times = {
        datetime(int(match[5]), int(match[4]), int(match[3]), int(match[1]), int(match[2]), tzinfo=published.tzinfo)
        for line in lines
        if (match := re.search(
            rf"Trích lập và chi sử dụng {FUND}.*?Áp dụng từ (\d{{1,2}}) giờ (\d{{2}})[’'′]? "
            r"ngày (\d{1,2}) tháng (\d{1,2}) năm (\d{4})\b",
            line, re.I,
        ))
    }
    if len(times) != 1:
        raise ValueError("Không xác minh được giờ hiệu lực mức quỹ")
    effective, = times
    if effective.date() != day or effective > cutoff:
        raise ValueError("Mức quỹ nằm ngoài kỳ hoặc giờ hiệu lực")
    previous_days = {
        datetime.strptime(match[1], "%d/%m/%Y").date()
        for line in lines
        if (match := PREVIOUS_CYCLE.search(line))
        and datetime.strptime(match[2], "%d/%m/%Y").date() == day
    }
    previous_day = None
    if len(previous_days) == 1:
        candidate, = previous_days
        if candidate < day:
            previous_day = candidate
    return {
        "published": published.isoformat(),
        "effective": effective,
        "previous_day": previous_day,
        "levy": parse_rates(lines, "Trích lập"),
        "disbursement": parse_rates(lines, "Chi sử dụng"),
    }


def load(day, cutoff, read_source):
    last_error = None
    for spelling in ("dieu-hanh", "dieu-hang"):
        url = ROOT + f"thong-tin-ve-viec-{spelling}-gia-xang-dau-ngay-{day:%d-%m-%Y}.html"
        try:
            raw, receipt = read_source(url)
        except requests.HTTPError as exc:
            if exc.response is None or exc.response.status_code not in (301, 302, 303, 307, 308, 404):
                raise
            last_error = exc
            continue
        release = parse(raw, url, day, cutoff)
        return release, receipt
    raise ValueError("Chưa tìm thấy công bố điều hành của Bộ Công Thương") from last_error


def add_to_notice(article, effective, cutoff, read_source):
    release, source = load(effective.date(), cutoff, read_source)
    if release["effective"] != effective:
        raise ValueError("Giờ áp dụng của Bộ Công Thương và thông cáo Petrolimex khác nhau")
    previous = previous_source = None
    warnings = []
    if prior_day := release["previous_day"]:
        try:
            previous, previous_source = load(prior_day, effective, read_source)
        except (requests.RequestException, ValueError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            warnings.append("Mức quỹ kỳ trước: " + reason)

    rows = {
        name: {
            "product": name,
            "unit": unit,
            "levy_previous": previous["levy"][name] if previous else None,
            "levy_new": release["levy"][name],
            "disbursement_previous": previous["disbursement"][name] if previous else None,
            "disbursement_new": release["disbursement"][name],
        }
        for name, unit in GROUPS.items()
    }
    table = {
        "status": STATUS,
        "title": "Mức trích và chi Quỹ Bình ổn theo đơn vị",
        "columns": RATE_COLUMNS,
        "rows": list(rows.values()),
        "published": release["published"],
        "effective_from": effective.isoformat(),
        "source": source["url"],
        "source_sha256": source["sha256"],
        "article_url": article["url"],
        "reference": "Thông tin điều hành Bộ Công Thương",
        "scope": "Mức trích và chi theo đơn vị sản phẩm của kỳ điều hành. Mức cũ chỉ hiện khi xác minh công bố kỳ trước.",
    }
    if previous:
        table.update(
            previous_effective_from=previous["effective"].isoformat(), reference_url=previous_source["url"],
            reference_label="Công bố kỳ trước", previous_source_sha256=previous_source["sha256"],
        )
    facts = article.setdefault("operating_facts", {})
    original = facts.get(TABLE_KEY)
    if original:
        matched = all(
            (group := rows.get(PRICE_IMAGE_GROUP.get(item["product"]))) and all(
                group[key] is None or group[key] == item[key] for key in (
                    "unit", "levy_previous", "levy_new", "disbursement_previous", "disbursement_new",
                )
            )
            for item in original["rows"]
        )
        if not matched:
            raise ValueError("Mức quỹ Bộ Công Thương không khớp bảng Petrolimex")
        original["regulator_corroboration"] = table
    else:
        facts[TABLE_KEY] = table
    return [item for item in (source, previous_source) if item], warnings
