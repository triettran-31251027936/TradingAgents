"""Actual SDMX semantics, observation vintages, units, offline reuse and routing."""

import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
import requests

from desktop import macro_vietnam as m

TZ = ZoneInfo("Asia/Ho_Chi_Minh")
NOW = datetime(2026, 10, 30, 12, tzinfo=TZ)


def xml(kind="cpi", mult="3", duplicate=False, prepared="2026-07-04T00:00:00Z"):
    if kind == "cpi":
        series = '<Series REF_AREA="VN" INDICATOR="PCPI_IX" FREQ="M" BASE_PER="2019" UNIT_MULT="0"><Obs TIME_PERIOD="2025-08" OBS_VALUE="110"/><Obs TIME_PERIOD="2025-09" OBS_VALUE="111"/><Obs TIME_PERIOD="2026-08" OBS_VALUE="115.5"/><Obs TIME_PERIOD="2026-09" OBS_VALUE="116.55"/><Obs TIME_PERIOD="2026-11" OBS_VALUE="999"/></Series>'
    elif kind == "gdp":
        series = '<Series REF_AREA="VN" INDICATOR="NGDP_PA_XDC" FREQ="A" BASE_PER="_Z" UNIT_MULT="9"><Obs TIME_PERIOD="2025" OBS_VALUE="800"/></Series><Series REF_AREA="VN" INDICATOR="NGDP_PA_XDC" FREQ="Q" BASE_PER="_Z" UNIT_MULT="9"><Obs TIME_PERIOD="2026-Q3" OBS_VALUE="220"/></Series><Series REF_AREA="VN" INDICATOR="NGDP_R_PA_XDC" FREQ="Q" BASE_PER="2020" UNIT_MULT="9"/><Series REF_AREA="VN" INDICATOR="NGDP_R_PA_XDC" FREQ="Q" BASE_PER="2010" UNIT_MULT="9"><Obs TIME_PERIOD="2025-Q3" OBS_VALUE="100"/><Obs TIME_PERIOD="2026-Q3" OBS_VALUE="110"/></Series>'
    elif kind == "iip":
        series = '<Series REF_AREA="VN" INDICATOR="AIP_ISIC4_IX" FREQ="M" BASE_PER="2015" UNIT_MULT="0"><Obs TIME_PERIOD="2025-09" OBS_VALUE="200"/><Obs TIME_PERIOD="2026-08" OBS_VALUE="210"/><Obs TIME_PERIOD="2026-09" OBS_VALUE="220"/></Series>'
    else:
        series = "".join(
            f'<Series REF_AREA="VN" INDICATOR="{code}" FREQ="Q" UNIT_MULT="{mult}"><Obs TIME_PERIOD="2026-Q1" OBS_VALUE="{v}"/><Obs TIME_PERIOD="2026-Q2" OBS_VALUE="{v}"/></Series>'
            for code, v in [
                ("LLF_PE_NUM", "53787.5"),
                ("LE_PE_NUM", "52681.972"),
                ("LUR_PT", "2.23189"),
                ("LUR15O_PT", "8.67088"),
                ("LEU_PT", "1.62046"),
            ]
        )
    series = series.replace('REF_AREA="VN"', 'DATA_DOMAIN="' + m.DOMAINS[kind] + '" REF_AREA="VN"')
    return (
        "<StructureSpecificData><Header><Prepared>"
        + prepared
        + "</Prepared></Header><DataSet>"
        + series
        + (series if duplicate else "")
        + "</DataSet></StructureSpecificData>"
    ).encode()


class Response:
    def __init__(self, raw):
        self.raw = raw

    def raise_for_status(self):
        pass

    def iter_content(self, _):
        yield self.raw

    def close(self):
        pass


class Session:
    def __init__(self, error=False):
        self.headers = {}
        self.calls = 0
        self.error = error

    def get(self, url, **kwargs):
        if url in m.WORKBOOKS.values():
            raise requests.ConnectionError("No workbook in this SDMX fixture")
        self.calls += 1
        if self.error:
            raise requests.ConnectionError("test offline")
        return Response(xml(next(kind for kind, name in m.FILES.items() if name in url)))


