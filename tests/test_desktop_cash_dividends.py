from datetime import date, datetime

import pytest

from desktop.cash_dividends import metrics, parse_notice
from desktop.vietnam import TZ

NOTICE = """
<h3 class="title-category">VHM: Chi trả cổ tức bằng tiền</h3>
<div class="time-newstcph">Cập nhật ngày 19/06/2026 - 09:42:40</div>
<div class="content-category">
Mã chứng khoán: VHM
Mã ISIN: VN000000VHM0
Ngày đăng ký cuối cùng: 30/06/2026
Tỷ lệ thực hiện: 60%/cổ phiếu (01 cổ phiếu được nhận 6.000 đồng)
Ngày thanh toán: 22/07/2026
</div>
"""


@pytest.mark.parametrize("wording", ["được nhận", "nhận được"])
def test_cash_notice_requires_published_matching_entitlement(wording):
    record_date = date(2026, 6, 30)
    cutoff = datetime(2026, 7, 1, tzinfo=TZ)
    notice = NOTICE.replace("được nhận", wording)
    row = parse_notice(notice, "VHM", "VN000000VHM0", record_date, cutoff)
    assert row["cash_vnd_per_eligible_share"] == 6000
    assert row["scheduled_payment_date"] == "2026-07-22"
    assert parse_notice(notice, "VHM", "VN000000VHM0", record_date, datetime(2026, 6, 19, tzinfo=TZ)) is None
    for invalid in [
        notice.replace("VN000000VHM0", "VN000000BSR8"),
        notice.replace("30/06/2026", "29/06/2026"),
        notice.replace("bằng tiền", "bằng cổ phiếu"),
        notice.replace("6.000 đồng", "6.000 đồng; 01 cổ phiếu được nhận 200 đồng"),
    ]:
        with pytest.raises(ValueError):
            parse_notice(invalid, "VHM", "VN000000VHM0", record_date, cutoff)

    row["url"] = "https://vsdc.vn/vi/ad/197086"
    data = {"records": [row], "asof": "2026-07-01", "status": "available"}
    key = "latest_cash_dividend_per_eligible_share"
    assert metrics(data)[key]["value"] == 6000
    assert metrics({**data, "status": "partial"})[key]["value"] is None
    assert metrics({**data, "records": []})[key]["value"] is None


