"""Transcriptions bound to exact Petrolimex article dates and attachment bytes."""

import requests

FILE_ROOT = "https://files.petrolimex.com.vn/jpgs/6783dc1271ff449e95b74a9520964169/"
NEWS_ROOT = "https://www.petrolimex.com.vn/ndi/"
PRICE_ARTICLE = NEWS_ROOT + (
    "thong-cao-bao-chi/petrolimex-dieu-chinh-gia-xang-dau-tu-15-gio-00-phut-ngay-26-11-2026.html"
)
VOLUME_ARTICLE = NEWS_ROOT + (
    "minh-bach-xang-dau/bao-cao-san-luong-nhap-xuat-giai-doan-21-09-2026-den-20-10-2026-1796113019-1875506339.html"
)

PRICE_COLUMNS = {
    "product": "Mặt hàng", "sale_basis": "Loại giá", "unit": "Đơn vị",
    "zone_1": "Vùng 1", "zone_2": "Vùng 2",
}


RATE_COLUMNS = {
    "product": "Mặt hàng", "unit": "Đơn vị", "levy_previous": "Trích cũ",
    "levy_new": "Trích mới", "disbursement_previous": "Chi cũ", "disbursement_new": "Chi mới",
}


# Transcribed from each publisher image. Its SHA-256 pins the verified edition.
EDITIONS = {
    PRICE_ARTICLE: (
        {
            "key": "fuel_price_schedule",
            "published": "2026-11-26T15:00:00+07:00",
            "effective_from": "2026-11-26T15:00:00+07:00",
            "url": FILE_ROOT + "6a149adc59b84aedb43184b04fdb1b72/2026-11-26_14-42-19.jpg",
            "sha256": "3618058dfea09e44954876ce59ab82b568e8bfc78f3e6c0ba3828255d2c97579",
            "reference": "1093/PLX-QĐ-TGĐ",
            "title": "Biểu giá Petrolimex theo vùng",
            "columns": PRICE_COLUMNS,
            "rows": (
                ("Xăng E10 RON 95 Mức 5", "Bán lẻ", "VND/lít", 21050, 21470),
                ("Xăng E10 RON 95 Mức 3", "Bán lẻ", "VND/lít", 19050, 19430),
                ("Xăng E5 RON 92 Mức 2", "Bán lẻ", "VND/lít", 18390, 18750),
                ("Điêzen 0,001S Mức 5", "Bán lẻ", "VND/lít", 27060, 27600),
                ("Điêzen 0,05S Mức 2", "Bán lẻ", "VND/lít", 24960, 25450),
                ("Dầu hỏa 2 - K", "Bán lẻ", "VND/lít", 24290, 24770),
                ("Dầu Mazut 3,5S", "Bán buôn", "VND/kg", 17570, 17920),
                ("Dầu Mazut 180 0,5S", "Bán buôn", "VND/kg", 23570, 24040),
            ),
            "scope": "Biểu giá công bố cho hệ thống phân phối Petrolimex tại kỳ điều chỉnh. Hai dòng mazut là giá bán buôn.",
        },
        {
            "key": "fuel_stabilization_unit_rates",
            "published": "2026-11-26T15:00:00+07:00",
            "effective_from": "2026-11-26T15:00:00+07:00",
            "url": FILE_ROOT + "fdb9c2c7f8994c3d898e4b57d108d398/2026-11-26_14-40-22.jpg",
            "sha256": "e2f5119f4dfb06c612415e86e5a1c16e9e35f44677497e84253dd4a8f06342e4",
            "reference": "10094/BCT-TTTN",
            "reference_url": "https://moit.gov.vn/van-ban-phap-luat/thong-bao-dieu-hanh-gia-xang-dau-ngay-26-11-2026.html",
            "title": "Mức trích và chi Quỹ Bình ổn theo đơn vị",
            "columns": RATE_COLUMNS,
            "rows": (
                ("Xăng E5 và E10", "VND/lít", 200, 1400, 0, 0),
                ("Điêzen 0,05 S-II", "VND/lít", 0, 500, 0, 0),
                ("Điêzen 0,001 S-V", "VND/lít", 0, 500, 0, 0),
                ("Mazut", "VND/kg", 800, 1000, 0, 0),
            ),
            "scope": "Mức trích và chi theo đơn vị sản phẩm do Petrolimex đăng lại từ văn bản điều hành.",
        },
    ),
    VOLUME_ARTICLE: (
        {
            "key": "fuel_supply_and_domestic_sales",
            "published": "2026-11-30T15:17:00+07:00",
            "period_start": "2026-10-21",
            "period_end": "2026-11-20",
            "url": FILE_ROOT + "37590319243f4a419f24163977e4fc41/BC%20BCT%20DINH%20KY%20thang%2011.2026-%20BTC_Approved_Page_1.jpg",
            "sha256": "38f5acc39d42a1612c3b4a026c597a3f48c4ba440b9e8b513643809e092fc3d9",
            "reference": "3014/PLX-KD",
            "title": "Sản lượng nhập và xuất bán nội địa",
            "columns": {
                "product": "Mặt hàng", "unit": "Đơn vị", "total_received": "Tổng nhập",
                "domestic_received": "Nhập trong nước", "imported": "Nhập khẩu",
                "domestic_sales": "Xuất bán nội địa",
            },
            "rows": (
                ("Xăng", "m³", 462515, 250998, 211517, 481171),
                ("Điêzen", "m³", 714510, 319765, 394745, 590771),
                ("E100", "m³", 16883, None, 16883, 3530),
                ("Dầu hỏa", "m³", 402, 402, None, 402),
                ("Mazut", "tấn", 26040, None, 26040, 18475),
            ),
            "scope": "Số liệu nhanh của Petrolimex. Dấu gạch trong bảng gốc được giữ nguyên. Kỳ lấy từ văn bản ký, vì phần tên URL vẫn ghi kỳ cũ.",
        },
    ),
}


