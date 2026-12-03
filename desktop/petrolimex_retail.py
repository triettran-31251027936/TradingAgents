"""Published JSON used by Petrolimex's public customer-facing retail price table."""

from __future__ import annotations

import base64
import json
import re
from datetime import datetime
from urllib.parse import urlencode

from desktop.petrolimex_tables import PRICE_COLUMNS

PORTAL = "https://portals.petrolimex.com.vn/~apis/portals/cms.item/search"
CUSTOMER_TABLE = "https://www.petrolimex.com.vn/thong-tin-khach-hang.html"
SOURCE_NAME = "Petrolimex public retail price feed"
FILTERS = {
    "SystemID": "6783dc1271ff449e95b74a9520964169",
    "RepositoryID": "a95451e23b474fe5886bfb7cf843f53c",
    "RepositoryEntityID": "3801378fe1e045b1afa10de7c5776124",
    "Status": "Published",
}
NOTICE = re.compile(
    r"Petrolimex điều chỉnh giá xăng dầu từ (\d{1,2}) giờ (\d{2}) phút ngày (\d{1,2})\.(\d{1,2})\.(\d{4})"
)
PRODUCT_NAMES = {
    "Xăng E10 RON 95-V": "Xăng E10 RON 95 Mức 5",
    "Xăng E10 RON 95-III": "Xăng E10 RON 95 Mức 3",
    "Xăng E5 RON 92-II": "Xăng E5 RON 92 Mức 2",
    "Xăng E10 RON 92-II": "Xăng E10 RON 92 Mức 2",
    "DO 0,001S-V": "Điêzen 0,001S Mức 5",
    "DO 0,05S-II": "Điêzen 0,05S Mức 2",
    "Dầu hỏa 2-K": "Dầu hỏa 2 - K",
}


def request_url():
    search = {
        "FilterBy": {"And": [{key: {"Equals": value}} for key, value in FILTERS.items()]},
        "SortBy": {"LastModified": "Descending"},
        "Pagination": {"TotalRecords": -1, "TotalPages": 0, "PageSize": 0, "PageNumber": 0},
    }
    encoded = base64.urlsafe_b64encode(
        json.dumps(search, separators=(",", ":")).encode(),
    ).decode().rstrip("=")
    return PORTAL + "?" + urlencode({"x-request": encoded, "language": "vi-VN"})


def effective_at(article):
    match = NOTICE.fullmatch(article.get("headline", ""))
    if not match:
        return None
    hour, minute, day, month, year = map(int, match.groups())
    published = datetime.fromisoformat(article["published"])
    effective = datetime(year, month, day, hour, minute, tzinfo=published.tzinfo)
    if not published.tzinfo or effective.date() != published.date():
        raise ValueError("Thông cáo Petrolimex không khớp ngày công bố và ngày hiệu lực")
    return effective


