"""Money/credit facts must retain period, scale and historical availability."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
import requests

from desktop import monetary_vietnam as m
from desktop.macro_vietnam import summary, tool

NOW = datetime(2026, 10, 30, 14, tzinfo=ZoneInfo("Asia/Ho_Chi_Minh"))
CREDIT = "Đến ngày 30/9/2026, dư nợ tín dụng toàn hệ thống đạt 12,34 triệu tỷ đồng, tăng 8,76% so với cuối năm 2025 và tăng 10,12% so với cùng kỳ năm 2025."
DEPOSIT = "Đến ngày 20/9/2026, lãi suất tiền gửi bình quân của các giao dịch phát sinh mới ở mức 5,67%/năm."


def html(body=None, published="08/10/2026"):
    return f'<h1>Ngân hàng Nhà nước họp báo kết quả</h1><div class="date_post_core">{published}</div><div class="entry-content"><p>{body or CREDIT + DEPOSIT}</p></div>'


class Response:
    def __init__(self, url, text):
        self.url, self.text, self.content = url, text, text.encode()

    def raise_for_status(self):
        pass


class Session:
    def __init__(self, body=None, failed=False):
        self.headers = {}
        self.calls = []
        self.body = body
        self.failed = failed

    def get(self, url, **kw):
        self.calls.append(url)
        if self.failed:
            raise requests.ConnectionError("offline")
        return Response(url, "<html>Homepage</html>" if url == m.ROOT else html(self.body))


def test_money_units_and_comparison_bases_are_distinct():
    r = m.parse(html(), m.SEED, NOW)["metrics"]
    assert r["vn_credit_stock"]["value"] == 12.34e15
    assert r["vn_credit_ytd"]["value"] == pytest.approx(0.0876)
    assert r["vn_credit_yoy"]["value"] == pytest.approx(0.1012)
    assert r["vn_new_deposit_rate"]["value"] == pytest.approx(0.0567)
    assert r["vn_credit_stock"]["asof"] == "2026-09-30"
    assert r["vn_new_deposit_rate"]["asof"] == "2026-09-20"
    assert "NOT a policy rate" in r["vn_new_deposit_rate"]["formula"]


def test_conflicting_duplicates_are_withheld_not_last_row_wins():
    r = m.parse(html(CREDIT + CREDIT.replace("12,34", "13,34") + DEPOSIT), m.SEED, NOW)
    assert "vn_credit_stock" in r["conflicts"]
    assert "vn_credit_stock" not in r["metrics"]
    assert r["metrics"]["vn_credit_yoy"]["value"] == pytest.approx(0.1012)


@pytest.mark.parametrize(
    "body",
    [
        CREDIT.replace("toàn hệ thống", "của ngân hàng ví dụ"),
        CREDIT.replace("đạt", "phấn đấu đạt"),
        "Dự kiến " + CREDIT,
        CREDIT.replace("2025", "2024"),
        CREDIT.replace("/2026", "/2027"),
    ],
)
def test_bank_target_wrong_base_or_future_period_is_not_system_fact(body):
    assert not m.parse(html(body), m.SEED, NOW)["metrics"]


def test_publication_and_identity_guard():
    with pytest.raises(ValueError, match="Future"):
        m.parse(html(published="01/11/2026"), m.SEED, NOW)
    with pytest.raises(ValueError, match="Untrusted"):
        m.parse(html(), "https://example.invalid/release", NOW)
    with pytest.raises(ValueError, match="schema"):
        m.parse("<h1>Site redesign</h1>", m.SEED, NOW)


def test_current_load_routes_real_tool_and_archives_source(tmp_path):
    session = Session()
    r = m.load("2026-10-30", tmp_path, now=NOW, session=session)
    assert len(session.calls) == 3
    assert session.calls[-1] == m.OCTOBER_CREDIT_BRIEFINGS[0][1]
    assert len(list((tmp_path / "vn-macro/monetary").glob("raw_*.json"))) == 1
    result = json.loads(
        tool({"asof": "2026-10-30", "monetary_releases": r}, "vn_credit_yoy", "2026-10-30")
    )
    assert result["status"] == "available" and result["metric"]["value"] == pytest.approx(0.1012)
    again = Session(failed=True)
    assert m.load("2026-10-30", tmp_path, now=NOW, session=again) == r
    assert not again.calls


def test_historical_run_cannot_fetch_current_article_as_old_vintage(tmp_path):
    session = Session()
    r = m.load("2026-10-29", tmp_path, now=NOW, session=session)
    assert len(session.calls) == 3
    assert session.calls[-1] == m.OCTOBER_CREDIT_BRIEFINGS[0][1]
    assert all(x["value"] is None for x in r["metrics"].values())
    m.load("2026-10-30", tmp_path, now=NOW, session=session)
    tomorrow = NOW.replace(day=31)
    session = Session(failed=True)
    r = m.load("2026-10-30", tmp_path, now=tomorrow, session=session)
    assert r["metrics"]["vn_credit_ytd"]["value"] == pytest.approx(0.0876)
    assert not session.calls


def test_old_observation_is_withheld_even_when_release_is_recent(tmp_path):
    r = m.load(
        "2026-10-30",
        tmp_path,
        now=NOW,
        session=Session((CREDIT + DEPOSIT).replace("/9/2026", "/6/2026")),
    )
    assert all(x["value"] is None and x["status"] == "stale" for x in r["metrics"].values())
    tool = json.loads(m.tool(r, "vn_new_deposit_rate"))
    assert tool["status"] == "stale"
    assert tool["metric"]["last_observation"]["asof"] == "2026-06-20"
    assert tool["metric"]["last_observation"]["value"] > 0


def test_outage_is_missing_not_zero(tmp_path):
    r = m.load("2026-10-30", tmp_path, now=NOW, session=Session(failed=True))
    assert r["warnings"] and not r["releases"]
    assert all(x["value"] is None for x in r["metrics"].values())


def test_cli_summary_does_not_duplicate_canonical_metric_tables(tmp_path):
    data = m.load("2026-10-30", tmp_path, now=NOW, session=Session())
    result = summary({"monetary_releases": data})["monetary_releases"]
    assert "metrics" not in result
    assert all("metrics" not in r for r in result["releases"])
    assert result["sources"] == data["sources"]
    assert data["metrics"]["vn_credit_stock"]["value"] is not None


@pytest.mark.parametrize("difference", [False, True])
def test_historical_briefing_requires_same_value_period_and_dated_witness(tmp_path, difference):
    class PairedSession(Session):
        def get(self, url, **kw):
            self.calls.append(url)
            if url == m.SEED:
                return Response(url, html())
            credit = CREDIT.replace("10,12%", "10,13%") if difference else CREDIT
            return Response(
                url,
                f'<title>NHNN</title><p class="text-2"><span>Cập nhật: 07/10/2026</span></p>'
                f'<div class="chiTietTinBai">{credit} {DEPOSIT}</div>',
            )

    session = PairedSession()
    historical = m.load("2026-10-29", tmp_path, now=NOW, session=session)
    assert len(session.calls) == 3
    assert session.calls[-1] == m.OCTOBER_CREDIT_BRIEFINGS[0][1]
    assert historical["source_basis"] == "cross_checked_dated_briefings"
    yoy = historical["metrics"]["vn_credit_yoy"]
    if difference:
        assert yoy["value"] is None
    else:
        assert yoy["value"] == pytest.approx(0.1012)
        assert yoy["lag_days"] == 29
        assert yoy["corroborating_source"] == m.HISTORICAL_BRIEFINGS[0][3]
        assert yoy["observed_at"].startswith("2026-10-30")
    before_release = m.load("2026-10-07", tmp_path, now=NOW, session=Session(failed=True))
    assert all(row["value"] is None for row in before_release["metrics"].values())
    offline = Session(failed=True)
    assert m.load("2026-10-29", tmp_path, now=NOW, session=offline) == historical
    assert not offline.calls


@pytest.mark.parametrize("difference", [False, True])
def test_october_new_deposit_rate_requires_two_dated_matching_reports(tmp_path, difference):
    november = datetime(2026, 12, 1, 17, tzinfo=NOW.tzinfo)

    class Briefings(Session):
        def get(self, url, **kwargs):
            for i, (published, expected_url, selector) in enumerate(m.OCTOBER_DEPOSIT_BRIEFINGS):
                if url != expected_url:
                    continue
                rate = "6,45" if i and difference else "6,44"
                response = (
                    f'<meta property="article:published_time" content="{published}T09:00:00+07:00">'
                    f'<h1>NHNN</h1><div class="{selector[1:]}"><p>Đến ngày 10/10/2026, '
                    f'lãi suất tiền gửi bình quân của các giao dịch phát sinh mới ở mức {rate}%/năm, '
                    'tăng 1,21 điểm phần trăm so với cuối năm 2025.</p></div>'
                )
                return Response(url, response)
            return super().get(url, **kwargs)

    r = m.load("2026-12-01", tmp_path, now=november, session=Briefings())
    fact = r["metrics"]["vn_new_deposit_rate"]
    if difference:
        assert fact["status"] == "stale" and fact["asof"] == "2026-09-20"
    else:
        assert fact["asof"] == "2026-10-10" and fact["published"] == "2026-10-31"
        assert fact["status"] == "available" and fact["value"] == pytest.approx(0.0644)
        assert fact["lag_days"] == 52 and fact["source_sha256"] != fact["corroborating_sha256"]
        offline = Session(failed=True)
        later = m.load("2026-12-15", tmp_path, now=november.replace(day=15), session=offline)
        stale = later["metrics"]["vn_new_deposit_rate"]
        assert stale["status"] == "stale" and stale["last_observation"] == {"asof": "2026-10-10", "value": fact["value"]}
        assert stale["observed_at"] == fact["observed_at"]
        assert m.OCTOBER_DEPOSIT_BRIEFINGS[1][1] not in offline.calls

@pytest.mark.parametrize("witness_yoy", ["16,73", "16,74"])
def test_october_credit_pair_keeps_exact_amount_and_comparison_bases(tmp_path, witness_yoy):
    now = datetime(2026, 12, 2, 17, tzinfo=NOW.tzinfo)

    class Briefings(Session):
        def get(self, url, **kwargs):
            for i, (published, expected_url, selector) in enumerate(m.OCTOBER_CREDIT_BRIEFINGS):
                if url == expected_url:
                    yoy = witness_yoy if i else "16,73"
                    end = "năm 2025" if i else "năm trước"
                    html = (
                        f'<meta property="article:published_time" content="{published}T10:00:00+07:00">'
                        f'<h1>NHNN</h1><div class="{selector[1:]}"><p>Đến ngày 14/10/2026, '
                        'dư nợ tín dụng đối với nền kinh tế đạt 20.721.583 tỷ đồng, tăng 11,44% '
                        f'so với cuối {end} và tăng {yoy}% so với cùng kỳ.</p></div>'
                    )
                    self.calls.append(url)
                    return Response(url, html)
            return super().get(url, **kwargs)

    provider = Briefings()
    earlier = m.load("2026-10-19", tmp_path, now=now, session=provider)
    assert not earlier.get("october_credit_checked")
    assert not any(url in provider.calls for _, url, _ in m.OCTOBER_CREDIT_BRIEFINGS)
    r = m.load("2026-12-02", tmp_path, now=now, session=provider)
    facts = [r["metrics"][key] for key in ("vn_credit_stock", "vn_credit_ytd", "vn_credit_yoy")]
    if witness_yoy != "16,73":
        assert all(fact["status"] == "stale" and fact["asof"] == "2026-09-30" for fact in facts)
    else:
        assert all(fact["status"] == "available" and fact["asof"] == "2026-10-14" for fact in facts)
        assert [fact["value"] for fact in facts] == pytest.approx([20_721_583_000_000_000, 0.1144, 0.1673])
        assert all(fact["published"] == "2026-10-20" for fact in facts)
