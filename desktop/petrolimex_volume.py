"""Read dated Petrolimex throughput tables from the issuer's image attachments."""

from __future__ import annotations

import re
from datetime import datetime

import numpy as np

from desktop.image_table_ocr import ascii_label, centers, decode_image, in_box, read_cell

KEY = "fuel_supply_and_domestic_sales"
STATUS = "validated_table_ocr"
COLUMNS = {
    "product": "Mặt hàng", "unit": "Đơn vị", "total_received": "Tổng nhập",
    "domestic_received": "Nhập trong nước", "imported": "Nhập khẩu",
    "domestic_sales": "Xuất bán nội địa",
}
PRODUCTS = {"xang": "Xăng", "diezen": "Điêzen", "e100": "E100", "dau hoa": "Dầu hỏa", "mazut": "Mazut"}
STANDARD = ("Xăng", "Điêzen", "Dầu hỏa", "Mazut")
BIOFUEL = ("Xăng", "Điêzen", "E100", "Dầu hỏa", "Mazut")
HEADING = re.compile(
    r"Báo cáo sản lượng Nhập\s*[-–]\s*Xuất giai đoạn (\d{1,2}\.\d{1,2}\.\d{4})"
    r" đến (\d{1,2}\.\d{1,2}\.\d{4})", re.I,
)


def grid(gray):
    height, width = gray.shape
    ink = gray < 100
    horizontal = ink.sum(axis=1) > width * 0.62
    horizontal[: int(height * 0.30)] = False
    horizontal[int(height * 0.80) :] = False
    y = centers(horizontal)
    if len(y) not in (6, 7):
        raise ValueError("Chưa nhận diện được số dòng của bảng Petrolimex")
    x = centers(ink[y[0]: y[-1] + 1, :].sum(axis=0) > (y[-1] - y[0]) * 0.68)
    if len(x) != 7 or min(np.diff(x)) < width * 0.028 or min(np.diff(y[1:])) < height * 0.027:
        raise ValueError("Chưa nhận diện được đường viền cột và hàng")
    return x, y


def parse_rows(gray, words, engine, grid_lines):
    x, y = grid_lines
    header = [
        ascii_label(in_box(words, left, y[0], right, y[1]))
        for left, right in zip(x[:-1], x[1:], strict=True)
    ]
    if not (
        "mat hang" in header[1] and "tong" in header[2]
        and re.search(r"trong (?:nuoc|nude)", header[3])
        and "nhap khau" in header[4] and "xuat ban noi dia" in header[5]
    ):
        raise ValueError("Tiêu đề cột nhập–xuất không khớp bảng Petrolimex")
    rows = []
    for top, bottom in zip(y[1:-1], y[2:], strict=True):
        label = ascii_label(in_box(words, x[1], top, x[2], bottom))
        product = PRODUCTS.get(label)
        if not product:
            raise ValueError(f"Chưa xác minh được mặt hàng trong ảnh: {label}")
        numbers = [
            read_cell(
                gray[top + 5:bottom - 5, left + 5:right - 5],
                in_box(words, left, top, right, bottom),
                engine,
            )
            for left, right in zip(x[2:-1], x[3:], strict=True)
        ]
        total, domestic, imported, sales = numbers
        delta = total - ((domestic or 0) + (imported or 0)) if total is not None else None
        if (
            total is None and (domestic is not None or imported is not None)
            or total is not None and domestic is None and imported is None
            or delta is not None and abs(delta) > 1
        ):
            raise ValueError(f"Tổng nhập không đối chiếu được với hai cột thành phần: {product}")
        row = dict(zip(COLUMNS, (product, "tấn" if product == "Mazut" else "m³", *numbers), strict=True))
        if delta:
            row["receipt_components_difference"] = delta
        rows.append(row)
    if tuple(r["product"] for r in rows) not in (STANDARD, BIOFUEL):
        raise ValueError("Thứ tự mặt hàng hoặc độ bao phủ bảng chưa xác minh")
    return rows


def observe(raw, article, image_url, receipt):
    title = HEADING.fullmatch(article["headline"])
    if not title:
        raise ValueError("Thiếu kỳ báo cáo trong tiêu đề Petrolimex")
    start, end = (datetime.strptime(day, "%d.%m.%Y").date() for day in title.groups())
    published = datetime.fromisoformat(article["published"])
    if not start < end <= published.date():
        raise ValueError("Kỳ nhập–xuất không khớp ngày đăng công bố")
    gray, words, engine = decode_image(raw, minimum_size=(500, 500))
    lines = grid(gray)
    upper = in_box(words, 0, 0, gray.shape[1], lines[1][0])
    date_pair = [
        datetime.strptime(item, "%d/%m/%Y").date()
        for item in re.findall(r"\b\d{1,2}/\d{1,2}/\d{4}\b", upper)
    ]
    refs = re.findall(r"\b\d{1,6}/PLX-KD\b", upper)
    if date_pair[-2:] != [start, end] or len(set(refs)) != 1 or not re.search(
        r"m3/t[ae]n\s*[—–-]\s*FO\b", ascii_label(upper), re.I,
    ):
        raise ValueError("Ảnh không xác nhận cùng kỳ, số văn bản hoặc đơn vị của bảng")
    rows = parse_rows(gray, words, engine, lines)

    return {
        "status": STATUS,
        "title": "Sản lượng nhập và xuất bán nội địa",
        "columns": COLUMNS,
        "rows": rows,
        "published": article["published"],
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "source": image_url,
        "source_sha256": receipt["sha256"],
        "article_url": article["url"],
        "reference": refs[0],
        "scope": "Số liệu nhanh của Petrolimex đọc từ bảng ảnh, có đối chiếu kỳ, đơn vị, ô số và tổng nhập. Dấu gạch theo nguồn.",
    }