def test_verified_nsdp_edition_fills_missing_series_when_api_is_down(tmp_path, monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda *_: None)
    before = datetime(2026, 12, 4, 8, 39, tzinfo=TZ)
    after = datetime(2026, 12, 4, 10, tzinfo=TZ)
    session = Session(error=True)
    assert not m.load("2026-12-04", tmp_path, now=before, session=session)["series"]["vn_real_gdp"]["latest"]
    assert not m.load("2026-12-03", tmp_path, now=after, session=session)["series"]["vn_real_gdp"]["latest"]

    result = m.load("2026-12-04", tmp_path, now=after, session=session)
    series = result["series"]
    assert all(series[alias]["source_basis"] == m.ARCHIVE_BASIS for alias in m.SERIES)
    assert series["vn_cpi"]["base_period"] == "2024"
    assert series["vn_iip"]["latest"]["period"] == "2026-09"
    assert series["vn_iip"]["withheld_observations"]
    assert series["vn_iip"]["status"] == "stale"
    assert series["vn_real_gdp"]["base_period"] == "2020"
    assert series["vn_real_gdp_yoy"]["latest"]["value"] == pytest.approx(9.94798849758849)
    assert series["vn_labor_force"]["latest"]["attributes"]["preliminary"]
    assert m.metrics(result)["vn_unemployment"]["value"] == pytest.approx(0.0221782)
    assert len([row for row in result["sources"] if row["status"] == "bundled_archive"]) == 5
    assert any(row["status"] == "unavailable" for row in result["sources"])

    live = m.load("2026-12-04", tmp_path, now=after, session=Session())
    assert live["series"]["vn_real_gdp"]["base_period"] == "2010"
    assert not any(row["status"] == "bundled_archive" for row in live["sources"])


def test_verified_nsdp_edition_rejects_altered_archive(tmp_path, monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda *_: None)
    invalid = tmp_path / "altered.json"
    invalid.write_bytes(m.VERIFIED_ARCHIVE.read_bytes() + b"\n")
    monkeypatch.setattr(m, "VERIFIED_ARCHIVE", invalid)
    result = m.load("2026-12-04", tmp_path, now=datetime(2026, 12, 4, 10, tzinfo=TZ), session=Session(error=True))
    assert not result["series"]["vn_real_gdp"]["latest"]
    assert "Verified NSDP archive unavailable: ValueError" in result["warnings"]


def test_scale_counts_and_keep_percentage_not_1000_times_larger(tmp_path, monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda *_: None)
    result = m.load("2026-10-30", tmp_path, now=NOW, session=Session())
    metrics = m.metrics(result)
    assert metrics["vn_labor_force"]["value"] == 53787500
    assert metrics["vn_unemployment"]["value"] == pytest.approx(0.0223189)
    assert metrics["vn_underemployment"]["value"] == pytest.approx(0.0162046)
    assert metrics["vn_cpi_yoy"]["value"] == pytest.approx(0.05)
    assert metrics["vn_cpi_yoy"]["unit"] == "fraction"
    assert result["series"]["vn_unemployment"]["dimensions"]["UNIT_MULT"] == "3"
    assert result["series"]["vn_unemployment"]["unit_multiplier_applied"] == 1
    assert result["series"]["vn_unemployment"]["warnings"]
    assert result["series"]["vn_cpi"]["latest"]["period"] == "2026-09"


def test_stale_period_is_not_presented_as_current(tmp_path, monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda *_: None)
    result = m.load("2026-10-30", tmp_path, now=NOW, session=Session())
    labor = result["series"]["vn_unemployment"]
    assert labor["status"] == "stale" and labor["age_days"] == 122
    assert "stale" in " ".join(result["warnings"])
    assert m.metrics(result)["vn_unemployment"]["asof"] == "2026-06-30"


def test_historical_file_without_official_metadata_is_withheld(tmp_path, monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda *_: None)
    session = Session()
    result = m.load("2026-10-29", tmp_path, now=NOW, session=session)
    assert session.calls == len(m.FILES)
    assert all(row["value"] is None for row in m.metrics(result).values())
    assert result["series"]["vn_cpi"]["status"] == "withheld"