def test_rights_listing_filters_dates_without_assuming_sort_order(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from desktop import cash_dividends

    page = """
    <div id="divlistArticlesTCPH_THQ"><table><tbody>
      <tr><td>1</td><td>01/05/2024</td><td><a href="/ad/123">VHM: Cổ tức bằng tiền</a></td></tr>
      <tr><td>2</td><td>30/06/2026</td><td><a href="/ad/197086">VHM: Chi trả cổ tức bằng tiền</a></td></tr>
      <tr><td>3</td><td>01/06/2026</td><td><a href="/ad/124">VHM: Chi trả cổ tức bằng cổ phiếu</a></td></tr>
    </tbody></table></div>
    """
    monkeypatch.setattr(cash_dividends, "fetch_registry", lambda *_: ("https://vsdc.vn/vi/s-detail/6951", page))
    monkeypatch.setattr(cash_dividends, "parse", lambda *_: {"isin": "VN000000VHM0"})
    calls = []

    def get(url, **kwargs):
        calls.append(url)
        return SimpleNamespace(
            url=url, content=NOTICE.encode(), text=NOTICE, raise_for_status=lambda: None,
        )

    observed = datetime(2026, 7, 1, 10, tzinfo=TZ)
    data = cash_dividends.load("VHM", "2026-07-01", tmp_path, now=observed, session=SimpleNamespace(get=get))
    assert calls == ["https://vsdc.vn/ad/197086", "https://vsdc.vn/ad/124"]
    assert data["status"] == "available"
    assert data["records"][0]["cash_vnd_per_eligible_share"] == 6000
    assert data["stock_rights"]["unverified_record_dates"] == ["2026-06-01"]
    assert cash_dividends.rebase_entitlements(
        data["records"], {"registration_history": []}, data["stock_rights"], "2026-07-01",
    ) == (6000, None)


def test_partial_rights_listing_retains_individually_verified_notices(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import requests

    from desktop import cash_dividends

    page = """
    <div id="divlistArticlesTCPH_THQ"><table><tbody>
      <tr><td>1</td><td>30/06/2026</td><td><a href="/ad/197086">VHM: Chi trả cổ tức bằng tiền</a></td></tr>
    </tbody></table><span id="next">›</span></div>
    """
    monkeypatch.setattr(cash_dividends, "parse", lambda *_: {"isin": "VN000000VHM0"})

    def get(url, **kwargs):
        assert url == "https://vsdc.vn/ad/197086"
        return SimpleNamespace(url=url, content=NOTICE.encode(), text=NOTICE, raise_for_status=lambda: None)

    def post(url, **kwargs):
        assert kwargs["json"]["CurrentPage"] == 2
        raise requests.HTTPError("Source unavailable")

    data = cash_dividends.load(
        "VHM", "2026-07-01", tmp_path, now=datetime(2026, 7, 1, 10, tzinfo=TZ),
        session=SimpleNamespace(get=get, post=post),
        issuer_page=lambda *_: ("https://vsdc.vn/vi/s-detail/6951", page),
    )
    row, = data["records"]
    assert row["cash_vnd_per_eligible_share"] == 6000
    assert data["listing_pages_reviewed"] == 1 and data["status"] == "partial"
    assert data["stock_rights"]["status"] == data["upcoming_stock_rights"]["status"] == "partial"
    assert "page 2 unavailable" in data["warnings"][0]
    assert metrics(data)["latest_cash_dividend_per_eligible_share"]["value"] is None


def test_announced_stock_right_stays_out_of_realized_share_basis(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from desktop import cash_dividends

    title = "BID: Phát hành cổ phiếu để chi trả cổ tức từ nguồn lợi nhuận năm 2023"
    page = f"""
    <div id="divlistArticlesTCPH_THQ"><table><tbody>
      <tr><td>1</td><td>09/12/2026</td><td><a href="/ad/203357">{title}</a></td></tr>
    </tbody></table></div>
    """
    notice = f"""
    <h3 class="title-category">{title}</h3>
    <div class="time-newstcph">Cập nhật ngày 01/12/2026 - 09:53:38</div>
    <div class="content-category">
    Mã chứng khoán: BID Mã ISIN: VN000000BID9 Ngày đăng ký cuối cùng: 09/12/2026
    Tỷ lệ thực hiện: 100:17,9636
    </div>
    """
    monkeypatch.setattr(cash_dividends, "fetch_registry", lambda *_: ("https://vsdc.vn/vi/s-detail/2015", page))
    monkeypatch.setattr(cash_dividends, "parse", lambda *_: {"isin": "VN000000BID9"})

    def get(url, **kwargs):
        return SimpleNamespace(url=url, content=notice.encode(), text=notice, raise_for_status=lambda: None)

    observed = datetime(2026, 12, 2, 21, tzinfo=TZ)
    session = SimpleNamespace(get=get)
    data = cash_dividends.load("BID", "2026-12-02", tmp_path, now=observed, session=session)
    upcoming = data["upcoming_stock_rights"]
    assert upcoming["status"] == "available"
    row, = upcoming["records"]
    assert row["issued"] / row["held"] == pytest.approx(0.179636)
    assert row["record_date"] == "2026-12-09"
    assert data["status"] == "empty_sample" and not data["records"] and not data["stock_rights"]["records"]
    historical = cash_dividends.load("BID", "2026-11-30", tmp_path, now=observed, session=session)
    assert historical["upcoming_stock_rights"]["status"] == "empty_sample"
    assert historical["upcoming_stock_rights"]["records"] == []


def test_ordinary_bonus_issue_is_retained_without_cash_dividends(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from desktop import cash_dividends

    title = "VIC: Thực hiện quyền nhận cổ phiếu phát hành để tăng vốn cổ phần từ nguồn vốn chủ sở hữu"
    listing = f"""
    <div id="divlistArticlesTCPH_THQ"><table><tbody>
      <tr><td>1</td><td>08/12/2025</td><td><a href="/vi/ad1/189626">{title}</a></td></tr>
    </tbody></table></div>
    """
    notice = f"""
    <h3 class="title-category">{title}</h3>
    <div class="time-newstcph">Cập nhật ngày 28/11/2025 - 17:09:01</div>
    <div class="content-category">
    Mã chứng khoán: VIC Mã ISIN: VN000000VIC9 Ngày đăng ký cuối cùng: 08/12/2025
    Tỷ lệ thực hiện: + Đối với cổ phiếu phổ thông: 1:1 (1 cổ phiếu được nhận 1 cổ phiếu mới)
    + Đối với cổ phiếu ưu đãi: Không thuộc đối tượng được thực hiện quyền đợt này.
    </div>
    """
    monkeypatch.setattr(cash_dividends, "fetch_registry", lambda *_: ("https://vsdc.vn/vi/s-detail/535", listing))
    monkeypatch.setattr(cash_dividends, "parse", lambda *_: {"isin": "VN000000VIC9"})

    def get(url, **kwargs):
        assert url == "https://vsdc.vn/vi/ad1/189626"
        return SimpleNamespace(url=url, content=notice.encode(), text=notice, raise_for_status=lambda: None)

    observed = datetime(2026, 12, 2, 21, tzinfo=TZ)
    data = cash_dividends.load("VIC", "2026-12-02", tmp_path, now=observed, session=SimpleNamespace(get=get))
    rights = data["stock_rights"]
    row, = rights["records"]
    assert rights["status"] == "available" and not rights["warnings"]
    assert (row["held"], row["issued"], row["eligible_share_class"]) == (1, 1, "ordinary")
    assert row["capitalization"] and row["record_date"] == "2025-12-08"
    assert data["status"] == "empty_sample" and "balance_notice" not in rights
    assert cash_dividends.trailing_yield(data, {}, {}, {})["value"] is None


def test_cash_archive_keeps_last_dated_amount_separate_from_verified_empty_window(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from desktop import cash_dividends

    ticker, source, day = "VIC", "https://vsdc.vn/vi/s-detail/535", "2026-12-03"
    title = "VIC:Trả cổ tức năm 2013 bằng tiền"
    body = f"""
    <div id="divlistArticlesTCPH_THQ"><table><tbody>
      <tr><td>1</td><td>08/08/2014</td><td><a href="/ad/21924">{title}</a></td></tr>
    </tbody></table></div>
    """
    notice = f"""
    <h3 class="title-category">{title}</h3>
    <div class="time-newstcph">Cập nhật ngày 28/07/2014 - 00:00:00</div>
    <div class="content-category">
    Mã chứng khoán: VIC Mã ISIN: VN000000VIC9 Ngày đăng ký cuối cùng: 08/08/2014
    Tỷ lệ thực hiện: 21,49%/cổ phiếu (01 cổ phiếu được nhận 2.149 đồng)
    Thời gian thực hiện: 20/8/2014
    </div>
    """
    monkeypatch.setattr(cash_dividends, "parse", lambda *_: {"isin": "VN000000VIC9"})

    def get(url, **kwargs):
        assert url == "https://vsdc.vn/ad/21924"
        return SimpleNamespace(url=url, content=notice.encode(), text=notice, raise_for_status=lambda: None)

    data = cash_dividends.load(
        ticker, day, tmp_path, now=datetime(2026, 12, 3, 16, tzinfo=TZ),
        session=SimpleNamespace(get=get), issuer_page=lambda *_: (source, body),
    )
    assert cash_dividends.observed_empty_sample(data)
    assert data["records"] == []
    history = data["latest_historical_cash"]
    assert history["status"] == "verified" and history["scheduled_payment_date"] == "2014-08-20"
    metric = cash_dividends.metrics(data)["latest_cash_dividend_per_eligible_share"]
    assert metric["value"] == 2149 and metric["asof"] == "2014-08-08"
    registry, shares = {"registration_history": [{"date": "2025-12-08"}]}, {"verified": True}
    close = {"status": "anchored", "date": day, "observed_close_vnd": 236000}
    assert cash_dividends.trailing_yield(data, registry, shares, close)["value"] == 0
    for invalid in (
        {**data, "warnings": ["Partial listing"]},
        {**data, "observed_at": "2026-12-04T12:00:00+07:00"},
        {**data, "listing_coverage": {**data["listing_coverage"], "terminal_page_reached": False}},
        {**data, "listing_coverage": {**data["listing_coverage"], "cash_candidates_in_window": 1}},
    ):
        assert cash_dividends.trailing_yield(invalid, registry, shares, close)["value"] is None
    assert cash_dividends.trailing_yield(data, registry, shares, {**close, "status": "unverified"})["value"] is None
    assert cash_dividends.load(
        ticker, day, tmp_path, now=datetime(2026, 12, 10, 16, tzinfo=TZ), session=object(),
    ) == data


@pytest.mark.parametrize("repeat_last", [False, True])
def test_rights_history_scans_past_five_pages_and_detects_a_repeat(tmp_path, monkeypatch, repeat_last):
    from types import SimpleNamespace

    from desktop import cash_dividends

    def page(i):
        next_button = '<span id="next">&gt;</span>' if i < 7 else ""
        return (
            '<div id="divlistArticlesTCPH_THQ"><table><tbody>'
            f'<tr><td>1</td><td>01/06/2026</td><td><a href="/ad/{i}">VIC: Quyền {i}</a></td></tr>'
            f'</tbody></table>{next_button}</div>'
        )

    monkeypatch.setattr(cash_dividends, "fetch_registry", lambda *_: ("https://vsdc.vn/vi/s-detail/535", page(1)))
    monkeypatch.setattr(cash_dividends, "parse", lambda *_: {"isin": "VN000000VIC9"})
    requested = []

    def post(url, json, **kwargs):
        i = json["CurrentPage"]
        requested.append(i)
        fragment = page(6 if repeat_last and i == 7 else i)
        return SimpleNamespace(url=url, content=fragment.encode(), text=fragment, raise_for_status=lambda: None)

    slot = datetime(2026, 7, 1, 10, tzinfo=TZ)
    result = cash_dividends.load("VIC", "2026-07-01", tmp_path, now=slot, session=SimpleNamespace(post=post))
    assert requested == [2, 3, 4, 5, 6, 7]
    assert result["listing_pages_reviewed"] == result["listing_rows_reviewed"] == (6 if repeat_last else 7)
    assert result["status"] == ("partial" if repeat_last else "empty_sample")
    assert result["records"] == []


def test_trailing_yield_requires_stable_share_count_and_same_day_anchored_close():
    from desktop.cash_dividends import trailing_yield

    notice = {"record_date": "2026-06-30", "scheduled_payment_date": "2026-07-22",
              "cash_vnd_per_eligible_share": 300}
    data = {"asof": "2026-11-11", "status": "available", "records": [notice]}
    registry = {"registration_history": [{"date": "2025-11-13", "change": 1_000_000},
                                         {"date": "2026-08-01", "change": 0}]}
    proof = {"verified": True}
    close = {"status": "anchored", "date": "2026-11-11", "observed_close_vnd": 25_300}
    assert trailing_yield(data, registry, proof, close)["value"] == pytest.approx(300 / 25_300)
    assert trailing_yield(data, registry, proof, {**close, "date": "2026-11-10"})["value"] is None
    assert trailing_yield(data, registry, {}, close)["value"] is None
    assert trailing_yield({**data, "records": [notice, notice]}, registry, proof, close)["value"] is None
    registry["registration_history"][1]["change"] = 1_000_000
    withheld = trailing_yield(data, registry, proof, close)
    assert withheld["value"] is None and "do not match" in withheld["formula"]


@pytest.mark.parametrize("fault", [None, "registration", "cash_right", "stock_right", "wrong_quote", "future"])
def test_trailing_yield_can_use_latest_completed_close_with_separate_dates(fault):
    from desktop.cash_dividends import trailing_yield

    cash = {"record_date": "2026-08-05", "scheduled_payment_date": "2026-08-20",
            "cash_vnd_per_eligible_share": 1200}
    data = {"asof": "2026-12-03", "status": "available", "records": [cash]}
    registry = {"status": "available", "registered_shares": 1000, "latest_registration_date": "2026-01-01",
                "registration_history": [{"date": "2026-01-01", "change": 1000}]}
    proof = {"verified": True, "registered_shares": 1000}
    quote_day = "2026-12-02"
    price = {"status": "anchored", "date": quote_day, "observed_close_vnd": 30_650}
    if fault == "registration":
        registry["latest_registration_date"] = data["asof"]
    elif fault == "cash_right":
        cash.update(record_date=data["asof"], scheduled_payment_date=data["asof"])
    elif fault == "stock_right":
        data["stock_rights"] = {"records": [{"record_date": data["asof"]}]}
    elif fault == "wrong_quote":
        price["date"] = "2026-12-01"
    elif fault == "future":
        quote_day = price["date"] = "2026-12-04"
    result = trailing_yield(data, registry, proof, price, quote_date=quote_day)
    if fault:
        assert result["value"] is result["price_date"] is None
    else:
        assert result["value"] == pytest.approx(1200 / 30_650)
        assert result["asof"] == "2026-12-03" and result["price_date"] == "2026-12-02"
        assert "window ends 2026-12-03" in result["formula"]


def test_stock_dividend_rebases_only_when_registered_change_matches_notice():
    from desktop.cash_dividends import trailing_yield

    raw = NOTICE.replace("bằng tiền", "bằng cổ phiếu").replace(
        "Tỷ lệ thực hiện: 60%/cổ phiếu (01 cổ phiếu được nhận 6.000 đồng)",
        "Tỷ lệ thực hiện: 1:1 (Người sở hữu 01 cổ phiếu được nhận 01 cổ phiếu mới)",
    ).replace("30/06/2026", "07/08/2026")
    cutoff = datetime(2026, 11, 10, 23, tzinfo=TZ)
    notice = parse_notice(raw, "VHM", "VN000000VHM0", date(2026, 8, 7), cutoff, stock=True)
    assert (notice["held"], notice["issued"]) == (1, 1)
    event = {"date": "2026-08-25", "change": 4_107_412_004, "reason": "Trả cổ tức bằng cổ phiếu"}
    balance = {"notice_registration_change": event, "notice_published": "2026-08-25T15:24:39+07:00"}
    rights = {"records": [notice], "balance_notice": balance}
    cash = {"record_date": "2026-06-30", "scheduled_payment_date": "2026-07-22",
            "cash_vnd_per_eligible_share": 6000}
    data = {"asof": "2026-11-10", "status": "available", "records": [cash], "stock_rights": rights}
    registry = {"registration_history": [event], "registered_shares": 8_214_824_008}
    close = {"status": "anchored", "date": "2026-11-10", "observed_close_vnd": 62_000}
    metric = trailing_yield(data, registry, {"verified": True}, close)
    assert metric["value"] == pytest.approx(3000 / 62000)
    assert "3000 VND/share" in metric["formula"]
    for corrupt in [
        {"records": [notice]},
        {**rights, "records": [{**notice, "issued": 2}]},
        {**rights, "balance_notice": {**balance, "notice_published": "2026-11-12T00:00:00+07:00"}},
    ]:
        assert trailing_yield({**data, "stock_rights": corrupt}, registry, {"verified": True}, close)["value"] is None
    transition_cash = {**cash, "record_date": "2026-08-10"}
    assert trailing_yield({**data, "records": [cash, transition_cash]}, registry, {"verified": True}, close)["value"] is None


def test_proportional_capitalization_requires_explicit_rounding_and_register_match():
    from desktop.cash_dividends import rebase_entitlements

    raw = NOTICE.replace(
        "Chi trả cổ tức bằng tiền",
        "Phát hành cổ phiếu để tăng vốn cổ phần từ nguồn vốn chủ sở hữu",
    ).replace(
        "Tỷ lệ thực hiện: 60%/cổ phiếu (01 cổ phiếu được nhận 6.000 đồng)",
        "Tỷ lệ thực hiện: 100:6,8433 (cổ phiếu). Làm tròn xuống đến hàng đơn vị, phần lẻ bị hủy bỏ.",
    )
    notice = parse_notice(
        raw, "VHM", "VN000000VHM0", date(2026, 6, 30), datetime(2026, 10, 1, tzinfo=TZ), stock=True,
    )
    assert notice["issued"] / notice["held"] == pytest.approx(0.068433)
    event = {
        "date": "2026-07-25", "change": 498_164_263,
        "reason": "Phát hành cổ phiếu để tăng vốn điều lệ từ nguồn vốn chủ sở hữu",
    }
    registry = {"registration_history": [event], "registered_shares": 7_778_229_473}
    balance = {"notice_registration_change": event, "notice_published": "2026-07-27T10:00:00+07:00"}
    rows = [{"record_date": "2026-06-25", "cash_vnd_per_eligible_share": 450}]
    rights = {"records": [notice], "balance_notice": balance}
    amount, factor = rebase_entitlements(rows, registry, rights, "2026-10-01")
    assert factor == pytest.approx(7_280_065_210 / 7_778_229_473)
    assert amount == pytest.approx(450 * factor)
    for wrong_notice in (
        {**notice, "fractional_round_down": False},
        {**notice, "issued": 60_000},
    ):
        with pytest.raises(ValueError, match="ratio"):
            rebase_entitlements(rows, registry, {**rights, "records": [wrong_notice]}, "2026-10-01")