def load(article, effective, cutoff, read_source):
    if effective > cutoff:
        raise ValueError("Chưa đến giờ hiệu lực của bảng giá Petrolimex")
    raw, receipt = read_source(request_url())
    body = json.loads(raw)
    items = body.get("Objects") if isinstance(body, dict) else None
    paging = body.get("Pagination") if isinstance(body, dict) else None
    if not isinstance(items, list) or not 1 <= len(items) <= 20 or not isinstance(paging, dict):
        raise ValueError("JSON bảng giá Petrolimex thiếu danh sách công khai")
    if paging.get("TotalRecords") != len(items) or paging.get("TotalPages") != 1:
        raise ValueError("JSON bảng giá Petrolimex chỉ trả một phần danh sách")

    entries, products = [], set()
    for item in items:
        if not isinstance(item, dict) or any(item.get(key) != value for key, value in FILTERS.items()):
            raise ValueError("Bảng giá chứa dòng ngoài danh mục bán lẻ đã công bố")
        label = item.get("Title")
        if not isinstance(label, str) or not label or len(label) > 100:
            raise ValueError("Dòng giá thiếu tên mặt hàng")
        if not label.casefold().startswith(("xăng ", "do ", "dầu hỏa ", "điêzen ")):
            raise ValueError("Chưa xác minh đơn vị bán của " + label)
        product = PRODUCT_NAMES.get(label, label)
        if product in products:
            raise ValueError("Trùng mặt hàng trong bảng giá Petrolimex")
        modified = item.get("LastModified")
        if not isinstance(modified, str):
            raise ValueError("Dòng giá thiếu giờ cập nhật")
        stamp = datetime.fromisoformat(modified.replace("Z", "+00:00"))
        if not stamp.tzinfo or stamp > cutoff or stamp.astimezone(effective.tzinfo).date() != effective.date():
            raise ValueError("Ngày cập nhật giá không khớp kỳ hiệu lực đang phân tích")
        zone_1, zone_2 = item.get("Zone1Price"), item.get("Zone2Price")
        if type(zone_1) is not int or type(zone_2) is not int or not 0 < zone_1 <= zone_2:
            raise ValueError("Giá bán hoặc thứ tự vùng không hợp lệ")
        order = item.get("DIsplayOrder", item.get("OrderIndex"))
        if type(order) is not int:
            raise ValueError("Dòng giá thiếu thứ tự hiển thị")
        products.add(product)
        entries.append((order, {
            "product": product,
            "sale_basis": "Bán lẻ",
            "unit": "VND/lít",
            "zone_1": zone_1,
            "zone_2": zone_2,
            "source_updated_at": stamp.astimezone(effective.tzinfo).isoformat(),
        }))
    entries.sort(key=lambda pair: pair[0])
    revisions = [datetime.fromisoformat(entry["source_updated_at"]) for _, entry in entries]
    return {
        "status": "published_retail_feed",
        "title": "Biểu giá bán lẻ Petrolimex theo vùng",
        "published": article["published"],
        "effective_from": effective.isoformat(),
        "source_updated_at": max(revisions).isoformat(),
        "source": CUSTOMER_TABLE,
        "source_sha256": receipt["sha256"],
        "source_retrieved_at": receipt["retrieved_at"],
        "article_url": article["url"],
        "reference": "Bảng giá khách hàng Petrolimex",
        "reference_url": article["url"],
        "reference_label": "Thông cáo giờ hiệu lực",
        "columns": dict(PRICE_COLUMNS),
        "rows": [item for _, item in entries],
        "scope": "Bảng giá bán lẻ công khai tại hai vùng, gắn với giờ hiệu lực của thông cáo cùng ngày. Nguồn JSON chỉ hiển thị giá hiện hành.",
    }, receipt


def add_to_notice(article, table):
    facts = article.setdefault("operating_facts", {})
    original = facts.get("fuel_price_schedule")
    if original:
        def prices(rows):
            return {
                row["product"]: (row["zone_1"], row["zone_2"])
                for row in rows if row["sale_basis"] == "Bán lẻ"
            }

        notice_prices, feed_prices = prices(original["rows"]), prices(table["rows"])
        if notice_prices != feed_prices:
            original["retail_source_conflict"] = {
                **{key: table[key] for key in ("source", "source_sha256", "source_updated_at", "source_retrieved_at")},
                "notice_only_products": sorted(notice_prices.keys() - feed_prices.keys()),
                "feed_only_products": sorted(feed_prices.keys() - notice_prices.keys()),
                "products_with_different_prices": sorted(
                    product for product in notice_prices.keys() & feed_prices.keys()
                    if notice_prices[product] != feed_prices[product]
                ),
            }
            raise ValueError("Bảng giá JSON lệch ảnh thông cáo cùng kỳ")
        original["retail_corroboration"] = {
            key: table[key] for key in ("source", "source_sha256", "source_updated_at", "source_retrieved_at")
        } | {"retail_rows_matched": len(table["rows"])}
    else:
        facts["fuel_price_schedule"] = table
