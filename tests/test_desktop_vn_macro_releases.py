"""Period-specific release facts must not turn nine-month averages into quarters."""

import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
import requests

from desktop import macro_releases as m

NOW = datetime(2026, 10, 30, 12, tzinfo=ZoneInfo("Asia/Ho_Chi_Minh"))


def test_quarterly_release_fallback_respects_verified_edition_and_original_units(tmp_path, monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda *_: None)

    class Offline:
        headers = {}

        def get(self, *args, **kwargs):
            raise requests.ConnectionError("offline")

    original = m.load("2026-10-11", tmp_path, now=NOW, session=Offline())
    assert original["metrics"]["vn_release_gdp_yoy"]["value"] == pytest.approx(0.0995)
    assert original["metrics"]["vn_release_labor_force"]["value"] is None
    revised = m.load("2026-10-12", tmp_path, now=NOW, session=Offline())
    labor = revised["metrics"]["vn_release_labor_force"]
    assert (labor["value"], labor["asof"], labor["precision"]) == (54_100_000, "2026-Q3", "rounded_estimate")
    assert labor["verified_edition_date"] == "2026-10-12"
    assert revised["metrics"]["vn_release_underemployment"]["value"] == pytest.approx(0.0131)


def test_november_industry_release_survives_api_outage_after_verified_observation(tmp_path, monkeypatch):
    from desktop import macro_vietnam

    monkeypatch.setattr(m.time, "sleep", lambda *_: None)

    class Offline:
        headers = {}

        def get(self, *args, **kwargs):
            raise requests.ConnectionError("offline")

    before = m.load("2026-12-03", tmp_path, now=datetime.fromisoformat("2026-12-03T08:30:00+07:00"), session=Offline())
    assert before["metrics"]["vn_release_iip_manufacturing_yoy"]["value"] is None
    assert before["metrics"]["vn_release_cpi_yoy"]["asof"] == "2026-10"
    after = m.load("2026-12-04", tmp_path, now=datetime.fromisoformat("2026-12-04T08:30:00+07:00"), session=Offline())
    expected = {"mom": 0.036, "yoy": 0.186, "manufacturing_yoy": 0.193,
                "power_yoy": 0.198, "water_yoy": 0.086, "mining_yoy": 0.082}
    for name, value in expected.items():
        metric = after["metrics"]["vn_release_iip_" + name]
        assert metric["value"] == value and metric["asof"] == "2026-11"
    receipt, = [row for row in after["releases"] if "vn_release_iip_mom" in row["extracted_facts"] and row.get("verified_at")]
    assert len(receipt["extracted_facts"]) == 6 and len(receipt["content_sha256"]) == 64
    macro = {"asof": "2026-12-04", "series": {}}
    macro_vietnam.apply_observed_monthly_releases(macro, after)
    for alias, value in {"vn_cpi_yoy": 3.14, "vn_cpi_mom": -1.41, "vn_iip_yoy": 18.6, "vn_iip_mom": 3.6}.items():
        entry = macro["series"][alias]
        assert entry["latest"]["period"] == "2026-11"
        assert entry["latest"]["value"] == pytest.approx(value)
        assert len(entry["latest"]["source_content_sha256"]) == 64
    assert "vn_cpi" not in macro["series"] and "vn_iip" not in macro["series"]


def post(kind="cpi"):
    title = (
        "Chỉ số giá tiêu dùng tháng Chín, quý III và 9 tháng năm 2026"
        if kind == "cpi"
        else "Thông cáo báo chí về tình hình lao động, việc làm quý III và 9 tháng năm 2026"
    )
    body = (
        "Chỉ số giá tiêu dùng (CPI) tháng Chín tăng 0,62% so với tháng trước; tăng 4,20% so với tháng 12/2025 và tăng 5,08% so với cùng kỳ năm trước. Bình quân chín tháng năm 2026, CPI tăng 4,52% so với cùng kỳ năm trước. Chỉ số giá vàng tăng 12,42% so với cùng kỳ năm trước."
        if kind == "cpi"
        else "Tỷ lệ thiếu việc làm trong độ tuổi lao động là 1,53%. Trong quý III/2026, tỷ lệ thất nghiệp trong độ tuổi lao động là 2,22%. Tỷ lệ thiếu việc làm trong độ tuổi lao động quý III/2026 là 1,31%. Tỷ lệ thất nghiệp của thanh niên (từ 15-24 tuổi) quý III/2026 là 9,07%. Tính chung chín tháng năm 2026, tỷ lệ thất nghiệp của thanh niên là 8,87%."
    )
    return {
        "id": 1,
        "date_gmt": "2026-10-03T01:23:23",
        "modified_gmt": "2026-10-12T01:23:23",
        "link": "https://www.nso.gov.vn/release/",
        "title": {"rendered": title},
        "content": {"rendered": "<p>" + body + "</p>"},
    }


