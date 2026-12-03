from datetime import datetime

import pytest
from bs4 import BeautifulSoup

from desktop import petrolimex_news as news


CHANNEL = "minh-bach-xang-dau"
URL = news.BASE + f"/ndi/{CHANNEL}/uoc-ton-quy-bog-tai-petrolimex-ngay-26-11-2026.html"
TITLE = "Ước tồn Quỹ BOG tại Petrolimex ngày 26.11.2026"
CANDIDATE = ("2026-11-26", URL, TITLE)
CYCLE = """
<p>Ước quỹ BOG chu kỳ từ 19/11/2026 đến trước thời điểm điều chỉnh giá ngày 26/11/2026 cụ thể:</p>
<p>a. Ước trích: 27 tỷ đồng</p>
<p>b. Ước chi từ nguồn tạm ứng ngân sách: 0 tỷ đồng</p>
<p>c. Ước tồn Quỹ BOG tại tài khoản tạm ứng từ ngân sách: 242 tỷ đồng</p>
<p>d. Ước tồn quỹ BOG: 1.075 tỷ đồng</p>
"""


def article(url, title, content, stamp):
    return BeautifulSoup(
        f'<link rel="canonical" href="{url}"><div class="blogDetail__header">'
        f'<h2 class="blogDetail__title">{title}</h2><p class="f-author">Petrolimex</p>'
        f'<span class="f-date">{stamp}</span></div><div class="entry-detail">{content}</div>',
        "html.parser",
    )


def test_petrolimex_fund_requires_verified_article_and_complete_rounded_disclosure():
    stamp = "02:52 CH @ Thứ Năm - 26 tháng 11, 2026"
    cutoff = datetime(2026, 11, 26, 15, tzinfo=news.TZ)
    page = article(URL, TITLE, CYCLE, stamp)
    row = news.article(page, CANDIDATE, CHANNEL, cutoff, {"sha256": "receipt"})
    fund = row["operating_facts"]["fuel_price_stabilization_fund"]
    assert fund["status"] == "issuer_rounded_estimate"
    assert fund["values"] == {
        "levy": 27_000_000_000,
        "budget_advance_disbursement": 0,
        "budget_advance_balance": 242_000_000_000,
        "fund_balance": 1_075_000_000_000,
    }
    assert fund["published"] == "2026-11-26T14:52:00+07:00"
    assert news.article(page, CANDIDATE, CHANNEL, cutoff.replace(hour=14), {"sha256": "a"}) is None
    with pytest.raises(ValueError, match="differs from listing"):
        news.article(page, ("2026-11-25", URL, TITLE), CHANNEL, cutoff, {"sha256": "a"})
    changed = article(URL, TITLE, CYCLE + "<p>d. Ước tồn quỹ BOG: 1.500 tỷ đồng</p>", stamp)
    assert "operating_facts" not in news.article(changed, CANDIDATE, CHANNEL, cutoff, {"sha256": "a"})


def test_petrolimex_saf_capacity_excludes_other_projects_and_issuer_news_merges_in_limit():
    channel = "thong-cao-bao-chi"
    url = news.BASE + f"/ndi/{channel}/saf-viet-nam.html"
    title = "Petrolimex cùng SCIC và Keppel nghiên cứu dự án (SAF) tại Việt Nam"
    content = (
        "<p>Ba bên sẽ cùng phối hợp nghiên cứu nhà máy tiền xử lý và dự án nhà máy "
        "sản xuất SAF sử dụng công nghệ HEFA với công suất lên đến 150.000 tấn/năm tại Việt Nam.</p>"
        "<p>Đối tác dự kiến công suất lên đến 100.000 tấn/năm cho dự án tại Singapore.</p>"
    )
    day = "2026-12-02"
    page = article(url, title, content, "05:32 CH @ Thứ Tư - 02 tháng 12, 2026")
    row = news.article(page, (day, url, title), channel, datetime(2026, 12, 3, tzinfo=news.TZ), {"sha256": "a"})
    saf = row["operating_facts"]["saf_studied_capacity"]
    assert saf["status"] == "research_stage"
    assert saf["maximum_proposed_annual_capacity"] == 150_000
    original = {"status": "available", "pages_received": 1, "items_retained": 2,
                "article_limit": 1, "limit_reached": True, "raw_rows_received": 2}
    prior = [
        {**row, "id": "duplicated-vietcap", "url": "https://example.test/duplicate"},
        {**row, "id": "other-article", "url": "https://example.test/other", "headline": "Other"},
    ]
    merged, coverage = news.combine(prior, original, [row], {
        "warnings": [], "pages_received": 2, "raw_rows_received": 14, "items_retained": 1,
    })
    assert merged == [row]
    assert coverage["limit_reached"] and coverage["items_retained"] == 1
    assert coverage["aggregator"] == original
    assert coverage["pages_received"] == 3
