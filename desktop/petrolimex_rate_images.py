"""Read Petrolimex's dated stabilization levy and disbursement tables."""

import re

import numpy as np

from desktop.fuel_regulation import TABLE_KEY
from desktop.image_table_ocr import ascii_label, centers, command, decode_image, in_box, read_cell
from desktop.petrolimex_retail import effective_at
from desktop.petrolimex_tables import RATE_COLUMNS

PRODUCTS = {
    "xang e5 va e10": ("Xăng E5 và E10", "VND/lít"),
    "diezen 0,05s-ii": ("Điêzen 0,05 S-II", "VND/lít"),
    "diezen 0,001s-v": ("Điêzen 0,001 S-V", "VND/lít"),
    "mazut": ("Mazut", "VND/kg"),
}


def grid(gray):
    _, width = gray.shape
    ink = gray < 110
    boundaries = centers(ink.sum(axis=1) > width * 0.85)
    if len(boundaries) < 3:
        raise ValueError("Thiếu đường ngang trong bảng mức Quỹ Bình ổn")
    header_end, bottom = boundaries[1], boundaries[-1]
    x = centers(ink[header_end:bottom, :].sum(axis=0) > (bottom - header_end) * 0.80)
    if len(x) != 7 or min(np.diff(x)) < width * 0.08:
        raise ValueError("Bố cục cột nhóm mặt hàng Quỹ Bình ổn chưa xác minh")
    # Trích and Chi span two rows. Find the full grid over the numeric columns.
    numeric = ink[:, x[2]:x[-1]]
    y = centers(numeric.sum(axis=1) > numeric.shape[1] * 0.85)
    if len(y) not in (6, 7) or min(np.diff(y)) < 12:
        raise ValueError("Bố cục hàng bảng trích và chi Quỹ Bình ổn chưa xác minh")
    return x, y


def unit_text(pixels, engine):
    row, col = np.nonzero(pixels < 90)
    if not len(row):
        return ""
    crop = pixels[row.min():row.max() + 1, col.min():col.max() + 1]
    zoom = np.pad(crop.repeat(3, axis=0).repeat(3, axis=1), 18, constant_values=255)
    pgm = f"P5\n{zoom.shape[1]} {zoom.shape[0]}\n255\n".encode() + zoom.tobytes()
    wording = command([engine, "stdin", "stdout", "-l", "eng", "--psm", "7"], data=pgm).decode().strip()
    return ascii_label(wording).removeprefix("(").removesuffix(")").replace(" ", "")


def rate_rows(gray, words, engine, grid_lines):
    x, y = grid_lines
    if not ascii_label(in_box(words, x[0], y[0], x[2], y[1])).startswith("mat hang"):
        raise ValueError("Thiếu tiêu đề mặt hàng trong bảng mức quỹ")
    levy = ascii_label(in_box(words, x[0], y[1], x[1], y[3]))
    usage = ascii_label(in_box(words, x[0], y[-3], x[1], y[-1]))
    if levy != "trich" or not re.fullmatch(r"chi s[uw] dung", usage):
        raise ValueError("Thiếu nhóm trích hoặc chi trong bảng mức quỹ")
    bands = ((y[1], y[2]), (y[2], y[3]), (y[-3], y[-2]), (y[-2], y[-1]))
    for (top, bottom), old_or_new in zip(bands, (r"c(?:u|ai)", r"m(?:oi|ei)") * 2, strict=True):
        if not re.fullmatch(rf"m[a-z]+c {old_or_new}", ascii_label(in_box(words, x[1], top, x[2], bottom))):
            raise ValueError("Không xác minh nhãn mức cũ và mức mới của Quỹ Bình ổn")
    split = y[0] + int((y[1] - y[0]) * 0.54)
    rows = []
    for left, right in zip(x[2:-1], x[3:], strict=True):
        label = ascii_label(in_box(words, left, y[0], right, split))
        label = re.sub(r"\s*-\s*", "-", label)
        if label not in PRODUCTS:
            raise ValueError("Mặt hàng trong bảng mức quỹ chưa xác minh")
        product, unit = PRODUCTS[label]
        printed_unit = unit_text(gray[split:y[1] - 3, left + 4:right - 4], engine)
        expected_unit = r"d/kg" if unit == "VND/kg" else r"d/[l1!)]"
        if not re.fullmatch(expected_unit, printed_unit):
            raise ValueError(f"Đơn vị mức Quỹ Bình ổn chưa xác minh: {product}")
        rates = [
            read_cell(gray[top + 3:bottom - 3, left + 3:right - 3], in_box(words, left, top, right, bottom), engine)
            for top, bottom in bands
        ]
        if any(rate is None for rate in rates):
            raise ValueError("Ô mức quỹ có dấu gạch, chưa xác minh được đủ bốn mức")
        rows.append(dict(zip(RATE_COLUMNS, (product, unit, *rates), strict=True)))
    if {row["product"] for row in rows} != {definition[0] for definition in PRODUCTS.values()}:
        raise ValueError("Bảng mức quỹ bị lặp hoặc thiếu nhóm mặt hàng")
    return rows


def observe(raw, article, image_url, receipt, cutoff, *, decoded=None):
    effective = effective_at(article)
    if not article.get("regulation_reference") or effective is None or effective > cutoff:
        raise ValueError("Chưa xác minh văn bản được dẫn và giờ hiệu lực mức Quỹ Bình ổn")
    gray, words, engine = decoded if decoded is not None else decode_image(raw, minimum_size=(350, 150))
    return {
        "status": "validated_table_ocr",
        "title": "Mức trích và chi Quỹ Bình ổn theo đơn vị",
        "columns": dict(RATE_COLUMNS),
        "rows": rate_rows(gray, words, engine, grid(gray)),
        "published": article["published"],
        "effective_from": effective.isoformat(),
        "source": image_url,
        "source_sha256": receipt["sha256"],
        "article_url": article["url"],
        "reference": f"Ảnh Petrolimex dẫn Công văn {article['regulation_reference']}",
        "reference_url": article["url"],
        "reference_label": "Thông cáo giờ hiệu lực",
        "scope": "Mức trích và chi trên mỗi đơn vị sản phẩm, đọc từ ảnh Petrolimex. Cột cũ và mới giữ nguyên kỳ và đơn vị như công bố.",
    }