def facts(kind):
    return m.facts(m.normalize([post(kind)], kind, "2026-10-30", NOW)[0], kind)


def test_cpi_month_yoy_does_not_use_ytd_gold_or_average():
    r = facts("cpi")
    assert r["vn_release_cpi_yoy"]["value"] == 0.0508
    assert r["vn_release_cpi_mom"]["value"] == 0.0062
    assert r["vn_release_cpi_yoy"]["asof"] == "2026-09"
    assert r["vn_release_cpi_yoy"]["published"].startswith("2026-10-03")


def test_quarterly_underemployment_not_nine_month_summary():
    r = facts("labor")
    assert r["vn_release_underemployment"]["value"] == 0.0131
    assert r["vn_release_youth_unemployment"]["value"] == 0.0907
    assert r["vn_release_unemployment"]["value"] == 0.0222
    assert all(v["asof"] == "2026-Q3" for v in r.values())


def test_negative_cpi_change_sign_preserved():
    p = post()
    p["content"]["rendered"] = p["content"]["rendered"].replace("tăng 0,62", "giảm 0,62")
    r = m.facts(m.normalize([p], "cpi", "2026-10-30", NOW)[0], "cpi")
    assert r["vn_release_cpi_mom"]["value"] == -0.0062


def test_conflicting_same_period_values_not_selected_arbitrarily():
    p = post("labor")
    p["content"]["rendered"] += (
        " Trong quý III/2026, tỷ lệ thất nghiệp trong độ tuổi lao động là 2,23%."
    )
    r = m.facts(m.normalize([p], "labor", "2026-10-30", NOW)[0], "labor")
    assert "vn_release_unemployment" not in r


@pytest.mark.parametrize(
    "field,value",
    [
        ("date_gmt", "2026-11-01T00:00:00"),
        ("modified_gmt", "2026-11-01T00:00:00"),
        ("date_gmt", ""),
        ("link", "https://untrusted.invalid/release"),
    ],
)
def test_future_revision_invalid_date_or_untrusted_link_withheld(field, value):
    p = post()
    p[field] = value
    assert m.normalize([p], "cpi", "2026-10-30", NOW) == []


def test_historical_query_excludes_revised_after_date():
    assert m.normalize([post()], "cpi", "2026-10-05", NOW) == []


def test_irrelevant_title_or_changed_prose_does_not_produce_fake_number():
    p = post()
    p["title"]["rendered"] = "Cục Thống kê tổ chức tập huấn"
    assert m.normalize([p], "cpi", "2026-10-30", NOW) == []
    p = post()
    p["content"]["rendered"] = "No matching quantitative statement."
    assert m.facts(m.normalize([p], "cpi", "2026-10-30", NOW)[0], "cpi") == {}


def test_gdp_quarterly_growth_not_nine_month_average_or_target():
    p = post("labor")
    p["title"]["rendered"] = (
        "Thông cáo báo chí tình hình kinh tế - xã hội quý III và 9 tháng năm 2026"
    )
    p["content"]["rendered"] = (
        "Tổng sản phẩm trong nước (GDP) quý III/2026 ước tăng 9,95% so với cùng kỳ năm trước. GDP chín tháng tăng 9,01%; mục tiêu cả năm tăng 10%."
    )
    rows = m.normalize([p], "gdp", "2026-10-30", NOW)
    result = m.facts(rows[0], "gdp")
    assert result["vn_release_gdp_yoy"]["value"] == pytest.approx(0.0995)
    assert result["vn_release_gdp_yoy"]["asof"] == "2026-Q3"


