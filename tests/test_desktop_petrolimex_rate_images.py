from datetime import datetime, timedelta

import numpy as np
import pytest

from desktop import petrolimex_rate_images as rates


def layout():
    x = [2, 210, 362, 562, 764, 972, 1124]
    y = [3, 71, 103, 137, 171, 203, 237]
    gray = np.full((240, 1126), 255, dtype=np.uint8)
    for h in y:
        gray[h, x[1] if h in (103, 203) else x[0]:x[-1]] = 0
    for v in x:
        gray[y[1] if v == x[1] else y[0]:y[-1], v] = 0
    words = [
        (10, 8, 200, 20, "Mặt hàng"), (15, 98, 160, 110, "Trích"), (15, 192, 160, 222, "Chi sử dụng"),
        *((x[1] + 10, top, x[2] - 10, top + 14, label) for top, label in (
            (81, "Mức cũ"), (114, "Mức mới"), (181, "Mức cũ"), (211, "Mức mới"),
        )),
        *((left + 10, 8, right - 10, 25, label) for left, right, label in zip(
            x[2:-1], x[3:], ("Xăng E5 và E10", "Điêzen 0,05S-II", "Điêzen 0,001S-V", "Mazut"), strict=True,
        )),
    ]
    return gray, words, x, y


def test_verified_rate_grid_preserves_per_liter_and_per_kg_amounts(monkeypatch):
    gray, words, x, y = layout()
    assert rates.grid(gray) == (x, y)
    readings = iter((1400, 600, 0, 0, 500, 0, 0, 0, 500, 0, 0, 0, 1000, 0, 0, 0))
    units = iter(("d/l", "d/1", "d/!", "d/kg"))
    monkeypatch.setattr(rates, "read_cell", lambda *_: next(readings))
    monkeypatch.setattr(rates, "unit_text", lambda *_: next(units))
    parsed = rates.rate_rows(gray, words, "engine", (x, y))
    assert [row["levy_previous"] for row in parsed] == [1400, 500, 500, 1000]
    assert [row["levy_new"] for row in parsed] == [600, 0, 0, 0]
    assert all(row["disbursement_previous"] == row["disbursement_new"] == 0 for row in parsed)
    assert [row["unit"] for row in parsed] == ["VND/lít", "VND/lít", "VND/lít", "VND/kg"]
    monkeypatch.setattr(rates, "unit_text", lambda *_: "d/kg")
    with pytest.raises(ValueError, match="Đơn vị"):
        rates.rate_rows(gray, words, "engine", (x, y))


def test_rate_image_requires_a_dated_petrolimex_notice_and_reference():
    published = datetime.fromisoformat("2026-12-03T15:00:00+07:00")
    article = {"headline": "Petrolimex điều chỉnh giá xăng dầu từ 15 giờ 00 phút ngày 03.12.2026",
               "published": published.isoformat()}
    with pytest.raises(ValueError, match="văn bản"):
        rates.observe(b"unused", article, "https://example.test/image.jpg", {}, published)
    article["regulation_reference"] = "10434/BCT-TTTN"
    with pytest.raises(ValueError, match="giờ hiệu lực"):
        rates.observe(b"unused", article, "https://example.test/image.jpg", {}, published - timedelta(seconds=1))
