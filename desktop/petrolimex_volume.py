"""Read dated Petrolimex throughput tables from the issuer's image attachments."""

from __future__ import annotations

import csv
import io
import re
import shutil
import struct
import subprocess
import tempfile
import unicodedata
from datetime import datetime
from pathlib import Path

import numpy as np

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
AMOUNT = re.compile(r"(?:0|[1-9]\d{0,2}(?:\.\d{3})*)")


def ascii_label(text):
    value = unicodedata.normalize("NFKD", text.casefold().replace("đ", "d"))
    return "".join(c for c in value if not unicodedata.combining(c))


def command(args, *, data=None):
    try:
        result = subprocess.run(args, input=data, capture_output=True, check=True, timeout=12)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Không chạy được bộ đọc chữ trên ảnh Petrolimex") from exc
    return result.stdout


def bitmap(raw):
    if raw[:2] != b"BM" or len(raw) < 54:
        raise ValueError("Ảnh bảng không có định dạng bitmap dự kiến")
    offset, dib, width, height, planes, depth, compression = struct.unpack_from("<IIiiHHI", raw, 10)
    rows = abs(height)
    stride = (width * 3 + 3) & ~3
    if (
        dib < 40 or offset < 54 or not 500 <= width <= 3200 or not 500 <= rows <= 3200
        or planes != 1 or depth != 24 or compression or len(raw) != offset + stride * rows
    ):
        raise ValueError("Kích thước hoặc định dạng ảnh bảng không được hỗ trợ")
    pixels = np.frombuffer(raw, dtype=np.uint8, offset=offset).reshape(rows, stride)
    gray = pixels[:, :width * 3].reshape(rows, width, 3).mean(axis=2).astype(np.uint8)
    return gray if height < 0 else gray[::-1]


def centers(mask):
    indexes = np.flatnonzero(mask)
    runs = np.split(indexes, np.flatnonzero(np.diff(indexes) > 1) + 1)
    return [int((run[0] + run[-1]) / 2) for run in runs if len(run)]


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


def tsv_words(data, shape):
    entries = csv.DictReader(io.StringIO(data.decode("utf-8")), delimiter="\t")
    first = next(entries, None)
    if not first or (int(first["height"]), int(first["width"])) != shape:
        raise ValueError("Hệ tọa độ OCR không khớp kích thước bảng")
    return [
        (
            int(row["left"]), int(row["top"]),
            int(row["left"]) + int(row["width"]), int(row["top"]) + int(row["height"]),
            row["text"],
        )
        for row in entries if row["level"] == "5" and row["text"].strip()
    ]


def in_box(words, left, top, right, bottom):
    selected = [
        t for x, y, r, b, t in words
        if left < (x + r) / 2 < right and top < (y + b) / 2 < bottom
    ]
    return " ".join(selected)


def read_cell(pixels, full_page, engine):
    ys, xs = np.nonzero(pixels < 115)
    if not len(xs):
        raise ValueError("Ô bảng trống, chưa xác minh được dấu gạch")
    crop = pixels[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    height, width = crop.shape
    if height <= 6 and width >= 2 * height and not full_page.strip("-–— "):
        return None
    pad = np.pad(crop, 12, constant_values=255)
    pgm = f"P5\n{pad.shape[1]} {pad.shape[0]}\n255\n".encode() + pad.tobytes()
    args = [engine, "stdin", "stdout", "-l", "eng", "-c", "tessedit_char_whitelist=0123456789."]
    reading = command([*args, "--psm", "7"], data=pgm).decode().strip()
    if not AMOUNT.fullmatch(reading):
        raise ValueError("Định dạng số trong ô bảng chưa xác minh")
    if reading != full_page:
        second = command([*args, "--psm", "8"], data=pgm).decode().strip()
        if reading != second or (AMOUNT.fullmatch(full_page) and full_page != second):
            raise ValueError("Các chế độ đọc ảnh mâu thuẫn tại một ô bảng")
    return int(reading.replace(".", ""))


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
    engine = shutil.which("tesseract", path="/opt/homebrew/bin:/usr/local/bin:/usr/bin")
    if not engine:
        raise ValueError("Chưa có Tesseract để đối chiếu ảnh Petrolimex")
    if raw.startswith(b"\xff\xd8\xff"):
        suffix = ".jpg"
    elif raw.startswith(b"\x89PNG\r\n\x1a\n"):
        suffix = ".png"
    else:
        raise ValueError("Ảnh bảng chưa có định dạng JPEG hoặc PNG")
    with tempfile.TemporaryDirectory(prefix="ta-plx-volume-") as folder:
        image = Path(folder) / ("table" + suffix)
        bmp = Path(folder) / "table.bmp"
        image.write_bytes(raw)
        size_info = command(["/usr/bin/sips", "-g", "pixelWidth", "-g", "pixelHeight", str(image)]).decode()
        sizes = re.findall(r"pixel(?:Width|Height): (\d+)", size_info)
        if len(sizes) != 2 or not all(500 <= int(size) <= 3200 for size in sizes):
            raise ValueError("Kích thước ảnh gốc của bảng vượt phạm vi hỗ trợ")
        command(["/usr/bin/sips", "-s", "format", "bmp", str(image), "--out", str(bmp)])
        gray = bitmap(bmp.read_bytes())
        words = tsv_words(
            command([engine, str(image), "stdout", "-l", "eng", "--psm", "11", "tsv"]),
            gray.shape,
        )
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