def test_labor_counts_keep_quarter_scope_units_and_rounded_estimate():
    p = post("labor")
    p["content"]["rendered"] += (
        " Lực lượng lao động từ 15 tuổi trở lên của cả nước quý III/2026 ước đạt 54,1 triệu người."
        " Tính chung chín tháng, lực lượng lao động là 53,8 triệu người."
        " Lao động có việc làm quý III/2026 đạt gần 53,0 triệu người."
        " Lao động có việc làm chín tháng đạt 52,7 triệu người."
    )
    r = m.facts(m.normalize([p], "labor", "2026-10-30", NOW)[0], "labor")
    for alias, value in [("vn_release_labor_force", 54_100_000),
                         ("vn_release_employment", 53_000_000)]:
        assert r[alias]["value"] == value
        assert r[alias]["unit"] == "persons"
        assert r[alias]["asof"] == "2026-Q3"
        assert r[alias]["precision"] == "rounded_estimate"
        assert "1,000,000" in r[alias]["formula"]
        assert r[alias]["source_quote"] and r[alias]["source_content_sha256"]


def test_labor_count_conflict_and_other_periods_are_not_guessed():
    p = post("labor")
    p["content"]["rendered"] += (
        " Lực lượng lao động từ 15 tuổi trở lên của cả nước quý III/2026 ước là 54,1 triệu người."
        " Lực lượng lao động từ 15 tuổi trở lên của cả nước quý III/2026 ước là 54,2 triệu người."
        " Lao động có việc làm quý II/2026 đạt 52,0 triệu người."
        " Lao động có việc làm quý III/2026 trong nông nghiệp là 13,3 triệu người."
    )
    r = m.facts(m.normalize([p], "labor", "2026-10-30", NOW)[0], "labor")
    assert "vn_release_labor_force" not in r
    assert "vn_release_employment" not in r


def test_labor_count_future_revision_stays_withheld():
    p = post("labor")
    p["content"]["rendered"] = (
        "Lao động có việc làm quý III/2026 đạt gần 53,0 triệu người."
    )
    p["modified_gmt"] = "2026-11-01T00:00:00"
    assert not m.normalize([p], "labor", "2026-10-30", NOW)


def iip_post():
    return {
        **post(),
        "date_gmt": "2026-11-03T02:02:48",
        "modified_gmt": "2026-11-03T02:02:48",
        "title": {"rendered": "Chỉ số sản xuất công nghiệp tháng Mười năm 2026"},
        "content": {"rendered": (
            "Sản xuất công nghiệp tháng Mười tiếp tục duy trì tăng trưởng. "
            "Chỉ số sản xuất công nghiệp (IIP) trong tháng ước tăng 2,3% so với tháng trước"
            "<sup>[1]</sup> và tăng 15,0% so với cùng kỳ năm trước. "
            "Chỉ số sản xuất công nghiệp ngành chế biến, chế tạo tháng Mười tăng 15,7% "
            "so với cùng kỳ năm trước; ngành cung cấp nước, hoạt động quản lý và xử lý "
            "rác thải, nước thải tăng 7,8%; ngành sản xuất và phân phối điện tăng 15,7%; "
            "ngành khai khoáng giảm 4.9%. Tính chung mười tháng, IIP tăng 12,4%. "
            "<hr /> Chỉ số sản xuất công nghiệp (IIP) trong tháng ước tăng 91,0% "
            "so với tháng trước và tăng 99,0% so với cùng kỳ năm trước."
        )},
    }


def test_iip_fetches_monthly_national_and_sector_rates_and_updates_the_tool():
    from desktop import macro_vietnam

    day = "2026-11-03"
    now = datetime.fromisoformat(day + "T10:00:00+07:00")
    assert not m.normalize([iip_post()], "iip", day, now.replace(hour=8))
    article = iip_post()
    for field in ("title", "content"):
        article[field]["rendered"] = unicodedata.normalize("NFD", article[field]["rendered"])
    record, = m.normalize([article], "iip", day, now)
    result = m.facts(record, "iip")
    assert {key: fact["value"] for key, fact in result.items()} == pytest.approx({
        "vn_release_iip_mom": 0.023,
        "vn_release_iip_yoy": 0.15,
        "vn_release_iip_manufacturing_yoy": 0.157,
        "vn_release_iip_water_yoy": 0.078,
        "vn_release_iip_power_yoy": 0.157,
        "vn_release_iip_mining_yoy": -0.049,
    })
    assert all(fact["asof"] == "2026-10" for fact in result.values())

    level = {"latest": {"period_end": "2026-09-30", "value": 219.29}}
    bundle = {
        "asof": day,
        "series": {"vn_iip": level},
        "official_releases": {"metrics": result},
    }
    macro_vietnam.apply_observed_monthly_releases(bundle, bundle["official_releases"])
    assert bundle["series"]["vn_iip"] == level
    assert bundle["series"]["vn_iip_yoy"]["latest"]["value"] == 15
    assert bundle["series"]["vn_iip_yoy"]["latest"]["source_content_sha256"] == record["content_sha256"]