def test_archive_reuses_only_vintage_observed_by_analysis_date(tmp_path, monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda *_: None)
    old = m.load("2026-10-29", tmp_path, now=NOW - timedelta(days=1), session=Session())
    session = Session(error=True)
    historical = m.load("2026-10-29", tmp_path, now=NOW, session=session)
    assert session.calls == 0
    assert historical["series"]["vn_cpi"]["latest"] == old["series"]["vn_cpi"]["latest"]
    assert historical["series"]["vn_cpi"]["first_observed_at"].startswith("2026-10-29")


def test_six_hour_cache_and_error_preserve_original_retrieval_time(tmp_path, monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda *_: None)
    first = m.load("2026-10-30", tmp_path, now=NOW, session=Session())
    session = Session(error=True)
    m.load("2026-10-30", tmp_path, now=NOW + timedelta(minutes=10), session=session)
    assert session.calls == 0
    failed = m.load("2026-10-30", tmp_path, now=NOW + timedelta(hours=7), session=session)
    assert session.calls == 8  # Four SDMX endpoints, one retry per connection failure.
    assert failed["series"]["vn_cpi"]["retrieved_at"] == first["series"]["vn_cpi"]["retrieved_at"]
    assert failed["series"]["vn_cpi"]["source_connection_status"] == "cached_source_error"


def test_offline_no_cache_returns_missing_not_fake_zero(tmp_path, monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda *_: None)
    result = m.load("2026-10-30", tmp_path, now=NOW, session=Session(error=True))
    assert all(row["value"] is None for row in m.metrics(result).values())
    assert result["warnings"]


@pytest.mark.parametrize(
    "raw",
    [
        b'<!DOCTYPE a [<!ENTITY x "bad">]><StructureSpecificData/>',
        b"<html/>",
        xml(duplicate=True),
        xml(prepared="2026-11-01T00:00:00Z"),
    ],
)
def test_invalid_ambiguous_or_future_sdmx_rejected(raw):
    with pytest.raises(ValueError):
        m.parse_xml(raw, NOW.date(), NOW)


def test_annual_and_quarter_month_ends_are_not_mixed():
    assert str(m.period_end("2024-02", "M")) == "2024-02-29"
    assert str(m.period_end("2026-Q2", "Q")) == "2026-06-30"
    assert str(m.period_end("2026", "A")) == "2026-12-31"
    with pytest.raises(ValueError):
        m.period_end("2026-03", "Q")


def test_unknown_population_multiplier_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda *_: None)
    result = m.parse_xml(xml("labor", mult="9"), NOW.date(), NOW)
    source = {
        "url": "https://test.invalid",
        "status": "available",
        "sha256": "test",
        "first_observed_at": NOW.isoformat(),
        "retrieved_at": NOW.isoformat(),
    }
    with pytest.raises(ValueError):
        m.normalize("vn_labor_force", result["LLF_PE_NUM"], source, NOW.date())


def test_original_macro_tool_serves_domestic_and_preserves_fred(tmp_path, monkeypatch):
    from desktop import vietnam
    from tradingagents.dataflows import router

    monkeypatch.setattr(m.time, "sleep", lambda *_: None)
    macro = m.load("2026-10-30", tmp_path, now=NOW, session=Session())
    prior = router.VENDOR_METHODS["get_macro_indicators"].get("vietnam")
    monkeypatch.setitem(
        router.VENDOR_METHODS["get_macro_indicators"],
        "fred",
        lambda indicator, *args: "US:" + indicator,
    )
    with vietnam.vendor_scope(
        {"ticker": "HPG.VN", "analysis_date": "2026-10-30", "domestic_macro": macro}
    ):
        tool = router.VENDOR_METHODS["get_macro_indicators"]["vietnam"]
        result = json.loads(tool("vn_unemployment", "2026-10-30"))
        assert result["latest"]["value"] == 2.23189 and result["unit"] == "percent"
        assert tool("cpi", "2026-10-30") == "US:cpi"
        raw = json.loads(tool("vn_nsdp:LLF_PE_NUM", "2026-10-30"))
        assert raw["dimensions"]["UNIT_MULT"] == "3"
        assert raw["observations"][-1]["raw_value"] == 53787.5
        with pytest.raises(ValueError):
            tool("vn_cpi", "2026-10-29")
    assert router.VENDOR_METHODS["get_macro_indicators"].get("vietnam") is prior


