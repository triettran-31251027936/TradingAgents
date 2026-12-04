"""Dated Vietnamese issuer schedules and business plans, with source receipts."""

import hashlib
import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

from desktop.company_profile import plain
from desktop.insider_vietnam import folded
from desktop.issuer_disclosures import INDEX_ROW, PUSH_ROW
from desktop.issuer_governance import verified_document
from desktop.vietnam import TZ, write_json

CALENDAR_URL = "https://bidv.com.vn/vn/quan-he-nha-dau-tu/lich-su-kien/"
MAX_CALENDAR_BYTES = 3_000_000
AGM = {
    "name": "BIDV · Nghị quyết 340/2026/NQ-ĐHĐCĐ",
    "url": "https://bidv.com.vn/wps/wcm/connect/46cf8017-f8b7-4ceb-9113-e213728c3a12/340%2BNQ%2BDHDCD.pdf?CVID=pS.mtkd&MOD=AJPERES",
    "sha256": "89b940a1792d8dd6d698091c48dc1b350dc2b346f90f32f13e6a55fd4d724674",
    "published": "2026-04-24",
    "pdf_page": 2,
}
PLAN = {
    "name": "BIDV · Báo cáo 2925/BC-BIDV về kế hoạch 2026",
    "url": "https://bidv.com.vn/wps/wcm/connect/999a9ed0-1922-4aba-ba41-e65e76e208d6/2925.pdf?CVID=pSWYnVX&MOD=AJPERES",
    "sha256": "7a9409c1fa1b87d357df962fe18462c7e184d5c56de71c8db588a7f31e49c677",
    "published": "2026-04-24",
    "pdf_page": 4,
}
FILING = re.compile(r"\b(?:bao cao tai chinh|bctc)\b.*\bquy (iv|iii|ii|i|[1-4])(?: nam)? (20\d{2})\b")
QUARTERS = {"i": 1, "ii": 2, "iii": 3, "iv": 4}
SCOPE = (
    "Lịch do doanh nghiệp đăng có thể thay đổi. Chỉ tiêu điều hành thuộc kỳ và phạm vi được ghi trong "
    "công bố của BIDV. Dự báo đồng thuận EPS, doanh thu và giá mục tiêu chưa được xác minh."
)


def parse_calendar(raw, observed_at, asof):
    if observed_at.tzinfo is None or observed_at.astimezone(TZ).date().isoformat() != asof:
        raise ValueError("The calendar requires an observation on its analysis date")
    html = raw.decode("utf-8")
    if len(raw) > MAX_CALENDAR_BYTES or "<title>Lịch sự kiện</title>" not in html:
        raise ValueError("Unexpected BIDV calendar body")
    rows = INDEX_ROW.findall(html)
    if not rows or len(rows) != len(PUSH_ROW.findall(html)):
        raise ValueError("The calendar contains unreadable rows")
    events = {}
    for row in rows:
        title = re.search(r"(?m)^\s*title:\s*formatTitle\('(.*)'\),\s*$", row)
        scheduled = re.search(r"(?m)^\s*publishdate:\s*'(\d{2}/\d{2}/\d{4})',\s*$", row)
        if not title or not scheduled:
            raise ValueError("A calendar row has no title or date")
        day = datetime.strptime(scheduled[1], "%d/%m/%Y").date().isoformat()
        title_text = plain(title[1])
        match = FILING.search(folded(title_text))
        if day < asof or not match:
            continue
        quarter = int(match[1]) if match[1].isdigit() else QUARTERS[match[1]]
        period = f"{match[2]}-Q{quarter}"
        last_month = 3 * quarter
        following_month = date(int(match[2]) + (last_month == 12), last_month % 12 + 1, 1)
        if day < following_month.isoformat():
            continue
        current = {"type": "financial_statements_release", "status": "scheduled", "title": title_text,
                   "scheduled_date": day, "fiscal_period": period}
        if period in events and day != events[period]["scheduled_date"]:
            raise ValueError("Conflicting publication dates for the same filing period")
        events[period] = current
    return {
        "status": "observed", "source_url": CALENDAR_URL, "asof": asof,
        "observed_at": observed_at.astimezone(TZ).isoformat(),
        "sha256": hashlib.sha256(raw).hexdigest(), "rows_reviewed": len(rows),
        "events": sorted(events.values(), key=lambda event: event["scheduled_date"]),
    }


def load_calendar(asof, cache_dir, *, now=None):
    asof = date.fromisoformat(asof).isoformat()
    fixed_clock = now is not None
    now = (now or datetime.now(TZ)).astimezone(TZ)
    today = now.date().isoformat()
    path = Path(cache_dir) / "issuer-events" / ("BID_" + asof + ".json")
    prior = None
    if asof <= today and path.is_file() and not path.is_symlink():
        try:
            record = json.loads(path.read_text())
            observed = datetime.fromisoformat(record["observed_at"]).astimezone(TZ)
            if record["source_url"] == CALENDAR_URL and record["asof"] == asof == observed.date().isoformat() and observed <= now:
                prior = record
                if asof < today or now - observed < timedelta(hours=1):
                    return prior
        except (OSError, KeyError, TypeError, ValueError):
            pass
    if asof != today:
        return {"status": "withheld", "reason": "Chưa có quan sát lịch cùng ngày phân tích.", "source_url": CALENDAR_URL}
    try:
        with requests.get(CALENDAR_URL, stream=True, timeout=(6, 15)) as response:
            response.raise_for_status()
            if response.url != CALENDAR_URL:
                raise ValueError("Unexpected BIDV calendar redirect")
            raw = bytearray()
            for chunk in response.iter_content(65536):
                raw.extend(chunk)
                if len(raw) > MAX_CALENDAR_BYTES:
                    raise ValueError("Oversized BIDV calendar")
        record = parse_calendar(raw, now if fixed_clock else datetime.now(TZ), asof)
        write_json(path, record)
        return record
    except (OSError, ValueError, requests.RequestException) as exc:
        return {**(prior or {}), "status": "cached_source_error" if prior else "unavailable",
                "source_url": CALENDAR_URL, "reason": type(exc).__name__}


