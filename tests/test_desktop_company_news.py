import json
from datetime import datetime

import pytest
import requests
from bs4 import BeautifulSoup

from desktop import company_news as news


def at(value):
    return datetime.fromisoformat(value).replace(tzinfo=news.TZ)


def test_cafef_scoped_to_ticker_and_cutoff(monkeypatch):
    html = '''<input id="hdSymbol" value="VIC"/><div id="divEvents"><ul>
    <li><span class="timeTitle">03/12/2026 16:20</span><a class="docnhanhTitle" href="/future-1.chn">Future</a></li>
    <li><span class="timeTitle">27/11/2026 10:00</span><a class="docnhanhTitle" href="/article-42.chn?utm_source=du-lieu">Article</a></li>
    <li><span class="timeTitle">25/11/2026 12:00</span><a class="docnhanhTitle" href="/old-1.chn">Older</a></li>
    </ul></div>'''
    monkeypatch.setattr(news, "read", lambda *_: (BeautifulSoup(html, "html.parser"), {"sha256": "source"}))
    rows, receipt = news.cafef_news(None, "VIC", "2026-11-26", at("2026-12-03T14:00:00"))
    assert receipt["rows_scanned"] == 3 and receipt["reached_window_start"]
    row, = rows
    assert row["url"] == "https://cafef.vn/article-42.chn" and row["headline"] == "Article"
    with pytest.raises(ValueError, match="ticker mismatch"):
        news.cafef_news(None, "PVS", "2026-11-26", at("2026-12-03T14:00:00"))


def test_vinfast_related_deal_validates_byline_amount_and_cutoff():
    url = news.PRN + "/news-releases/announcement-1234.html"
    info = {"@type": "NewsArticle", "mainEntityOfPage": {"@id": url},
            "headline": "VINFAST ANNOUNCES ACQUISITION OF MANUFACTURING FACILITY IN MEXICO",
            "datePublished": "2026-11-30T16:28:00Z", "dateModified": "2026-11-30T16:29:00Z"}
    html = (f'<script type="application/ld+json">{json.dumps(info)}</script>'
            '<div class="swaping-class-left"><a href="/news/vinfast/">VinFast</a></div>'
            '<section class="release-body">COMPAS stock purchase agreement for approximately US$370 million. '
            'The transaction is expected to close in the first quarter of 2027, subject to approval.</section>')
    page = BeautifulSoup(html, "html.parser")
    expected = at("2026-11-30T23:28:00")
    row = news.vinfast_article(page, url, expected, at("2026-12-03T14:00:00"))
    deal = row["announced_acquisition"]
    assert row["subject"] == "VinFast" and row["published"] == expected.isoformat()
    assert deal["announced_consideration_usd_approx"] == 370_000_000
    assert deal["expected_close_period"] == "2027-Q1" and "subject_to" in deal["status"]
    assert news.vinfast_article(page, url, expected, expected) is None
    with pytest.raises(ValueError, match="byline"):
        page.select_one(".swaping-class-left a").string = "Other"
        news.vinfast_article(page, url, expected, at("2026-12-03T14:00:00"))


def test_empty_vietcap_sample_can_keep_dated_news_without_claiming_all_sources_worked(monkeypatch):
    records = [{"url": "https://cafef.vn/article.chn", "published": "2026-11-28T11:00:00+07:00"}]
    receipt = {"label": "CafeF", "pages_received": 1, "rows_scanned": 1,
               "reached_window_start": True, "sources": [], "warnings": []}
    monkeypatch.setattr(news, "cafef_news", lambda *_: (records, dict(receipt)))

    def unavailable(*_):
        raise ValueError("Source unavailable")

    monkeypatch.setattr(news, "vinfast_news", unavailable)
    coverage = {"start_date": "2026-11-26", "article_limit": 1, "status": "empty_sample",
                "pages_received": 1, "raw_rows_received": 0, "limit_reached": False}
    items, merged, _ = news.supplement(None, "VIC", at("2026-12-03T14:00:00"), [], coverage)
    assert items == records and merged["items_retained"] == 1
    assert merged["pages_received"] == 2 and merged["status"] == "partial"
    assert merged["supplemental_sources"][1]["pages_received"] == 0