def test_tool_window_and_summary_are_explicit(tmp_path, monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda *_: None)
    result = m.load("2026-10-30", tmp_path, now=NOW, session=Session())
    short = json.loads(m.tool(result, "vn_cpi", "2026-10-30", 10))
    assert short["observations"] == [] and short["latest"]["period"] == "2026-09"
    summarized = m.summary(result)
    assert "observations" not in summarized["series"]["vn_cpi"]
    assert "raw_series" not in summarized
    assert json.loads(m.tool(result, "vn_unknown", "2026-10-30"))["status"] == "unsupported"
    with pytest.raises(ValueError):
        m.tool(result, "vn_cpi", "2026-10-30", True)


def test_gdp_dimensions_money_scale_and_same_quarter_growth(tmp_path, monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda *_: None)
    result = m.load("2026-10-30", tmp_path, now=NOW, session=Session())
    metrics = m.metrics(result)
    assert metrics["vn_nominal_gdp"]["value"] == 220_000_000_000
    assert metrics["vn_real_gdp"]["value"] == 110_000_000_000
    assert metrics["vn_real_gdp"]["unit"] == "VND at 2010 prices"
    assert metrics["vn_real_gdp_yoy"]["value"] == pytest.approx(0.1)
    assert result["series"]["vn_real_gdp"]["dimensions"]["BASE_PER"] == "2010"
    assert result["series"]["vn_real_gdp"]["frequency"] == "Q"
    assert metrics["vn_iip_yoy"]["value"] == pytest.approx(0.1)
    assert metrics["vn_iip_mom"]["value"] == pytest.approx(220 / 210 - 1)


def test_mixed_basis_iip_is_withheld_and_release_rates_respect_publication(tmp_path, monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda *_: None)

    class MixedBasisSession(Session):
        def get(self, url, **kwargs):
            if url.endswith(m.FILES["iip"]):
                raw = xml("iip").replace(
                    b"</Series>",
                    b'<Obs TIME_PERIOD="2026-10" OBS_VALUE="102.27"/></Series>',
                )
                return Response(raw)
            return super().get(url, **kwargs)

    results = {}
    for day in ("2026-11-02", "2026-11-03"):
        now = datetime.fromisoformat(day + "T12:00:00+07:00")
        results[day] = m.load(day, tmp_path / day, now=now, session=MixedBasisSession())
    before = results["2026-11-02"]
    assert m.metrics(before)["vn_iip_yoy"]["asof"] == "2026-09-30"
    result = results["2026-11-03"]
    actual = m.metrics(result)
    assert actual["vn_iip"]["asof"] == "2026-09-30"
    assert actual["vn_iip"]["status"] == "partial"
    assert result["raw_series"]["AIP_ISIC4_IX"]["withheld_observations"][0]["raw_value"] == 102.27
    for key, value in {
        "vn_iip_yoy": 0.15, "vn_iip_mom": 0.023, "vn_cpi_yoy": 0.0509, "vn_cpi_mom": 0.002,
    }.items():
        assert actual[key]["value"] == pytest.approx(value)
        assert actual[key]["asof"] == "2026-10-31"
        assert actual[key]["published"] == "2026-11-03"
    assert len(result["series"]["vn_iip_yoy"]["observations"]) == 2


def test_ambiguous_raw_gdp_requires_explicit_frequency_not_first_row(tmp_path, monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda *_: None)
    result = m.load("2026-10-30", tmp_path, now=NOW, session=Session())
    response = json.loads(m.tool(result, "vn_nsdp:NGDP_PA_XDC", "2026-10-30"))
    assert response["status"] == "ambiguous" and len(response["choices"]) == 2
    chosen = next(key for key in response["choices"] if "FREQ=Q" in key)
    actual = json.loads(m.tool(result, "vn_nsdp:" + chosen, "2026-10-30"))
    assert actual["frequency"] == "Q" and actual["observations"][-1]["raw_value"] == 220
    annual = next(
        entry
        for entry in result["raw_series"].values()
        if entry["indicator"] == "NGDP_PA_XDC" and entry["frequency"] == "A"
    )
    assert annual["observations"][-1]["raw_value"] == 800


