from datetime import datetime, timedelta

import numpy as np
import pytest

from desktop import petrolimex_price_images as price


def layout():
    x = [0, 400, 600, 750, 900]
    y = [0, 90, *range(120, 331, 30)]
    gray = np.full((440, 900), 255, dtype=np.uint8)
    labels = (
        ("Xang E10 RON 95 Muc 5", "dong/lit"),
        ("Xang E10 RON 95 Muc 3", "dong/lit"),
        ("Xang E5 RON 92 Muc 2", "dengilit"),
        ("Diezen 0,001S Muc 5", "dong/lit"),
        ("Diezen 0,05S Muc 2", "dong/lit"),
        ("Dau hoa 2 - K", "dong/lit"),
        ("Dau Mazut 3,5S", "dong/kg"),
        ("Dau Mazut 180 0,5S", "dong/kg"),
    )
    words = [
        (left + 10, 20, left + 40, 60, value)
        for left, value in zip(x, ("Mat hang", "Don vi tinh", "Vung 1", "Vung 2"))
    ]
    for top, (product, unit) in zip(y[1:], labels):
        words.extend(((10, top + 5, 90, top + 14, product), (440, top + 5, 515, top + 14, unit)))
    words.append((20, 385, 800, 410, "Dau Mazut ghi tren la gia ban buon"))
    return gray, words, (x, y)


@pytest.mark.parametrize("ron_92", ["E5", "E10"])
def test_price_rows_preserve_fuel_grade_region_and_wholesale_unit(monkeypatch, ron_92):
    gray, words, lines = layout()
    words = [(*word[:4], word[4].replace("E5 RON 92", ron_92 + " RON 92")) for word in words]
    prices = iter((21050, 21470, 19050, 19430, 18390, 18750, 27060, 27600,
                   24960, 25450, 24290, 24770, 17570, 17920, 23570, 24040))
    monkeypatch.setattr(price, "read_cell", lambda *_: next(prices))
    rows = price.price_rows(gray, words, "test", lines)
    assert len(rows) == 8 and all(r["sale_basis"] == "Bán lẻ" for r in rows[:6])
    assert rows[2]["product"] == f"Xăng {ron_92} RON 92 Mức 2"
    assert rows[-2:] == [
        {"product": "Dầu Mazut 3,5S", "sale_basis": "Bán buôn", "unit": "VND/kg", "zone_1": 17570, "zone_2": 17920},
        {"product": "Dầu Mazut 180 0,5S", "sale_basis": "Bán buôn", "unit": "VND/kg", "zone_1": 23570, "zone_2": 24040},
    ]


def test_price_table_requires_wholesale_note_and_region_headers():
    gray, words, lines = layout()
    with pytest.raises(ValueError, match="ghi chú bán buôn"):
        price.price_rows(gray, words[:-1], "test", lines)
    words[-1] = (*words[-1][:4], "Dau Mazut ghi tren la gia ban buon")
    words[2] = (*words[2][:4], "Vung 2")
    with pytest.raises(ValueError, match="Tiêu đề hai vùng"):
        price.price_rows(gray, words, "test", lines)


def test_price_table_is_not_used_before_notice_effective_time():
    moment = datetime.fromisoformat("2026-11-26T15:00:00+07:00")
    article = {
        "headline": "Petrolimex điều chỉnh giá xăng dầu từ 15 giờ 00 phút ngày 26.11.2026",
        "published": moment.isoformat(),
    }
    with pytest.raises(ValueError, match="kỳ điều chỉnh"):
        price.observe(b"unused", article, "https://www.petrolimex.com.vn/", {}, moment - timedelta(seconds=1))
