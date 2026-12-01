"""Public issuer index evidence keeps its own date, count and scope."""

import json
from datetime import datetime, timedelta

import pytest
import requests

from desktop import insider_vietnam, issuer_disclosures as source

DAY = "2026-12-01"
NOW = datetime(2026, 12, 1, 17, tzinfo=source.TZ)
HEADER = "<title>Thông tin cổ đông</title><script>\nvar tempData = [];\n"
FOOTER = "for(var j in tempData){ data.push(j); }</script>"


def row(title, day, slug):
    return (
        f"var item = {{\ntitle: formatTitle('{title}'),\npublishdate: '{day}',\n"
        f"path: '{source.BIDV_PATH}2026/{slug}'\n}};\ntempData.push(item);\n"
    )


def index(*rows):
    return (HEADER + "".join(rows) + FOOTER).encode()


def test_dated_issuer_index_classifies_notice_candidates_and_keeps_contracts_separate():
    q = source.parse_bidv_index(
        index(
            row("Giao dịch với bên có liên quan BIC", "27/11/2026", "contract"),
            row("Thông báo giao dịch cổ phiếu của người nội bộ", "26/11/2026", "trade"),
            row("Chi trả cổ tức", "25/11/2026", "dividend"),
            row("Older coverage boundary", "30/11/2025", "old"),
        ),
        NOW, DAY,
    )
    assert q["status"] == "observed"
    assert q["window_record_count"] == len(q["window_publications"]) == 3
    assert q["index_record_count"] == 4 and q["window_start"] == "2025-12-01"
    assert q["candidate_notice_count"] == q["related_party_title_count"] == 1
    assert q["candidate_notices"][0]["url"].endswith("/trade")
    assert "window_publications" not in source.summary(q, full=True)
    bundle = {"ticker": "BID.VN", "asof": DAY, "source_page": "https://cafef.vn/",
              "status": "unavailable", "issuer_disclosure_index": q}
    metadata = json.loads(insider_vietnam.tool(bundle, "BID", DAY).splitlines()[0])
    assert metadata["issuer_disclosure_index"]["candidate_notices"] == q["candidate_notices"]
    assert metadata["metrics"]["vn_insider_dated_sell_shares_365d"]["value"] is None


def test_unknown_layout_or_truncated_index_cannot_fabricate_a_complete_zero_sample():
    incomplete = row("Example", "27/11/2026", "example")
    check = source.parse_bidv_index(index(incomplete), NOW, DAY)
    assert check["status"] == "partial" and check["candidate_notice_count"] == 0
    with pytest.raises(ValueError, match="unreadable"):
        source.parse_bidv_index(index(incomplete, "tempData.push(item);"), NOW, DAY)
    with pytest.raises(ValueError, match="publication date"):
        source.parse_bidv_index(index(incomplete.replace("27/11/2026", "broken")), NOW, DAY)
    with pytest.raises(ValueError, match="date sorting"):
        source.parse_bidv_index(
            index(row("Old", "30/11/2025", "old"), incomplete), NOW, DAY
        )


def test_live_receipt_replays_without_using_later_publications(tmp_path):
    raw = index(
        row("Future notice", "02/12/2026", "future"),
        row("Chi trả cổ tức", "27/11/2026", "dividend"),
        row("Earlier boundary", "30/11/2025", "old"),
    )

    class Session:
        url = source.BIDV_INDEX
        calls = 0

        def get(self, url, **kwargs):
            assert url == self.url and kwargs["stream"]
            self.calls += 1
            if self.calls > 1:
                raise requests.ConnectionError("source offline")
            return self

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def raise_for_status(self):
            pass

        def iter_content(self, _size):
            yield raw

    provider = Session()
    live = source.load("BID", DAY, tmp_path, now=NOW, session=provider)
    assert live["window_record_count"] == 1
    assert live["newest_eligible_publication"] == "2026-11-27"
    unavailable = source.load("BID", "2026-11-30", tmp_path, now=NOW, session=provider)
    assert unavailable["status"] == "withheld" and provider.calls == 1
    stale = source.load("BID", DAY, tmp_path, now=NOW + timedelta(hours=2), session=provider)
    assert stale["status"] == "cached_source_error" and stale["observed_at"] == live["observed_at"]
    later = source.load("BID", DAY, tmp_path, now=NOW + timedelta(days=1), session=provider)
    assert later == live and provider.calls == 2
