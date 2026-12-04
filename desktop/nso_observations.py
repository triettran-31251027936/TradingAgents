"""Dated NSO headline rates verified against the published monthly report."""

import time
from datetime import date, datetime

import requests

OCTOBER_2026 = {
    "period": "2026-10",
    "period_end": "2026-10-31",
    "published": "2026-11-03",
    "source_url": (
        "https://www.nso.gov.vn/bai-top/2026/11/"
        "bao-cao-tinh-hinh-kinh-te-xa-hoi-thang-muoi-va-10-thang-nam-2026/"
    ),
    "publication_index": "https://www.nso.gov.vn/bao-cao-tinh-hinh-kinh-te-xa-hoi-hang-thang/",
    "percent": {"vn_cpi_yoy": 5.09, "vn_cpi_mom": 0.20, "vn_iip_yoy": 15.0, "vn_iip_mom": 2.3},
}
NOVEMBER_2026_CPI = {
    "title": "Chỉ số giá tiêu dùng tháng Mười Một năm 2026",
    "period": "2026-11",
    "published": "2026-12-03T02:00:43+00:00",
    "verified_edition_date": "2026-12-03",
    "verified_at": "2026-12-03T13:58:52.803761+07:00",
    "source_url": (
        "https://www.nso.gov.vn/tin-tuc-thong-ke/2026/12/"
        "chi-so-gia-tieu-dung-chi-so-gia-vang-va-chi-so-gia-do-la-my-thang-muoi-mot-va-muoi-mot-thang-nam-2026/"
    ),
    "content_sha256": "02529e35acbb8498a6f11840f93a21534826987af6c8220273873a627f2541f9",
    "metrics": {
        "vn_release_cpi_yoy": (0.0314, "fraction"),
        "vn_release_cpi_mom": (-0.0141, "fraction"),
    },
}
NOVEMBER_2026_IIP = {
    "title": "Chỉ số sản xuất công nghiệp tháng Mười Một năm 2026",
    "period": "2026-11",
    "published": "2026-12-03T02:00:56+00:00",
    "verified_edition_date": "2026-12-03",
    "verified_at": "2026-12-03T15:10:12.551413+07:00",
    "source_url": (
        "https://www.nso.gov.vn/du-lieu-va-so-lieu-thong-ke/2026/12/"
        "chi-so-san-xuat-cong-nghiep-thang-muoi-mot-nam-2026/"
    ),
    "content_sha256": "51736e135367bd615bad9812be89f5bee5ac83df9159eff631a6827977125df2",
    "metrics": {
        "vn_release_iip_yoy": (0.186, "fraction"),
        "vn_release_iip_mom": (0.036, "fraction"),
        "vn_release_iip_manufacturing_yoy": (0.193, "fraction"),
        "vn_release_iip_water_yoy": (0.086, "fraction"),
        "vn_release_iip_power_yoy": (0.198, "fraction"),
        "vn_release_iip_mining_yoy": (0.082, "fraction"),
    },
}
QUARTERLY_2026_Q3 = (
    {
        "title": "Thông cáo kinh tế – xã hội quý III/2026",
        "period": "2026-Q3",
        "published": "2026-10-03",
        "source_url": (
            "https://www.nso.gov.vn/du-lieu-va-so-lieu-thong-ke/2026/10/"
            "thong-cao-bao-chi-tinh-hinh-kinh-te-xa-hoi-quy-iii-va-9-thang-nam-2026/"
        ),
        "metrics": {"vn_release_gdp_yoy": (0.0995, "fraction")},
    },
    {
        "title": "Thông cáo lao động, việc làm quý III/2026",
        "period": "2026-Q3",
        "published": "2026-10-03",
        "verified_edition_date": "2026-10-12",
        "source_url": (
            "https://www.nso.gov.vn/tin-tuc-thong-ke/2026/10/"
            "thong-cao-bao-chi-ve-tinh-hinh-lao-dong-viec-lam-quy-iii-va-9-thang-nam-2026/"
        ),
        "metrics": {
            "vn_release_labor_force": (54_100_000, "persons"),
            "vn_release_employment": (53_000_000, "persons"),
            "vn_release_unemployment": (0.0222, "fraction"),
            "vn_release_underemployment": (0.0131, "fraction"),
            "vn_release_youth_unemployment": (0.0907, "fraction"),
        },
    },
)


def monthly_rates(asof):
    """Use published observations only once their dated release was available."""
    when = date.fromisoformat(asof)
    release = OCTOBER_2026
    if date.fromisoformat(release["published"]) <= when:
        yield release


def published_facts(asof, *, cutoff=None):
    target = date.fromisoformat(asof)
    for release in QUARTERLY_2026_Q3:
        if date.fromisoformat(release.get("verified_edition_date", release["published"])) <= target:
            yield release
    for release in monthly_rates(asof):
        yield {
            **release,
            "title": "Báo cáo kinh tế – xã hội tháng Mười năm 2026",
            "metrics": {
                alias.replace("vn_", "vn_release_", 1): (percent / 100, "fraction")
                for alias, percent in release["percent"].items()
            },
        }
    for release in (NOVEMBER_2026_CPI, NOVEMBER_2026_IIP):
        if target >= date.fromisoformat(release["verified_edition_date"]) and (
            cutoff is None or cutoff >= datetime.fromisoformat(release["verified_at"])
        ):
            yield release


def get_release(session, url, **kwargs):
    """Retry a transient connection failure once. HTTP errors are handled by the caller."""
    try:
        return session.get(url, **kwargs)
    except requests.ConnectionError as exc:
        if isinstance(exc, (requests.exceptions.ProxyError, requests.exceptions.SSLError)):
            raise
        time.sleep(1)
        return session.get(url, **kwargs)
