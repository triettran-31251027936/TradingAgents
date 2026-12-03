"""Local OCR helpers for grid-validated issuer tables."""

from __future__ import annotations

import csv
import io
import re
import shutil
import struct
import subprocess
import tempfile
import unicodedata
from pathlib import Path

import numpy as np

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
    channels = depth // 8
    rows = abs(height)
    stride = (width * channels + 3) & ~3
    if (
        dib < 40 or offset < 54 or not 350 <= width <= 3200 or not 150 <= rows <= 3200
        or planes != 1 or (depth, compression) not in ((24, 0), (32, 3))
        or len(raw) != offset + stride * rows
    ):
        raise ValueError("Kích thước hoặc định dạng ảnh bảng không được hỗ trợ")
    pixels = np.frombuffer(raw, dtype=np.uint8, offset=offset).reshape(rows, stride)
    colors = pixels[:, :width * channels].reshape(rows, width, channels)
    gray = colors[:, :, :3].mean(axis=2)
    if channels == 4:
        if offset < 70 or struct.unpack_from("<IIII", raw, 54) != (0xFF0000, 0xFF00, 0xFF, 0xFF000000):
            raise ValueError("Bản đồ màu của ảnh bảng chưa được hỗ trợ")
        alpha = colors[:, :, 3] / 255
        gray = gray * alpha + 255 * (1 - alpha)
    gray = gray.astype(np.uint8)
    return gray if height < 0 else gray[::-1]


def centers(mask):
    indexes = np.flatnonzero(mask)
    runs = np.split(indexes, np.flatnonzero(np.diff(indexes) > 1) + 1)
    return [int((run[0] + run[-1]) / 2) for run in runs if len(run)]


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


def decode_image(raw, *, minimum_size):
    engine = shutil.which("tesseract", path="/opt/homebrew/bin:/usr/local/bin:/usr/bin")
    if not engine:
        raise ValueError("Chưa có Tesseract để đối chiếu ảnh Petrolimex")
    if raw.startswith(b"\xff\xd8\xff"):
        suffix = ".jpg"
    elif raw.startswith(b"\x89PNG\r\n\x1a\n"):
        suffix = ".png"
    else:
        raise ValueError("Ảnh bảng chưa có định dạng JPEG hoặc PNG")
    with tempfile.TemporaryDirectory(prefix="ta-issuer-ocr-") as folder:
        image = Path(folder) / ("table" + suffix)
        bmp = Path(folder) / "table.bmp"
        image.write_bytes(raw)
        size_info = command(["/usr/bin/sips", "-g", "pixelWidth", "-g", "pixelHeight", str(image)]).decode()
        sizes = re.findall(r"pixel(?:Width|Height): (\d+)", size_info)
        if len(sizes) != 2 or not all(
            low <= int(size) <= 3200 for low, size in zip(minimum_size, sizes, strict=True)
        ):
            raise ValueError("Kích thước ảnh gốc của bảng vượt phạm vi hỗ trợ")
        command(["/usr/bin/sips", "-s", "format", "bmp", str(image), "--out", str(bmp)])
        gray = bitmap(bmp.read_bytes())
        words = tsv_words(
            command([engine, str(image), "stdout", "-l", "eng", "--psm", "11", "tsv"]),
            gray.shape,
        )
    return gray, words, engine
