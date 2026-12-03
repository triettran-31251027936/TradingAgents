from datetime import datetime, timedelta
import json

import pytest

from desktop import petrolimex_retail as retail
from desktop import petrolimex_tables as images


def notice(day, hour=15):
    return {
        "headline": f"Petrolimex điều chỉnh giá xăng dầu từ {hour} giờ 00 phút ngày {day}.11.2026",
        "published": f"2026-11-{day:02d}T{hour:02d}:00:00+07:00",
        "url": "https://www.petrolimex.com.vn/ndi/thong-cao-bao-chi/price.html",
    }


def response(day, zone_1=21050):
    return {
        "Pagination": {"TotalRecords": 1, "TotalPages": 1},
        "Objects": [{
            **retail.FILTERS, "Title": "Xăng E10 RON 95-V",
            "Zone1Price": zone_1, "Zone2Price": 21470,
            "LastModified": f"2026-11-{day:02d}T07:48:21.022Z",
            "DIsplayOrder": 3,
        }],
    }


def load(article, effective, cutoff, body):
    return retail.load(article, effective, cutoff, lambda url: (
        json.dumps(body).encode(), {"url": url, "sha256": "source-hash", "retrieved_at": cutoff.isoformat()},
    ))


def test_fuel_retail_joins_different_editions_to_dated_notice_and_keeps_vintage():
    article = notice(26)
    effective = retail.effective_at(article)
    cutoff = datetime.fromisoformat("2026-12-03T09:15:00+07:00")
    table, receipt = load(article, effective, cutoff, response(26))
    assert table["effective_from"] == "2026-11-26T15:00:00+07:00"
    assert table["source_updated_at"] == "2026-11-26T14:48:21.022000+07:00"
    assert table["rows"][0]["product"] == "Xăng E10 RON 95 Mức 5"
    assert table["rows"][0]["unit"] == "VND/lít" and table["rows"][0]["zone_1"] == 21050
    assert table["source_sha256"] == receipt["sha256"]
    retail.add_to_notice(article, table)
    assert "21.050" in images.report_tables(article)

    newer = notice(27)
    _, known = load(newer, retail.effective_at(newer), cutoff, response(27, 20950))
    assert known["url"] == receipt["url"]
    with pytest.raises(ValueError, match="không khớp"):
        load(article, effective, cutoff, response(27))
    with pytest.raises(ValueError, match="Chưa đến giờ"):
        load(article, effective, effective - timedelta(minutes=1), response(26))


def test_fuel_retail_corroborates_verified_price_without_duplicate_or_wholesale_overwrite():
    article = notice(26)
    effective = retail.effective_at(article)
    table, _ = load(article, effective, effective, response(26))
    original = {
        "rows": [
            table["rows"][0].copy(), {"product": "Mazut", "sale_basis": "Bán buôn", "zone_1": 17570},
        ],
        "status": "verified_source_image",
    }
    article["operating_facts"] = {"fuel_price_schedule": original}
    retail.add_to_notice(article, table)
    assert original["retail_corroboration"]["retail_rows_matched"] == 1
    assert len(original["rows"]) == 2 and original["rows"][1]["sale_basis"] == "Bán buôn"
    published, _ = load(article, effective, effective, response(26, zone_1=20950))
    with pytest.raises(ValueError, match="lệch ảnh"):
        retail.add_to_notice(article, published)
    assert original["rows"][0]["zone_1"] == 21050
    assert original["retail_source_conflict"]["products_with_different_prices"] == ["Xăng E10 RON 95 Mức 5"]

    source_ron_92 = table["rows"][0] | {"product": "Xăng E5 RON 92 Mức 2"}
    original["rows"][0]["product"] = "Xăng E10 RON 92 Mức 2"
    with pytest.raises(ValueError, match="lệch ảnh"):
        retail.add_to_notice(article, {**table, "rows": [source_ron_92]})
    assert original["rows"][0]["product"] == "Xăng E10 RON 92 Mức 2"
    assert original["retail_source_conflict"]["notice_only_products"] == ["Xăng E10 RON 92 Mức 2"]
    assert original["retail_source_conflict"]["feed_only_products"] == ["Xăng E5 RON 92 Mức 2"]


@pytest.mark.parametrize("failure", ["pagination", "future_edit", "foreign_catalog", "unknown_product"])
def test_fuel_retail_withholds_unproven_values(failure):
    article = notice(26)
    effective = retail.effective_at(article)
    payload = response(26)
    if failure == "pagination":
        payload["Pagination"]["TotalRecords"] = 2
    elif failure == "future_edit":
        payload["Objects"][0]["LastModified"] = "2026-11-26T08:30:00Z"
    elif failure == "foreign_catalog":
        payload["Objects"][0]["RepositoryEntityID"] = "not-the-published-retail-catalog"
    else:
        payload["Objects"][0]["Title"] = "Mazut"
    with pytest.raises(ValueError):
        load(article, effective, effective, payload)