def test_exact_duplicate_dimensions_rejected_but_different_bases_retained():
    parsed = m.parse_xml(xml("gdp"), NOW.date(), NOW)
    rows = [entry for entry in parsed.values() if entry["indicator"] == "NGDP_R_PA_XDC"]
    assert len(rows) == 2 and sorted(row["dimensions"]["BASE_PER"] for row in rows) == [
        "2010",
        "2020",
    ]
    assert m.select_series(parsed, "NGDP_R_PA_XDC") is None
    selected = m.select_series(parsed, "NGDP_R_PA_XDC", {"FREQ": "Q", "BASE_PER": "2010"})
    assert selected["observations"][-1]["raw_value"] == 110
    with pytest.raises(ValueError):
        m.parse_xml(xml("gdp", duplicate=True), NOW.date(), NOW)


def test_source_domain_mismatch_does_not_poison_other_macro(tmp_path, monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda *_: None)

    class WrongDomain(Session):
        def get(self, url, **kwargs):
            if "GDP" in url:
                return Response(xml("labor"))
            return super().get(url, **kwargs)

    q = m.load("2026-10-30", tmp_path, now=NOW, session=WrongDomain())
    assert q["series"]["vn_real_gdp"]["latest"] is None
    assert q["series"]["vn_cpi"]["latest"] is not None
    assert q["series"]["vn_unemployment"]["latest"] is not None


def test_missing_comparable_quarter_does_not_interpolate_growth():
    source = {"status": "available", "observations": [{"period": "2026-Q3", "value": 110}]}
    result = m.change(source, 4, "Q", "test")
    assert result["latest"] is None and result["status"] == "missing"


def test_material_conflict_not_chosen_as_last_row_and_other_series_survive():
    raw = xml("gdp").replace(
        b'<Obs TIME_PERIOD="2025-Q3" OBS_VALUE="100"/>',
        b'<Obs TIME_PERIOD="2025-Q3" OBS_VALUE="100"/><Obs TIME_PERIOD="2025-Q3" OBS_VALUE="160"/>',
    )
    parsed = m.parse_xml(raw, NOW.date(), NOW)
    series = m.select_series(parsed, "NGDP_R_PA_XDC", {"FREQ": "Q", "BASE_PER": "2010"})
    assert len(series["conflicting_observations"]["2025-Q3"]) == 2
    source = {
        "url": "test",
        "status": "available",
        "sha256": "test",
        "first_observed_at": NOW.isoformat(),
        "retrieved_at": NOW.isoformat(),
    }
    with pytest.raises(ValueError, match="Conflicting"):
        m.normalize("vn_real_gdp", series, source, NOW.date())
    nominal = m.select_series(parsed, "NGDP_PA_XDC", {"FREQ": "Q", "BASE_PER": "_Z"})
    assert (
        m.normalize("vn_nominal_gdp", nominal, source, NOW.date())["latest"]["value"]
        == 220_000_000_000
    )


def test_float_serialization_noise_is_recorded_without_material_conflict():
    raw = xml("gdp").replace(
        b'<Obs TIME_PERIOD="2026-Q3" OBS_VALUE="220"/>',
        b'<Obs TIME_PERIOD="2026-Q3" OBS_VALUE="220.00000000000001"/><Obs TIME_PERIOD="2026-Q3" OBS_VALUE="220"/>',
    )
    parsed = m.parse_xml(raw, NOW.date(), NOW)
    series = m.select_series(parsed, "NGDP_PA_XDC", {"FREQ": "Q", "BASE_PER": "_Z"})
    assert series["numeric_duplicate_observations"] and not series["conflicting_observations"]
    assert len(series["observations"]) == 1