def load(ticker, asof, cache_dir, metrics, *, stock_rights=()):
    if ticker != "BID":
        return {}
    from desktop.analyst_forecasts import load as load_forecasts

    calendar = load_calendar(asof, cache_dir)
    sample = load_forecasts(asof, cache_dir, stock_rights)
    result = {
        "calendar": calendar,
        "analyst_sample": {key: value for key, value in sample.items() if key not in ("sources", "warnings")},
        "consensus": {"status": "unavailable", "eps": None, "revenue": None, "price_target": None},
        "scope": SCOPE,
        "sources": [{"name": "BIDV · Lịch công bố BCTC", "url": CALENDAR_URL,
                     **{key: calendar.get(key) for key in ("sha256", "status", "observed_at")}},
                    *sample["sources"]],
        "warnings": sample["warnings"],
    }
    if asof < AGM["published"]:
        return result
    try:
        for source in (AGM, PLAN):
            verified_document(source, cache_dir, max_bytes=6_000_000)
    except (OSError, ValueError, requests.RequestException) as exc:
        result["warnings"].append("BIDV · Kế hoạch kinh doanh chưa xác minh: " + type(exc).__name__)
        return result
    result["sources"] += [{**source, "status": "verified"} for source in (AGM, PLAN)]
    result["issuer_plan"] = {
        "period": "FY2026", "source_url": PLAN["url"] + "#page=4",
        "resolution_url": AGM["url"] + "#page=2",
        "issued_date": AGM["published"], "asset_growth_range": [0.05, 0.10],
        "bank_only_npl_max": 0.016, "pretax_profit_target": None,
        "pretax_profit_note": "Theo phê duyệt của cơ quan có thẩm quyền. Tài liệu này chưa nêu con số.",
    }
    npl = metrics.get("bank_issuer_npl_circular31_bank_only", {})
    if npl.get("value") is not None and npl["asof"] == "2026-09-30" and npl.get("published", "9999") <= asof:
        result["issuer_plan"]["npl_comparison"] = {
            "observed": npl["value"], "asof": npl["asof"], "source": npl["source"],
            "headroom_bps": round((0.016 - npl["value"]) * 10_000, 6),
            "scope": "So sánh số riêng ngân hàng theo Thông tư 31 tại Q3 với chỉ tiêu cả năm.",
        }
    assets = metrics.get("total_assets", {})
    if assets.get("value") is not None and assets["asof"] == "2026-Q3 public:2026-10-30":
        result["issuer_plan"]["asset_comparison"] = {
            "observed_growth_ytd": assets["value"] / 3_330_825_720_000_000 - 1,
            "asof": "2026-09-30", "reference_asof": "2025-12-31",
            "scope": "Tổng tài sản hợp nhất quý III so với số hợp nhất kiểm toán cuối 2025. Chưa phải kết quả cả năm.",
        }
    return result


def report(outlook):
    calendar = outlook["calendar"]
    text = "\n### Lịch công bố và kế hoạch kinh doanh BIDV\n\n"
    for event in calendar.get("events", []):
        text += (
            f"- **{event['scheduled_date']}** · Dự kiến công bố báo cáo tài chính **{event['fiscal_period']}**. "
            f"Quan sát lịch ngày {calendar['observed_at'][:10]}. [Lịch BIDV]({CALENDAR_URL})\n"
        )
    if calendar.get("status") == "cached_source_error":
        text += "- Kết nối nguồn thất bại khi cập nhật. Lịch hiển thị từ lần quan sát trước đó.\n"
    if not calendar.get("events"):
        text += "- Phiên bản lịch đã kiểm tra chưa cung cấp ngày công bố BCTC sắp tới có thể xác minh.\n"
    if plan := outlook.get("issuer_plan"):
        text += (
            "\nKế hoạch năm 2026 nêu tăng tổng tài sản **5–10%** và kiểm soát nợ xấu riêng ngân hàng "
            "theo Thông tư 31 ở mức **không quá 1,60%**. Số kế hoạch lợi nhuận trước thuế phụ thuộc "
            "phê duyệt của cơ quan có thẩm quyền. "
            f"[Báo cáo kế hoạch]({plan['source_url']}) · [Nghị quyết ĐHĐCĐ]({plan['resolution_url']})\n\n"
        )
        if npl := plan.get("npl_comparison"):
            value = f"{npl['observed']:.2%}".replace(".", ",")
            text += (
                f"- Nợ xấu riêng ngân hàng theo Thông tư 31 là **{value}** tại {npl['asof']}. "
                f"Chênh lệch giữa chỉ tiêu cả năm và số quý III là **{npl['headroom_bps']:g} điểm cơ bản**. "
                f"[Cập nhật kết quả BIDV]({npl['source']})\n"
            )
        if assets := plan.get("asset_comparison"):
            value = f"{assets['observed_growth_ytd']:.2%}".replace(".", ",")
            text += f"- Tổng tài sản hợp nhất tại {assets['asof']} tăng **{value}** so với cuối 2025.\n"
    text += "\n" + outlook["scope"] + "\n\n"
    if sample := outlook.get("analyst_sample"):
        from desktop.analyst_forecasts import report as forecasts_report

        text += forecasts_report(sample)
    return text
