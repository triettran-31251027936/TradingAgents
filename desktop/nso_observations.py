"""Dated NSO headline rates verified against the published monthly report."""

import time
from datetime import date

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


def monthly_rates(asof):
    """Use published observations only once their dated release was available."""
    when = date.fromisoformat(asof)
    release = OCTOBER_2026
    if date.fromisoformat(release["published"]) <= when:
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