@pytest.mark.parametrize("workbook_value,expected", [(160, 0.1), (165, None)])
def test_gdp_rebase_requires_labelled_same_period_workbook_values(
    tmp_path, monkeypatch, workbook_value, expected
):
    from io import BytesIO

    from openpyxl import Workbook

    monkeypatch.setattr(m.time, "sleep", lambda *_: None)
    workbook = Workbook()
    sheet = workbook.active
    for key, value in [("DATA_DOMAIN", "NAG"), ("REF_AREA", "VN"), ("UNIT_MULT", 9)]:
        sheet.append([key, value])
    for _ in range(4):
        sheet.append([None])
    sheet.append(
        [
            None,
            None,
            "INDICATOR",
            "Descriptor Vietnamese",
            "FREQ",
            "BASE_PER",
            "2025-Q3",
            "2026-Q3",
        ]
    )
    sheet.append(
        [
            None,
            None,
            "NGDP_R_PA_XDC",
            "Tổng sản phẩm trong nước theo giá so sánh 2020",
            "Q",
            2020,
            workbook_value,
            176,
        ]
    )
    data = BytesIO()
    workbook.save(data)

    class Rebased(Session):
        def get(self, url, **kwargs):
            if url == m.GDP_WORKBOOK:
                return Response(data.getvalue())
            if url.endswith("GDPVNM.xml"):
                return Response(
                    xml("gdp")
                    .replace(
                        b'OBS_VALUE="100"/>',
                        b'OBS_VALUE="100"/><Obs TIME_PERIOD="2025-Q3" OBS_VALUE="160"/>',
                    )
                    .replace(b'OBS_VALUE="110"/>', b'OBS_VALUE="176"/>')
                )
            return super().get(url, **kwargs)

    result = m.load(NOW.date().isoformat(), tmp_path, now=NOW, session=Rebased())
    metrics = m.metrics(result)
    if expected is None:
        assert metrics["vn_real_gdp"]["value"] is None
        assert metrics["vn_real_gdp_yoy"]["value"] is None
        return
    assert metrics["vn_real_gdp"]["value"] == 176_000_000_000
    assert metrics["vn_real_gdp"]["unit"] == "VND at 2020 prices"
    assert metrics["vn_real_gdp_yoy"]["value"] == pytest.approx(expected)
    assert "price base 2020" in metrics["vn_real_gdp_yoy"]["formula"]
    assert result["series"]["vn_real_gdp"]["corroborating_sdmx_sha256"]
    historical = m.load("2026-10-29", tmp_path, now=NOW, session=Rebased())
    assert m.metrics(historical)["vn_real_gdp"]["value"] is None
    replay = m.load(
        NOW.date().isoformat(), tmp_path, now=NOW + timedelta(days=1), session=Session(error=True)
    )
    assert m.metrics(replay)["vn_real_gdp_yoy"]["value"] == pytest.approx(expected)


