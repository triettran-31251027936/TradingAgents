"""Read dated Petrolimex regional price bulletins, including wholesale mazut."""

from __future__ import annotations

import re

import numpy as np

from desktop.image_table_ocr import ascii_label, centers, decode_image, in_box, read_cell
from desktop.petrolimex_retail import effective_at
from desktop.petrolimex_tables import PRICE_COLUMNS

KEY = "fuel_price_schedule"
STATUS = "validated_table_ocr"
# The products are identified by their grade, not by their position in the table.
PRODUCTS = (
    (r"x[a&]ng e10 ron 95 m[a-z]+ 5", "Xăng E10 RON 95 Mức 5"),
    (r"x[a&]ng e10 ron 95 m[a-z]+ 3", "Xăng E10 RON 95 Mức 3"),
    (r"x[a&]ng e[5s] ron 92 m[a-z]+ 2", "Xăng E5 RON 92 Mức 2"),
    (r"x[a&]ng e10 ron 92 m[a-z]+ 2", "Xăng E10 RON 92 Mức 2"),
    (r"diezen 0,001s m[a-z]+ 5", "Điêzen 0,001S Mức 5"),
    (r"diezen 0,05s m[a-z]+ 2", "Điêzen 0,05S Mức 2"),
    (r"dau h[oe]a 2\s*-\s*k", "Dầu hỏa 2 - K"),
    (r"dau mazut 3,5s", "Dầu Mazut 3,5S"),
    (r"dau mazut 180 0,5s", "Dầu Mazut 180 0,5S"),
)
RON_92 = {"Xăng E5 RON 92 Mức 2", "Xăng E10 RON 92 Mức 2"}
WHOLESALE_NOTE = re.compile(r"dau mazut ghi tren la gi[aed] ban bu[oaed]n", re.I)


def grid(gray):
    height, width = gray.shape
    ink = gray < 110
    all_rows = centers(ink.sum(axis=1) > width * 0.85)
    if len(all_rows) not in (10, 11):
        raise ValueError("Bố cục hàng biểu giá Petrolimex chưa xác minh")
    rows = all_rows[:10]
    gaps = np.diff(rows[1:])
    if min(gaps) < 12 or max(gaps) > 1.30 * min(gaps):
        raise ValueError("Biểu giá không có tám hàng mặt hàng liên tiếp")
    columns = centers(ink[rows[0]: rows[-1], :].sum(axis=0) > (rows[-1] - rows[0]) * 0.80)
    if len(columns) != 5 or min(np.diff(columns)) < width * 0.1 or rows[-1] >= height:
        raise ValueError("Không xác minh được các cột biểu giá theo vùng")
    return columns, rows


def price_rows(gray, words, engine, grid_lines):
    x, y = grid_lines
    header = [
        ascii_label(in_box(words, left, y[0], right, y[1]))
        for left, right in zip(x[:-1], x[1:], strict=True)
    ]
    if header[0] != "mat hang" or not header[1].startswith("don vi tinh") or header[2:] != ["vung 1", "vung 2"]:
        raise ValueError("Tiêu đề hai vùng và cột đơn vị không khớp biểu giá")
    note = ascii_label(in_box(words, x[0], y[-1], x[-1], gray.shape[0]))
    if not WHOLESALE_NOTE.search(note):
        raise ValueError("Chưa xác minh ghi chú bán buôn mazut trong ảnh")

    rows = []
    for top, bottom in zip(y[1:-1], y[2:], strict=True):
        product = ascii_label(in_box(words, x[0], top, x[1], bottom))
        expected = next((name for pattern, name in PRODUCTS if re.fullmatch(pattern, product)), None)
        if not expected:
            raise ValueError(f"Mặt hàng chưa xác minh được trong biểu giá: {product}")
        wholesale = expected.startswith("Dầu Mazut")
        unit = ascii_label(in_box(words, x[1], top, x[2], bottom))
        expected_unit = r"d(?:o|e|6|eo)ng/kg" if wholesale else r"d(?:o|e|6|eo)ng(?:/|i)lit"
        if not re.fullmatch(expected_unit, unit):
            raise ValueError(f"Đơn vị giá chưa xác minh: {expected}")
        region = [
            read_cell(
                gray[top + 3:bottom - 3, left + 3:right - 3],
                in_box(words, left, top, right, bottom),
                engine,
            )
            for left, right in zip(x[2:-1], x[3:], strict=True)
        ]
        zone_1, zone_2 = region
        if zone_1 is None or zone_2 is None or not 0 < zone_1 <= zone_2:
            raise ValueError(f"Không xác minh được giá có thứ tự vùng: {expected}")
        rows.append(dict(zip(PRICE_COLUMNS, (
            expected, "Bán buôn" if wholesale else "Bán lẻ",
            "VND/kg" if wholesale else "VND/lít", zone_1, zone_2,
        ), strict=True)))
    seen = {row["product"] for row in rows}
    if len(seen & RON_92) != 1 or seen - RON_92 != {name for _, name in PRODUCTS} - RON_92:
        raise ValueError("Biểu giá OCR bị lặp hoặc thiếu mặt hàng")
    return rows


def observe(raw, article, image_url, receipt, cutoff, *, decoded=None):
    effective = effective_at(article)
    if effective is None or effective > cutoff:
        raise ValueError("Chưa xác minh kỳ điều chỉnh giá trong thông cáo Petrolimex")
    gray, words, engine = decoded if decoded is not None else decode_image(raw, minimum_size=(350, 150))
    rows = price_rows(gray, words, engine, grid(gray))
    return {
        "status": STATUS,
        "title": "Biểu giá Petrolimex theo vùng",
        "columns": dict(PRICE_COLUMNS),
        "rows": rows,
        "published": article["published"],
        "effective_from": effective.isoformat(),
        "source": image_url,
        "source_sha256": receipt["sha256"],
        "article_url": article["url"],
        "reference": "Ảnh biểu giá Petrolimex",
        "reference_url": article["url"],
        "reference_label": "Thông cáo giờ hiệu lực",
        "scope": "Số liệu đọc từ ảnh thông cáo chính thức theo vùng. Hai dòng mazut là giá bán buôn, tính bằng đồng/kg.",
    }