def enrich(article, read_source):
    """Verify matching image bytes before attaching the known data edition."""
    attachments = article["table_images"]
    facts, sources, warnings = {}, [], []
    editions = EDITIONS.get(article["url"], ())
    known_urls = {edition["url"] for edition in editions}
    for edition in editions:
        url = edition["url"]
        if article["published"] != edition["published"] or url not in attachments:
            warnings.append(edition["key"] + ": thông tin ngày hoặc đường dẫn bảng gốc đã thay đổi")
            continue
        try:
            raw, receipt = read_source(url)
            if not raw.startswith(b"\xff\xd8\xff") or receipt["sha256"] != edition["sha256"]:
                raise ValueError("Phiên bản ảnh khác bản đã đối chiếu")
        except (requests.RequestException, ValueError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            warnings.append(edition["key"] + ": " + reason)
            continue
        rows = [dict(zip(edition["columns"], row, strict=True)) for row in edition["rows"]]
        facts[edition["key"]] = {
            **{key: value for key, value in edition.items() if key not in ("key", "url", "sha256", "rows")},
            "source": url,
            "article_url": article["url"],
            "source_sha256": receipt["sha256"],
            "status": "verified_source_image",
            "rows": rows,
        }
        sources.append(receipt)
    if any(url not in known_urls for url in attachments):
        warnings.append("Petrolimex: có ảnh bảng chưa được đối chiếu số liệu")
    return facts, sources, warnings


def report_tables(article):
    """Render verified tables with original units and clickable source images."""
    blocks = []
    for table in article.get("operating_facts", {}).values():
        if table.get("status") not in (
            "verified_source_image", "published_retail_feed", "official_regulatory_release", "validated_table_ocr",
        ):
            continue
        heading = "#### " + table["title"]
        date_info = (
            f"Kỳ {table['period_start']} đến {table['period_end']}."
            if table.get("period_start")
            else f"Hiệu lực từ {table['effective_from']}."
        )
        refs = "[" + table["reference"] + "](" + table["source"] + ")"
        if reference := table.get("reference_url"):
            label = table.get("reference_label", "Văn bản điều hành")
            refs += f" · [{label}]({reference})"
        if corroboration := table.get("retail_corroboration"):
            refs += f" · [Đối chiếu bảng bán lẻ]({corroboration['source']})"
        if conflict := table.get("retail_source_conflict"):
            refs += f" · [Bảng JSON có chênh lệch]({conflict['source']})"
            for key, label in (
                ("notice_only_products", "Chỉ có trong ảnh thông cáo"),
                ("feed_only_products", "Chỉ có trong bảng JSON"),
                ("products_with_different_prices", "Khác giá giữa hai nguồn"),
            ):
                if values := conflict[key]:
                    date_info += f" {label} gồm {', '.join(values)}."
        if regulator := table.get("regulator_corroboration"):
            refs += f" · [Đối chiếu Bộ Công Thương]({regulator['source']})"
            if prior := regulator.get("reference_url"):
                refs += f" · [Công bố kỳ trước]({prior})"
        columns = table["columns"]
        deltas = [
            f"{r['product']} {r['receipt_components_difference']:+d} {r['unit']}"
            for r in table["rows"] if r.get("receipt_components_difference")
        ]
        if deltas:
            date_info += " Chênh giữa tổng nhập và hai cột thành phần theo số công bố: " + ", ".join(deltas) + "."
        rows = ["| " + " | ".join(columns.values()) + " |", "|" + "---|" * len(columns)]
        for row in table["rows"]:
            cells = []
            for key in columns:
                value = row[key]
                cells.append(format(value, ",").replace(",", ".") if type(value) is int else value or "—")
            rows.append("| " + " | ".join(cells) + " |")
        blocks.append(
            "\n\n".join((heading, date_info + " " + table["scope"] + " " + refs, "\n".join(rows)))
        )
    return "\n\n".join(blocks)