def test_workbook_updates_keep_cpi_base_and_preliminary_labor(monkeypatch, tmp_path):
    from io import BytesIO

    from openpyxl import Workbook

    now = NOW + timedelta(days=11)
    monkeypatch.setattr(m.time, "sleep", lambda *_: None)
    # Isolate the synthetic workbook from the separately tested published release.
    monkeypatch.setattr(m, "apply_published_monthly_rates", lambda _bundle: None)

    def workbook(kind):
        cpi = kind == "cpi"
        wb = Workbook()
        sheet = wb.active
        sheet.title = "Dataset base 2024" if cpi else "Dataset_LMI"
        for row in [
            ["DATA_DOMAIN", "CPI" if cpi else "LMI"],
            ["REF_AREA", "VN"],
            ["UNIT_MULT", 0 if cpi else 3],
            ["FREQ", "M" if cpi else "Q"],
        ]:
            sheet.append(row)
        if cpi:
            sheet.append(
                [
                    "Country code",
                    "Descriptor",
                    "Descriptor Vietnamese",
                    "INDICATOR",
                    "BASE_PER",
                    None,
                    "2026-09",
                    "2026-10",
                    "2026-11",
                ]
            )
            sheet.append(
                [
                    "PCPI_IX",
                    "Consumer Price Index, Index",
                    "Chỉ số giá tiêu dùng",
                    "PCPI_IX",
                    2024,
                    None,
                    108,
                    108.216,
                    999,
                ]
            )
        else:
            sheet.append(
                [
                    "Country code",
                    "Descriptor",
                    "INDICATOR",
                    "Descriptor in Vietnamese",
                    "2026-Q2",
                    "2026-Q3**",
                ]
            )
            old = [53787.5, 52681.972, 2.23189, 8.67088, 1.62046]
            new = [54065.902, 52974.273, 2.21782, 9.07184, 1.30723]
            for (code, desc), before, after in zip(
                m.LABOR_DESCRIPTORS.items(), old, new, strict=True
            ):
                sheet.append([None, desc, code, None, before, after])
        output = BytesIO()
        wb.save(output)
        return output.getvalue()

    class Updated(Session):
        def get(self, url, **kwargs):
            if url == m.WORKBOOKS["cpi_workbook"]:
                return Response(workbook("cpi"))
            if url == m.WORKBOOKS["labor_workbook"]:
                return Response(workbook("labor"))
            return super().get(url, **kwargs)

    result = m.load(now.date().isoformat(), tmp_path, now=now, session=Updated())
    metrics = m.metrics(result)
    assert metrics["vn_cpi"]["value"] == pytest.approx(108.216)
    assert "price base 2024" in metrics["vn_cpi"]["formula"]
    assert metrics["vn_cpi_mom"]["value"] == pytest.approx(0.002)
    assert metrics["vn_cpi_yoy"]["value"] is None
    assert metrics["vn_labor_force"]["value"] == 54_065_902
    assert metrics["vn_unemployment"]["value"] == pytest.approx(0.0221782)
    assert "preliminary observation" in metrics["vn_unemployment"]["formula"]
    fact = {
        "value": 0.0509,
        "unit": "fraction",
        "asof": "2026-09",
        "status": "available",
        "source": "https://www.nso.gov.vn/test",
        "published": "2026-11-03",
        "source_content_sha256": "test",
    }
    release = {"metrics": {"vn_release_cpi_yoy": fact}}
    m.apply_observed_monthly_releases(result, release)
    assert m.metrics(result)["vn_cpi_yoy"]["value"] is None
    fact["asof"] = "2026-10"
    m.apply_observed_monthly_releases(result, release)
    assert m.metrics(result)["vn_cpi_yoy"]["value"] == pytest.approx(0.0509)
    assert m.metrics(result)["vn_cpi_yoy"]["source"] == fact["source"]
    assert m.metrics(result)["vn_cpi_yoy"]["published"] == fact["published"]
    before = m.load("2026-11-09", tmp_path, now=now, session=Session(error=True))
    assert m.metrics(before)["vn_labor_force"]["value"] is None
    replay = m.load(
        now.date().isoformat(), tmp_path, now=now + timedelta(days=1), session=Session(error=True)
    )
    assert m.metrics(replay)["vn_labor_force"] == metrics["vn_labor_force"]


@pytest.mark.parametrize(
    "last_modified,prepared,eligible",
    [
        ("Thu, 29 Oct 2026 02:00:00 GMT", "2026-10-29T01:59:00Z", True),
        ("Fri, 30 Oct 2026 02:00:00 GMT", "2026-10-29T01:59:00Z", False),
        ("Thu, 29 Oct 2026 02:00:00 GMT", "2026-10-30T01:59:00Z", False),
    ],
)
def test_historical_requires_official_response_and_internal_date(
    tmp_path, monkeypatch, last_modified, prepared, eligible
):
    monkeypatch.setattr(m.time, "sleep", lambda *_: None)

    class DatedSession(Session):
        def get(self, url, **kwargs):
            response = Response(xml(prepared=prepared))
            response.url = url
            response.headers = {"Last-Modified": last_modified}
            return response

    day = (NOW - timedelta(days=1)).date()
    result = m.fetch("cpi", tmp_path, day, NOW, DatedSession())
    if not eligible:
        assert result["status"] == "withheld"
        assert not list(tmp_path.rglob("*.snapshot.json"))
        return
    assert result["status"] == "available"
    assert result["source_basis"] == "dated_official_file_retrieved_later"
    assert result["first_observed_at"] == NOW.isoformat()
    assert result["content_timestamp"] == "2026-10-29T01:59:00+00:00"
    assert all(row["period"] <= "2026-10" for row in result["series"]["PCPI_IX"]["observations"])
    assert m.fetch("cpi", tmp_path, day, NOW, Session(error=True)) == result