def test_iip_does_not_label_text_about_the_wrong_month_or_prior_year_average():
    day = "2026-11-03"
    when = datetime.fromisoformat(day + "T10:00:00+07:00")
    wrong = iip_post()
    wrong["content"]["rendered"] = wrong["content"]["rendered"].replace(
        "trong tháng ước tăng 2,3%", "tháng Sáu ước tăng 2,3%",
    )
    row, = m.normalize([wrong], "iip", day, when)
    facts = m.facts(row, "iip")
    assert "vn_release_iip_mom" not in facts and "vn_release_iip_yoy" not in facts
    assert facts["vn_release_iip_manufacturing_yoy"]["asof"] == "2026-10"
    assert facts["vn_release_iip_manufacturing_yoy"]["value"] == pytest.approx(0.157)


def test_november_implicit_iip_month_and_explicit_sectors_after_regional_footnote():
    day = "2026-12-03"
    now = datetime.fromisoformat(day + "T10:00:00+07:00")
    article = iip_post()
    article.update(date_gmt="2026-12-03T02:00:56", modified_gmt="2026-12-03T02:00:56")
    article["title"]["rendered"] = "Chỉ số sản xuất công nghiệp tháng Mười Một năm 2026"
    article["content"]["rendered"] = (
        "Sản xuất công nghiệp tháng Mười Một tiếp tục duy trì tăng trưởng tích cực. "
        "Chỉ số sản xuất công nghiệp (IIP) ước tăng 3,6% so với tháng trước[1] "
        "và tăng 18,6% so với cùng kỳ năm trước [1] Trong khu vực khác tăng 20,0%; "
        "Quảng Ngãi giảm 1,3%; Trong tháng Mười Một, chỉ số sản xuất công nghiệp ngành "
        "chế biến, chế tạo tăng 19,3% so với cùng kỳ năm trước;ngành sản xuất và phân phối điện "
        "tăng 19,8%; ngành cung cấp nước, hoạt động quản lý và xử lý rác thải, nước thải tăng 8,6%; "
        "ngành khai khoáng tăng 8,2%."
    )
    record, = m.normalize([article], "iip", day, now)
    facts = m.facts(record, "iip")
    assert {k: v["value"] for k, v in facts.items()} == pytest.approx({
        "vn_release_iip_mom": 0.036, "vn_release_iip_yoy": 0.186,
        "vn_release_iip_manufacturing_yoy": 0.193, "vn_release_iip_power_yoy": 0.198,
        "vn_release_iip_water_yoy": 0.086, "vn_release_iip_mining_yoy": 0.082,
    })
    assert {fact["asof"] for fact in facts.values()} == {"2026-11"}
    assert not m.normalize([article], "iip", day, now.replace(hour=8))


def test_published_cpi_and_iip_comparisons_advance_without_updating_levels():
    from desktop import macro_vietnam

    levels = {
        "vn_cpi": {"latest": {"period": "2026-10", "period_end": "2026-10-31", "value": 108.88}},
        "vn_iip": {"latest": {"period": "2026-09", "period_end": "2026-09-30", "value": 219.29}},
    }
    bundle = {"asof": "2026-12-03", "series": dict(levels)}
    rates = {"cpi_mom": -0.0141, "cpi_yoy": 0.0314, "iip_mom": 0.036, "iip_yoy": 0.186}
    facts = {
        "vn_release_" + alias: {
            "value": value, "status": "available", "unit": "fraction", "asof": "2026-11",
            "source": "https://www.nso.gov.vn/test", "published": "2026-12-03",
            "source_content_sha256": "source-hash",
        }
        for alias, value in rates.items()
    }
    macro_vietnam.apply_observed_monthly_releases(bundle, {"metrics": facts})
    assert all(bundle["series"][name] == level for name, level in levels.items())
    for alias, value in rates.items():
        row = bundle["series"]["vn_" + alias]["latest"]
        assert row["period"] == "2026-11" and row["value"] == pytest.approx(value * 100)
        assert row["source_content_sha256"] == "source-hash"
