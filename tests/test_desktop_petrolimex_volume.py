from datetime import datetime

import numpy as np
import pytest
from bs4 import BeautifulSoup

from desktop import image_table_ocr, petrolimex_news as news, petrolimex_volume as volume


def test_volume_uses_column_headings_and_preserves_published_rounding(monkeypatch):
    x = [0, 80, 160, 260, 360, 460, 560]
    y = [0, 50, 100, 150, 200, 250]
    table = np.full((y[-1], x[-1]), 255, dtype=np.uint8)
    header = ["TT", "Mặt hàng", "Tổng", "Trong nước", "Nhập khẩu", "Lượng xuất bán nội địa"]
    words = [
        (left + 10, 10, left + 20, 20, label)
        for left, label in zip(x, header)
    ] + [
        (100, top + 10, 130, top + 20, label)
        for top, label in zip(y[1:], volume.STANDARD)
    ]
    numbers = iter((305896, 266104, 39791, 458237,
                    446683, 278349, 168334, 607075,
                    None, None, None, 1702,
                    14943, None, 14943, 29092))
    monkeypatch.setattr(volume, "read_cell", lambda *_: next(numbers))
    result = volume.parse_rows(table, words, "test", (x, y))
    assert result[0]["receipt_components_difference"] == 1
    assert result[0]["total_received"] == 305896 and result[0]["domestic_sales"] == 458237
    assert result[2]["total_received"] is None and result[2]["domestic_sales"] == 1702
    assert result[-1]["unit"] == "tấn"

    # Swapping two columns would still satisfy the arithmetic test.
    words[3] = (*words[3][:4], "Nhập khẩu")
    words[4] = (*words[4][:4], "Trong nước")
    with pytest.raises(ValueError, match="Tiêu đề cột"):
        volume.parse_rows(table, words, "test", (x, y))


def test_volume_distinguishes_printed_dash_from_blank_or_conflicting_ocr(monkeypatch):
    blank = np.full((30, 60), 255, dtype=np.uint8)
    dash = blank.copy()
    dash[14:16, 27:33] = 0
    assert volume.read_cell(dash, "", "test") is None
    with pytest.raises(ValueError, match="Ô bảng trống"):
        volume.read_cell(blank, "", "test")
    number = blank.copy()
    number[8:20, 27:35] = 0
    monkeypatch.setattr(image_table_ocr, "command", lambda *args, **kw: b"101")
    with pytest.raises(ValueError, match="mâu thuẫn"):
        volume.read_cell(number, "102", "test")


def test_news_recovers_monthly_table_outside_news_window(monkeypatch):
    title = "Báo cáo sản lượng Nhập - Xuất giai đoạn 21.09.2026 đến 20.10.2026"
    archive = ("2026-10-21", news.BASE + "/ndi/minh-bach-xang-dau/old-volume.html", title)
    recent = ("2026-11-02", news.BASE + "/ndi/minh-bach-xang-dau/current.html", "Current.")
    pages = BeautifulSoup('<div class="pagination"><a href="/2.html">2</a></div>', "html.parser")
    monkeypatch.setattr(news, "read", lambda _, url: (pages, {"url": url}))
    def listing(_, channel):
        if channel == "thong-cao-bao-chi":
            return [("2026-10-25", news.BASE + "/press.html", "Older")]
        if not getattr(listing, "seen", False):
            listing.seen = True
            return [recent, ("2026-10-28", news.BASE + "/older.html", "Older")]
        return [archive]
    monkeypatch.setattr(news, "listing", listing)
    monkeypatch.setattr(
        news, "inspect_article",
        lambda _session, candidate, channel, cutoff: ({
            "url": candidate[1], "headline": candidate[2], "published": candidate[0],
        }, [], []),
    )
    monkeypatch.setattr(news, "collect_price_sources", lambda *_: ([], []))
    cutoff = datetime.fromisoformat("2026-11-06T15:00:00+07:00")
    rows, receipt = news.collect(None, "2026-10-30", cutoff, 20)
    assert [row["url"] for row in rows] == [recent[1]]
    assert receipt["latest_periodic_volume"]["published"] == archive[0]
    assert receipt["pages_received"] == 3 and not receipt["warnings"]