def test_vinfast_index_deduplicates_translation_and_same_title_edition(monkeypatch):
    translated, english = next(iter(news.TRANSLATED_HEADLINES.items()))
    index = BeautifulSoup('<h1>News from VinFast<small>Listing description</small></h1>' + ''.join(
        f'<div class="newsCards"><a class="newsreleaseconsolidatelink" href="/news-releases/notice-{i}.html">'
        f'<h3><small>{date}</small>{title}</h3></a></div>' for i, (date, title) in enumerate((
            ("Dec 01, 2026, 12:33 ET", english), ("Dec 01, 2026, 11:30 ET", translated),
            ("Nov 30, 2026, 11:28 ET", english), ("Nov 20, 2026, 10:00 ET", "Older announcement"),
        ))), "html.parser")
    calls = []

    def read(_session, url, _label):
        calls.append(url)
        return index if url.endswith(news.VINFAST_PATH) else None, {}

    monkeypatch.setattr(news, "read", read)
    monkeypatch.setattr(news, "vinfast_article", lambda _page, url, stamp, _cutoff: {"url": url, "published": stamp.isoformat()})
    items, receipt = news.vinfast_news(None, "2026-11-26", at("2026-12-03T14:00:00"), 20)
    assert len(calls) == 2 and receipt["rows_scanned"] == 4
    assert items == [{"url": news.PRN + "/news-releases/notice-2.html", "published": "2026-11-30T23:28:00+07:00"}]


def test_news_timeout_reuses_the_same_window_observation_and_marks_partial(tmp_path, monkeypatch):
    row = {"url": "https://cafef.vn/article.chn", "published": "2026-11-28T11:00:00+07:00"}
    receipt = {"label": "CafeF", "pages_received": 1, "rows_scanned": 1,
               "reached_window_start": True, "sources": [], "warnings": []}
    path = tmp_path / "vn-company-news" / "BID" / "2026-12-03-2026-11-26-20-cafef.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"records": [row], "receipt": receipt, "observed_at": "2026-12-03T10:00:00+07:00"}))
    attempts = []

    def timeout(*args):
        attempts.append(args)
        raise requests.ReadTimeout()

    monkeypatch.setattr(news, "cafef_news", timeout)
    coverage = {"start_date": "2026-11-26", "article_limit": 20, "status": "empty_sample",
                "pages_received": 1, "raw_rows_received": 0, "limit_reached": False}
    items, merged, _ = news.supplement(None, "BID", at("2026-12-03T15:00:00"), [], coverage, cache_dir=tmp_path)
    source, = merged["supplemental_sources"]
    assert len(attempts) == 2 and items == [row] and merged["status"] == "partial"
    assert source["cached_observed_at"] == "2026-12-03T10:00:00+07:00" and "ReadTimeout" in source["warnings"]


def test_bid_disclosure_needs_matching_feed_day_headline_and_pdf(tmp_path, monkeypatch):
    from desktop import issuer_governance

    row = {"id": 12264603, "published": "2026-12-15T14:12:35",
           "headline": "BID: CBTT giao dịch với bên có liên quan BIDC"}
    seen = []

    def reject(doc, *args, **kwargs):
        seen.append(doc)
        raise ValueError("edition changed")

    monkeypatch.setattr(issuer_governance, "verified_document", reject)
    load = news.bid_disclosures
    assert not list(load([row], "2026-12-14", tmp_path))
    assert not list(load([{**row, "headline": "Other"}], "2026-12-15", tmp_path))
    assert not list(load([{**row, "published": "2026-12-14"}], "2026-12-15", tmp_path))
    assert seen == []
    assert not list(load([row], "2026-12-15", tmp_path))
    assert len(seen) == 1 and "issuer_detail" not in row
    monkeypatch.setattr(issuer_governance, "verified_document", lambda *args, **kwargs: None)
    receipt, = load([row], "2026-12-15", tmp_path)
    assert row["url"] == receipt["url"] + "#page=1"
    assert row["issuer_detail"]["event_type"] == "related_party_transaction"
    assert row["issuer_detail"]["figures"] == {}
