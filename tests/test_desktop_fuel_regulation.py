from datetime import datetime
import unicodedata

import pytest
import requests

from desktop import fuel_regulation as regulator
from desktop.petrolimex_tables import report_tables


CUTOFF = datetime.fromisoformat("2026-12-03T13:57:00+07:00")
EFFECTIVE = datetime.fromisoformat("2026-11-26T15:00:00+07:00")


def page(url, day, rates, *, effective_hour=15):
    prior = day - 7
    title = f"Thông tin về việc điều hành giá xăng dầu ngày {day}/11/2026"
    previous = f"giữa kỳ điều hành giá ngày {prior}/11/2026 và kỳ điều hành ngày {day}/11/2026"
    html = f"""
    <link rel="canonical" href="{url}">
    <meta property="article:published_time" content="2026-11-{day}T15:09:53+0700">
    <article class="article-new"><h1 class="article-title">{title}</h1>
    <div class="article-content common-content">
    <p>Giá bình quân {previous}.</p>
    <p>3.1.1. Trích lập Quỹ bình ổn giá xăng dầu (nguồn tạm ứng từ ngân sách nhà nước)</p>
    <p>- Xăng sinh học: {rates[0]} đồng/lít;</p>
    <p>- Dầu điêzen: {rates[1]} đồng/lít;</p>
    <p>- Dầu madút: {rates[2]} đồng/kg.</p>
    <p>3.1.2. Chi sử dụng Quỹ bình ổn giá xăng dầu (nguồn tạm ứng từ ngân sách nhà nước)</p>
    <p>- Xăng sinh học: 0 đồng/lít;</p>
    <p>- Dầu điêzen: 0 đồng/lít;</p>
    <p>- Dầu madút: 0 đồng/kg.</p>
    <p>3.2. Giá bán xăng dầu</p>
    <p>- Trích lập và chi sử dụng Quỹ bình ổn giá xăng dầu đối với các mặt hàng xăng
       dầu tại Mục 3.1 nêu trên: Áp dụng từ {effective_hour} giờ 00’ ngày {day} tháng 11 năm 2026.</p>
    </div></article>
    """
    return unicodedata.normalize("NFD", html).encode()


def read_source(url):
    status = requests.Response()
    if url.endswith("dieu-hanh-gia-xang-dau-ngay-19-11-2026.html"):
        status.status_code = 302
        raise requests.HTTPError(response=status)
    day = 19 if "-19-" in url else 26
    rates = ("200", "0", "800") if day == 19 else ("1.400", "500", "1.000")
    return page(url, day, rates), {"url": url, "sha256": f"observed-{day}"}


def test_fund_automatically_loads_current_and_previous_official_releases():
    article = {"url": "https://www.petrolimex.com.vn/price"}
    sources, warnings = regulator.add_to_notice(article, EFFECTIVE, CUTOFF, read_source)
    assert not warnings
    table = article["operating_facts"][regulator.TABLE_KEY]
    assert [r["levy_previous"] for r in table["rows"]] == [200, 0, 800]
    assert [r["levy_new"] for r in table["rows"]] == [1400, 500, 1000]
    assert [r["disbursement_new"] for r in table["rows"]] == [0, 0, 0]
    assert table["previous_effective_from"] == "2026-11-19T15:00:00+07:00"
    assert table["published"] == "2026-11-26T15:09:53+07:00"
    assert [s["sha256"] for s in sources] == ["observed-26", "observed-19"]
    assert "| Xăng sinh học | VND/lít | 200 | 1.400 | 0 | 0 |" in report_tables(article)


def test_fund_requires_publication_and_matching_effective_time():
    with pytest.raises(ValueError, match="ngoài thời điểm phân tích"):
        regulator.load(EFFECTIVE.date(), EFFECTIVE, read_source)
    article = {"url": "https://www.petrolimex.com.vn/price"}
    with pytest.raises(ValueError, match="khác nhau"):
        regulator.add_to_notice(article, EFFECTIVE.replace(hour=16), CUTOFF, read_source)


def test_fund_previous_outage_preserves_current_rates():
    def current_only(url):
        if "-19-" in url:
            raise requests.Timeout()
        return read_source(url)

    article = {"url": "https://www.petrolimex.com.vn/price"}
    sources, warnings = regulator.add_to_notice(article, EFFECTIVE, CUTOFF, current_only)
    table = article["operating_facts"][regulator.TABLE_KEY]
    assert len(sources) == 1 and len(warnings) == 1
    assert table["rows"][0]["levy_previous"] is None and table["rows"][0]["levy_new"] == 1400
