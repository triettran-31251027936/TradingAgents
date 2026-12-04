"""Official NSDP SDMX observations, with vintage, units and stale-data disclosure."""

from __future__ import annotations

import calendar
import hashlib
import io
import json
import math
import re
import threading
import time
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, time as day_time, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from desktop.vietnam import write_json

TZ = ZoneInfo("Asia/Ho_Chi_Minh")
ROOT = "https://nsdp.nso.gov.vn/GSO-chung/SDMXFiles/GSO/"
FILES = {"cpi": "CPIVNM.xml", "labor": "LMIVNM.xml", "gdp": "GDPVNM.xml", "iip": "IIPVNM.xml"}
WORKBOOK_ROOT = "https://nsdp.nso.gov.vn/GSO-chung/Tu%E1%BA%A5n%20Anh/excel%20chung/"
GDP_WORKBOOK = WORKBOOK_ROOT + "GDP_VNM.xlsx"
WORKBOOKS = {
    "gdp_workbook": GDP_WORKBOOK,
    "cpi_workbook": WORKBOOK_ROOT + "CPI_VNM.xlsx",
    "labor_workbook": WORKBOOK_ROOT + "LMI_VNM.xlsx",
}
DOMAINS = {"cpi": "CPI", "labor": "LMI", "gdp": "NAG", "iip": "IND"}
LOCK = threading.Lock()
MAX_BYTES = 8 * 1024 * 1024
# _PT rate definitions are checked against NSO's quarterly labour press release.
# The raw document incorrectly also assigns UNIT_MULT=3 to these rate series.
LABOR_REFERENCE = "https://www.nso.gov.vn/tin-tuc-thong-ke/2026/07/thong-cao-bao-chi-ve-tinh-hinh-lao-dong-viec-lam-quy-ii-va-6-thang-dau-nam-2026/"
SERIES = {
    "vn_cpi": ("cpi", "PCPI_IX", "Vietnam CPI index", "index"),
    "vn_nominal_gdp": ("gdp", "NGDP_PA_XDC", "Vietnam nominal GDP, quarterly", "VND"),
    "vn_real_gdp": (
        "gdp",
        "NGDP_R_PA_XDC",
        "Vietnam real GDP, quarterly, 2010 prices",
        "VND at 2010 prices",
    ),
    "vn_iip": ("iip", "AIP_ISIC4_IX", "Vietnam industrial production index, 2015 base", "index"),
    "vn_labor_force": ("labor", "LLF_PE_NUM", "Vietnam labour force, age 15+", "persons"),
    "vn_employment": ("labor", "LE_PE_NUM", "Vietnam employed persons, age 15+", "persons"),
    "vn_unemployment": ("labor", "LUR_PT", "Vietnam working-age unemployment rate", "percent"),
    "vn_youth_unemployment": (
        "labor",
        "LUR15O_PT",
        "Vietnam youth unemployment rate, age 15-24",
        "percent",
    ),
    "vn_underemployment": (
        "labor",
        "LEU_PT",
        "Vietnam working-age underemployment rate",
        "percent",
    ),
}


DIMENSIONS = {
    "vn_cpi": {"FREQ": "M"},
    **{
        alias: {"FREQ": "Q"}
        for alias in (
            "vn_labor_force",
            "vn_employment",
            "vn_unemployment",
            "vn_youth_unemployment",
            "vn_underemployment",
        )
    },
    "vn_nominal_gdp": {"FREQ": "Q", "BASE_PER": "_Z"},
    "vn_real_gdp": {"FREQ": "Q", "BASE_PER": "2010"},
    "vn_iip": {"FREQ": "M", "BASE_PER": "2015"},
}
FRESHNESS = {"M": 62, "Q": 110, "A": 450}
VERIFIED_ARCHIVE = Path(__file__).with_name("assets") / "vietnam-nsdp-2026-12-04.json"
VERIFIED_ARCHIVE_SHA256 = "1ece9ab1e760419dbd51c59e5c60ac8281c91d98311c308ab8a5c26f4c654fa5"
ARCHIVE_BASIS = "verified_official_nsdp_archive"
# The October XML includes month-on-month comparison figures in a level field.
# Quarantine the verified source values and preserve the bytes for audit.
OCTOBER_IIP_MIXED_BASIS = {
    "AIP_ISIC4_IX": 102.27,
    "AIP_ISIC4_B_IX": 110.81,
    "AIP_ISIC4_C_IX": 101.88,
    "AIP_ISIC4_D_IX": 102.41,
    "AIP_ISIC4_E_IX": 96.81,
}


def select_series(source, code, dimensions=None):
    rows = [
        entry
        for entry in source.values()
        if entry["indicator"] == code
        and all(entry["dimensions"].get(key) == value for key, value in (dimensions or {}).items())
    ]
    return rows[0] if len(rows) == 1 else None


def period_end(value, freq):
    pattern = (
        r"(\d{4})-(\d{2})" if freq == "M" else r"(\d{4})-Q([1-4])" if freq == "Q" else r"(\d{4})"
    )
    match = re.fullmatch(pattern, value)
    if not match:
        raise ValueError("Invalid SDMX observation period")
    year = int(match[1])
    month = int(match[2]) if freq == "M" else int(match[2]) * 3 if freq == "Q" else 12
    return date(year, month, calendar.monthrange(year, month)[1])


def parse_xml(raw, asof, observed_at):
    if len(raw) > MAX_BYTES or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("Invalid or oversized SDMX document")
    root = ET.fromstring(raw)
    if root.tag.rsplit("}", 1)[-1] != "StructureSpecificData":
        raise ValueError("Unsupported SDMX schema")
    prepared = next((e.text for e in root.iter() if e.tag.rsplit("}", 1)[-1] == "Prepared"), None)
    if not prepared:
        raise ValueError("Missing SDMX preparation timestamp")
    stamp = datetime.fromisoformat(prepared.replace("Z", "+00:00"))
    if stamp.tzinfo is None or stamp > observed_at:
        raise ValueError("Future or unzoned SDMX preparation time")
    result = {}
    dimension_keys = set()
    for series in root.iter():
        if series.tag.rsplit("}", 1)[-1] != "Series" or series.get("REF_AREA") != "VN":
            continue
        code = series.get("INDICATOR")
        freq = series.get("FREQ")
        if not code or freq not in ("M", "Q", "A"):
            continue
        dimensions = tuple(sorted(series.attrib.items()))
        if dimensions in dimension_keys:
            raise ValueError("Duplicate SDMX series dimensions")
        dimension_keys.add(dimensions)
        qualified = (
            code
            + "|"
            + "|".join(
                key + "=" + value
                for key, value in sorted(series.attrib.items())
                if key not in ("INDICATOR", "REF_AREA", "DATA_DOMAIN")
            )
        )
        if qualified in result:
            raise ValueError("Ambiguous SDMX series selector")
        rows = []
        seen = {}
        duplicates = {}
        conflicts = {}
        withheld = []
        for item in series:
            if item.tag.rsplit("}", 1)[-1] != "Obs":
                continue
            key = item.get("TIME_PERIOD", "")
            end = period_end(key, freq)
            if end > asof:
                continue
            try:
                value = float(item.get("OBS_VALUE", ""))
            except (ValueError, TypeError):
                continue
            if not math.isfinite(value):
                continue
            if (
                series.get("DATA_DOMAIN") == "IND"
                and freq == "M" and series.get("BASE_PER") == "2015"
                and key == "2026-10" and OCTOBER_IIP_MIXED_BASIS.get(code) == value
            ):
                withheld.append({
                    "period": key, "raw_value": value,
                    "reason": "October wave uses relative comparisons in the 2015-base level field",
                })
                continue
            if key in seen:
                previous = seen[key]
                duplicates.setdefault(key, [previous["attributes"]]).append(dict(item.attrib))
                if not math.isclose(value, previous["raw_value"], rel_tol=1e-12, abs_tol=0):
                    conflicts[key] = duplicates[key]
                continue
            seen[key] = {"raw_value": value, "attributes": dict(item.attrib)}
            rows.append(
                {
                    "period": key,
                    "period_end": end.isoformat(),
                    "raw_value": value,
                    "attributes": dict(item.attrib),
                }
            )
        rows.sort(key=lambda row: row["period_end"])
        result[qualified] = {
            "indicator": code,
            "frequency": freq,
            "dimensions": dict(series.attrib),
            "prepared_at": prepared,
            "observations": [row for row in rows if row["period"] not in conflicts],
            "numeric_duplicate_observations": duplicates,
            "conflicting_observations": conflicts,
            **({"withheld_observations": withheld} if withheld else {}),
        }
    if not result:
        raise ValueError("No VN SDMX series")
    counts = {
        entry["indicator"]: sum(item["indicator"] == entry["indicator"] for item in result.values())
        for entry in result.values()
    }
    return {
        (entry["indicator"] if counts[entry["indicator"]] == 1 else key): entry
        for key, entry in result.items()
    }


def open_nsdp_workbook(raw):
    from openpyxl import load_workbook

    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            if sum(member.file_size for member in archive.infolist()) > 64 * 1024 * 1024:
                raise ValueError("GDP workbook expanded size exceeds limit")
        return load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as exc:
        raise ValueError("Invalid NSDP workbook") from exc


def parse_gdp_workbook(raw, asof):
    workbook = open_nsdp_workbook(raw)
    observations = {}
    try:
        for sheet in workbook:
            if sheet.max_row is None or sheet.max_row > 160:
                continue
            rows = list(sheet.iter_rows(max_col=512, values_only=True))
            metadata = {row[0]: row[1] for row in rows[:7]}
            if any(
                metadata.get(key) != expected
                for key, expected in {
                    "DATA_DOMAIN": "NAG",
                    "REF_AREA": "VN",
                    "UNIT_MULT": 9,
                }.items()
            ):
                continue
            periods = None
            for row in rows:
                if row[2:6] == ("INDICATOR", "Descriptor Vietnamese", "FREQ", "BASE_PER"):
                    periods = row[6:]
                if periods is None or row[2:6] != (
                    "NGDP_R_PA_XDC",
                    "Tổng sản phẩm trong nước theo giá so sánh 2020",
                    "Q",
                    2020,
                ):
                    continue
                for period, value in zip(periods, row[6:], strict=True):
                    if value is None:
                        continue
                    end = period_end(str(period), "Q")
                    if end > asof:
                        continue
                    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                        raise ValueError("Invalid GDP workbook observation")
                    existing = observations.get(period)
                    if existing and existing["raw_value"] != value:
                        raise ValueError("Conflicting GDP workbook observation")
                    observations[period] = {
                        "period": period,
                        "period_end": end.isoformat(),
                        "raw_value": value,
                        "attributes": {"worksheet": sheet.title, "BASE_PER": "2020"},
                    }
    finally:
        workbook.close()
    if not observations:
        raise ValueError("No labelled 2020-price quarterly GDP data")
    return {
        "NGDP_R_PA_XDC": {
            "indicator": "NGDP_R_PA_XDC",
            "frequency": "Q",
            "dimensions": {
                "DATA_DOMAIN": "NAG",
                "REF_AREA": "VN",
                "BASE_PER": "2020",
                "UNIT_MULT": "9",
            },
            "prepared_at": None,
            "observations": [observations[period] for period in sorted(observations)],
        }
    }


LABOR_DESCRIPTORS = {
    "LLF_PE_NUM": "Labor Force (Thousands)",
    "LE_PE_NUM": "Employment (Thousands)",
    "LUR_PT": "Unemployment Rate at working age",
    "LUR15O_PT": "Unemployment Rate of the youth aged 15-24",
    "LEU_PT": "Underemployment Rate at working age",
}


def parse_update_workbook(kind, raw, asof):
    cpi = kind == "cpi_workbook"
    domain, frequency, scale = ("CPI", "M", 0) if cpi else ("LMI", "Q", 3)
    sheet_name = "Dataset base 2024" if cpi else "Dataset_LMI"
    workbook = open_nsdp_workbook(raw)
    try:
        if sheet_name not in workbook.sheetnames:
            raise ValueError("Expected NSDP worksheet missing")
        sheet = workbook[sheet_name]
        if sheet.max_row is None or sheet.max_row > 160:
            raise ValueError("Unexpected NSDP worksheet size")
        rows = list(sheet.iter_rows(max_col=512, values_only=True))
    finally:
        workbook.close()
    metadata = {row[0]: row[1] for row in rows[:9]}
    expected = {"DATA_DOMAIN": domain, "REF_AREA": "VN", "UNIT_MULT": scale, "FREQ": frequency}
    if any(metadata.get(key) != value for key, value in expected.items()):
        raise ValueError("Unexpected NSDP workbook metadata")
    header_prefix = (
        ("Country code", "Descriptor", "Descriptor Vietnamese", "INDICATOR", "BASE_PER")
        if cpi
        else ("Country code", "Descriptor", "INDICATOR", "Descriptor in Vietnamese")
    )
    headers = [row for row in rows if row[: len(header_prefix)] == header_prefix]
    if len(headers) != 1:
        raise ValueError("Expected unique NSDP period header")
    columns = {}
    seen = set()
    pattern = r"\d{4}-\d{2}" if cpi else r"\d{4}-Q[1-4](?:\*\*)?"
    for column, label in enumerate(headers[0]):
        if not isinstance(label, str) or not re.fullmatch(pattern, label):
            continue
        period = label.removesuffix("**")
        if period in seen:
            raise ValueError("Duplicate NSDP period")
        seen.add(period)
        end = period_end(period, frequency)
        if end <= asof:
            columns[column] = (period, end, label.endswith("**"))
    result = {}
    descriptors = {"PCPI_IX": "Consumer Price Index, Index"} if cpi else LABOR_DESCRIPTORS
    for code, descriptor in descriptors.items():
        candidates = [
            row
            for row in rows
            if row[3 if cpi else 2] == code
            and isinstance(row[1], str)
            and row[1].strip() == descriptor
            and (not cpi or row[4] == 2024 and row[2] == "Chỉ số giá tiêu dùng")
        ]
        if len(candidates) != 1:
            raise ValueError("Expected unique NSDP indicator " + code)
        observations = []
        for column, (period, end, preliminary) in columns.items():
            value = candidates[0][column]
            if value in (None, "na"):
                continue
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError("Invalid NSDP workbook observation")
            observations.append(
                {
                    "period": period,
                    "period_end": end.isoformat(),
                    "raw_value": value,
                    "attributes": {"worksheet": sheet_name, "preliminary": preliminary},
                }
            )
        dimensions = {key: str(value) for key, value in expected.items()}
        if cpi:
            dimensions["BASE_PER"] = "2024"
        result[code] = {
            "indicator": code,
            "frequency": frequency,
            "dimensions": dimensions,
            "prepared_at": None,
            "observations": sorted(observations, key=lambda row: row["period"]),
        }
    return result


def newer_workbook_series(kind, source, legacy, code):
    candidate = source.get("series", {}).get(code)
    if not candidate or not candidate["observations"]:
        return None
    previous = legacy["observations"][-1] if legacy and legacy["observations"] else None
    if not previous:
        return candidate
    if candidate["observations"][-1]["period_end"] <= previous["period_end"]:
        return None
    if kind == "labor":
        overlap = next(
            (row for row in candidate["observations"] if row["period"] == previous["period"]),
            None,
        )
        if (
            legacy.get("conflicting_observations")
            or not overlap
            or not math.isclose(
                overlap["raw_value"],
                previous["raw_value"],
                rel_tol=1e-12,
                abs_tol=0,
            )
        ):
            raise ValueError("Labor workbook does not match the latest overlapping SDMX period")
    return candidate


def reconcile_gdp_base(workbook_series, xml_series):
    """Use workbook labels only where each level also appears in the SDMX."""
    if xml_series["dimensions"].get("UNIT_MULT") != "9":
        raise ValueError("GDP scale differs between workbook and SDMX")
    values = {row["period"]: [row["raw_value"]] for row in xml_series["observations"]}
    for period, alternatives in xml_series["conflicting_observations"].items():
        values[period] = [float(row["OBS_VALUE"]) for row in alternatives]
    for row in workbook_series["observations"]:
        if not any(
            math.isclose(value, row["raw_value"], rel_tol=1e-12, abs_tol=0)
            for value in values.get(row["period"], [])
        ):
            raise ValueError("2020-price GDP workbook value has no matching SDMX observation")


def parse_source(kind, raw, asof, observed):
    if kind == "gdp_workbook":
        return parse_gdp_workbook(raw, asof)
    if kind in WORKBOOKS:
        return parse_update_workbook(kind, raw, asof)
    parsed = parse_xml(raw, asof, observed)
    if any(entry["dimensions"].get("DATA_DOMAIN") != DOMAINS[kind] for entry in parsed.values()):
        raise ValueError("SDMX source domain mismatch")
    return parsed


def server_dating(kind, raw, parsed, response, url, now):
    """Use two timestamps from the exact bytes and official serving response."""
    if getattr(response, "url", None) != url:
        raise ValueError("NSDP server dating requires the exact official URL")
    modified = getattr(response, "headers", {}).get("Last-Modified")
    if not modified:
        raise ValueError("NSDP server did not supply Last-Modified")
    server = parsedate_to_datetime(modified)
    if kind in WORKBOOKS:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entry = archive.getinfo("docProps/core.xml")
            if entry.file_size > 65536:
                raise ValueError("Oversized NSDP workbook metadata")
            node = ET.fromstring(archive.read(entry))
        content = node.findtext("{http://purl.org/dc/terms/}modified")
    else:
        stamps = {row["prepared_at"] for row in parsed.values()}
        content = stamps.pop() if len(stamps) == 1 else None
    if not content:
        raise ValueError("NSDP file lacks one dated preparation or modification field")
    internal = datetime.fromisoformat(content.replace("Z", "+00:00"))
    if server.tzinfo is None or internal.tzinfo is None or not internal <= server <= now:
        raise ValueError("NSDP timestamps unzoned, out of order or in the future")
    return {
        "server_modified_at": server.isoformat(),
        "content_timestamp": internal.isoformat(),
        "content_timestamp_kind": "workbook_modified" if kind in WORKBOOKS else "sdmx_prepared",
    }


def fetch(kind, cache_dir, asof, now, session):
    url = WORKBOOKS[kind] if kind in WORKBOOKS else ROOT + FILES[kind]
    suffix = ".xlsx" if kind in WORKBOOKS else ".xml"
    folder = Path(cache_dir) / "vn-macro" / kind
    folder.mkdir(parents=True, exist_ok=True)
    latest = folder / "latest.json"
    cached = (
        json.loads(latest.read_text()) if latest.is_file() and not latest.is_symlink() else None
    )
    historical = asof < now.date()
    cutoff = datetime.combine(asof, day_time.max, TZ)
    if historical:
        candidates = []
        for path in folder.glob("*.snapshot.json"):
            if path.is_symlink():
                continue
            record = json.loads(path.read_text())
            observed = datetime.fromisoformat(record["first_observed_at"])
            modified = record.get("server_modified_at")
            if observed <= cutoff or modified and datetime.fromisoformat(modified) <= cutoff:
                candidates.append(record)
        cached = max(
            candidates,
            key=lambda r: datetime.fromisoformat(r.get("server_modified_at") or r["first_observed_at"]),
            default=None,
        )
    elif asof > now.date():
        return {"status": "withheld", "reason": "Future analysis date", "url": url}
    if not cached or (
        not historical
        and now.timestamp() - datetime.fromisoformat(cached["retrieved_at"]).timestamp() >= 21600
    ):
        try:
            time.sleep(0.35)
            from desktop.nso_observations import get_release

            response = get_release(session, url, timeout=(8, 20), stream=True)
            response.raise_for_status()
            chunks = []
            size = 0
            try:
                for chunk in response.iter_content(65536):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ValueError("NSDP response too large")
                    chunks.append(chunk)
            finally:
                response.close()
            raw = b"".join(chunks)
            parsed = parse_source(kind, raw, asof, now)
            dating = {}
            try:
                dating = server_dating(kind, raw, parsed, response, url, now)
                if historical and datetime.fromisoformat(dating["server_modified_at"]) > cutoff:
                    raise ValueError("NSDP file was updated after the analysis cutoff")
            except (ValueError, TypeError, KeyError, ET.ParseError) as exc:
                if historical:
                    return {"status": "withheld", "reason": str(exc), "url": url}
            digest = hashlib.sha256(raw).hexdigest()
            path = folder / (digest + suffix)
            record_path = folder / (digest + ".snapshot.json")
            old = (
                json.loads(record_path.read_text())
                if record_path.is_file() and not record_path.is_symlink()
                else None
            )
            if path.is_symlink():
                raise ValueError("Invalid macro cache path")
            if not path.exists():
                path.write_bytes(raw)
                path.chmod(0o600)
            cached = {
                "status": "available",
                "url": url,
                "sha256": digest,
                "retrieved_at": now.isoformat(),
                "first_observed_at": old["first_observed_at"] if old else now.isoformat(),
                **{k: v for k, v in (old or {}).items() if k in (
                    "server_modified_at", "content_timestamp", "content_timestamp_kind"
                )},
                **dating,
            }
            write_json(record_path, cached)
            if not historical:
                write_json(latest, cached)
        except (requests.RequestException, ValueError, ET.ParseError) as exc:
            if not cached:
                return {
                    "status": "withheld" if historical else "unavailable",
                    "reason": ("No eligible historical NSDP file: " if historical else "") + type(exc).__name__,
                    "url": url,
                }
            cached = {**cached, "status": "cached_source_error", "error": type(exc).__name__}
    path = folder / (cached["sha256"] + suffix)
    if path.is_symlink():
        raise ValueError("Invalid macro cache path")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != cached["sha256"]:
        raise ValueError("NSDP cache checksum mismatch")
    observed = datetime.fromisoformat(cached["first_observed_at"])
    basis = (
        "dated_official_file_retrieved_later" if historical and observed > cutoff
        else "observed_by_analysis_date"
    )
    source_date = asof
    if basis == "dated_official_file_retrieved_later":
        source_date = min(asof, datetime.fromisoformat(cached["server_modified_at"]).astimezone(TZ).date())
    return {**cached, "source_basis": basis, "series": parse_source(kind, raw, source_date, observed)}


def normalize(alias, series, source, asof):
    if series.get("conflicting_observations"):
        raise ValueError(
            "Conflicting values for the same SDMX period/base; series withheld, no last-row choice"
        )
    title, unit = SERIES[alias][2:]
    dim = series["dimensions"]
    if alias == "vn_real_gdp":
        base = dim["BASE_PER"]
        title = f"Vietnam real GDP, quarterly, {base} prices"
        unit = f"VND at {base} prices"
    raw_multiplier = dim.get("UNIT_MULT")
    if unit == "persons" or unit.startswith("VND"):
        allowed = ("0", "3", "6") if unit == "persons" else ("0", "3", "6", "9", "12")
        if raw_multiplier not in allowed:
            raise ValueError("Unknown population multiplier")
        factor = 10 ** int(raw_multiplier)
    else:
        factor = 1
    warnings = []
    if unit == "percent" and raw_multiplier != "0":
        warnings.append(
            "NSDP rate metadata UNIT_MULT="
            + str(raw_multiplier)
            + " conflicts with percentage definition; raw percent is retained without multiplying by 1000. Cross-check reference: "
            + LABOR_REFERENCE
        )
    if unit == "index" and raw_multiplier != "0":
        raise ValueError("Unknown CPI index scale")
    rows = []
    for row in series["observations"]:
        value = row["raw_value"] * factor
        if (
            not math.isfinite(value)
            or value < 0
            or unit == "index"
            and value == 0
            or unit == "percent"
            and value > 100
        ):
            raise ValueError("Invalid non-negative/count/percent observation")
        rows.append({**row, "value": value})
    latest = rows[-1] if rows else None
    age = (asof - date.fromisoformat(latest["period_end"])).days if latest else None
    lagging = age is not None and age > FRESHNESS[series["frequency"]]
    return {
        "status": ("stale" if lagging else "available") if latest else "missing",
        "title": title,
        "unit": unit,
        "source_url": source["url"],
        "source_connection_status": source["status"],
        "source_sha256": source["sha256"],
        "first_observed_at": source["first_observed_at"],
        "retrieved_at": source["retrieved_at"],
        "prepared_at": series["prepared_at"],
        "source_basis": source.get("source_basis"),
        "server_modified_at": source.get("server_modified_at"),
        "content_timestamp": source.get("content_timestamp"),
        "frequency": series["frequency"],
        "indicator": series["indicator"],
        "dimensions": dim,
        "unit_multiplier_applied": factor,
        "age_days": age,
        "freshness_policy": "lagging if month >62 days, quarter >110 days or year >450 days from period end; not an official publication calendar",
        "latest": latest,
        "observations": rows,
        **(
            {"withheld_observations": series["withheld_observations"]}
            if series.get("withheld_observations") else {}
        ),
        "warnings": warnings,
        "base_period": dim.get("BASE_PER"),
        "scope": "Official VN series; population, frequency and price bases must match. GDP adjustment is not established by these dimensions; do not call growth seasonally adjusted/SAAR or mix annual and quarterly observations.",
    }


def fill_from_verified_archive(bundle, target, now):
    """Supply missing canonical observations from a verified official vintage."""
    missing = [alias for alias in SERIES if not bundle["series"][alias].get("latest")]
    if not missing:
        return
    try:
        raw = VERIFIED_ARCHIVE.read_bytes()
        if hashlib.sha256(raw).hexdigest() != VERIFIED_ARCHIVE_SHA256:
            raise ValueError("NSDP archive checksum mismatch")
        archive = json.loads(raw)
    except (OSError, ValueError) as exc:
        bundle["warnings"].append("Verified NSDP archive unavailable: " + type(exc).__name__)
        return
    verified_at = datetime.fromisoformat(archive["verified_at"])
    cutoff = min(now, datetime.combine(target, day_time.max, TZ))
    if target > now.date() or verified_at > cutoff:
        return
    used_sources = set()
    for alias in missing:
        entry = archive["series"][alias]
        age = (target - date.fromisoformat(entry["latest"]["period_end"])).days
        bundle["series"][alias] = {
            **entry,
            "status": "stale" if age > FRESHNESS[entry["frequency"]] else "available",
            "age_days": age,
            "source_basis": ARCHIVE_BASIS,
            "source_connection_status": "bundled_archive",
            "archive_verified_at": archive["verified_at"],
        }
        used_sources.add(entry["source_sha256"])
        if entry.get("corroborating_sdmx_sha256"):
            used_sources.add(entry["corroborating_sdmx_sha256"])
    bundle["sources"].extend(
        {**source, "status": "bundled_archive", "source_basis": ARCHIVE_BASIS,
         "archive_verified_at": archive["verified_at"]}
        for source in archive["sources"] if source["sha256"] in used_sources
    )
    bundle["warnings"].append(
        f"Dùng bản NSDP đã xác minh ngày {verified_at.date()} cho {len(missing)} chuỗi thiếu. "
        "Xem kỳ quan sát và tình trạng độ trễ của từng chuỗi."
    )


def load(asof, cache_dir, *, now=None, session=None):
    now = (now or datetime.now(TZ)).astimezone(TZ)
    target = date.fromisoformat(asof)
    session = session or requests.Session()
    session.headers.update({"User-Agent": "TradingAgents-Research/0.8", "Accept": "*/*"})
    with LOCK:
        sources = {}
        for kind in FILES:
            try:
                sources[kind] = fetch(kind, cache_dir, target, now, session)
            except (OSError, ValueError, ET.ParseError) as exc:
                sources[kind] = {
                    "status": "unavailable",
                    "reason": type(exc).__name__,
                    "url": ROOT + FILES[kind],
                }
        gdp_xml = sources["gdp"].get("series", {})
        legacy = select_series(gdp_xml, "NGDP_R_PA_XDC", DIMENSIONS["vn_real_gdp"])
        modern = select_series(gdp_xml, "NGDP_R_PA_XDC", {"FREQ": "Q", "BASE_PER": "2020"})
        if (
            legacy
            and legacy.get("conflicting_observations")
            and not (modern and modern["observations"])
        ):
            try:
                sources["gdp_workbook"] = fetch("gdp_workbook", cache_dir, target, now, session)
            except (ImportError, OSError, ValueError) as exc:
                sources["gdp_workbook"] = {
                    "status": "unavailable",
                    "reason": type(exc).__name__,
                    "url": GDP_WORKBOOK,
                }
        for kind in ("cpi", "labor"):
            period_start = target.replace(day=1)
            if kind == "labor":
                period_start = period_start.replace(month=3 * ((target.month - 1) // 3) + 1)
            expected = (period_start - timedelta(days=1)).isoformat()
            current = [
                select_series(sources[kind].get("series", {}), code, DIMENSIONS[alias])
                for alias, (source_kind, code, *_) in SERIES.items()
                if source_kind == kind
            ]
            if all(
                series
                and not series.get("conflicting_observations")
                and series["observations"]
                and series["observations"][-1]["period_end"] >= expected
                for series in current
            ):
                continue
            workbook_kind = kind + "_workbook"
            try:
                sources[workbook_kind] = fetch(workbook_kind, cache_dir, target, now, session)
            except (ImportError, OSError, ValueError) as exc:
                sources[workbook_kind] = {
                    "status": "unavailable",
                    "reason": type(exc).__name__,
                    "url": WORKBOOKS[workbook_kind],
                }
    output = {
        "asof": asof,
        "series": {},
        "sources": [],
        "warnings": [],
        "scope": "NSDP file observations. Historical files require local observation by the cutoff or matching evidence from official HTTP Last-Modified and the file's own timestamp. Later retrieval is disclosed and does not establish a complete revision archive.",
    }
    for kind, source in sources.items():
        output["sources"].append({k: v for k, v in source.items() if k != "series"})
        conflicts = sum(
            bool(row.get("conflicting_observations")) for row in source.get("series", {}).values()
        )
        if conflicts:
            output["warnings"].append(
                f"{kind}: {conflicts} series have conflicting observations under identical period/base dimensions; ambiguous SDMX values excluded from canonical series"
            )
        if source.get("status") != "available":
            output["warnings"].append(kind + ": " + source.get("reason", source["status"]))
    for alias, (kind, code, *_) in SERIES.items():
        source = sources[kind]
        series = select_series(source.get("series", {}), code, DIMENSIONS.get(alias))
        if alias == "vn_real_gdp" and modern and modern["observations"]:
            series = modern
        if kind in ("cpi", "labor"):
            workbook = sources.get(kind + "_workbook", {})
            try:
                candidate = newer_workbook_series(kind, workbook, series, code)
            except ValueError as exc:
                output["warnings"].append(alias + ": " + str(exc))
            else:
                if candidate:
                    series, source = candidate, workbook
        if not series:
            output["series"][alias] = {
                "status": source.get("status")
                if source.get("status") not in ("available", "cached_source_error")
                else "missing",
                "reason": source.get(
                    "reason", "Indicator absent or frequency/base dimensions ambiguous"
                ),
                "latest": None,
            }
            continue
        try:
            if alias == "vn_real_gdp" and series.get("conflicting_observations"):
                workbook = sources.get("gdp_workbook", {})
                labelled = workbook.get("series", {}).get(code)
                if labelled:
                    reconcile_gdp_base(labelled, series)
                    series, source = labelled, workbook
            normalized = normalize(alias, series, source, target)
            if source.get("url") == GDP_WORKBOOK:
                normalized["corroborating_sdmx_sha256"] = sources["gdp"]["sha256"]
                normalized["formula"] = (
                    "Official NSDP workbook, quarterly GDP at 2020 prices, matched to SDMX levels; billion VND multiplied by 1e9"
                )
        except ValueError as exc:
            normalized = {"status": "unavailable", "reason": str(exc), "latest": None}
        output["series"][alias] = normalized
        if normalized.get("status") == "unavailable":
            output["warnings"].append(alias + ": " + normalized.get("reason", "unavailable"))
        if normalized.get("status") == "stale":
            output["warnings"].append(
                alias + ": stale source period " + normalized["latest"]["period"]
            )
    fill_from_verified_archive(output, target, now)
    for alias, source_alias, offset, freq in [
        ("vn_cpi_yoy", "vn_cpi", 12, "M"),
        ("vn_cpi_mom", "vn_cpi", 1, "M"),
        ("vn_iip_yoy", "vn_iip", 12, "M"),
        ("vn_iip_mom", "vn_iip", 1, "M"),
        ("vn_real_gdp_yoy", "vn_real_gdp", 4, "Q"),
    ]:
        source = output["series"][source_alias]
        output["series"][alias] = change(source, offset, freq, alias)
    apply_published_monthly_rates(output)
    output["raw_series"] = {
        code: {**series, "source_url": sources[kind]["url"]}
        for kind in FILES
        for code, series in sources[kind].get("series", {}).items()
    }
    return output


def apply_published_monthly_rates(bundle):
    from desktop.nso_observations import monthly_rates

    series = bundle["series"]
    withheld = series.get("vn_iip", {}).get("withheld_observations", [])
    if withheld:
        bundle["warnings"].append(
            "IIP October 2026 XML mixes comparison and 2015-base levels. The affected level is "
            "withheld and the original observation remains in the source receipt."
        )
        level = series["vn_iip"]
        if level.get("source_basis") != ARCHIVE_BASIS or level["status"] != "stale":
            level["status"] = "partial"
        level["reason"] = "October 2026 fixed-base observation withheld; latest valid level is earlier"
    for release in monthly_rates(bundle["asof"]):
        for alias, percent in release["percent"].items():
            apply_monthly_rate(
                bundle, alias, release["period"], percent, release["published"],
                release["source_url"], publication_index=release["publication_index"],
            )


def apply_monthly_rate(bundle, alias, period, percent, published, url, **provenance):
    end = period_end(period, "M").isoformat()
    series = bundle["series"]
    prior_entry = series.get(alias, {})
    previous = prior_entry.get("latest")
    if previous and previous["period_end"] > end:
        return
    observation = {
        "period": period, "period_end": end, "value": percent,
        "published": published, "source_url": url, **provenance,
    }
    history = [
        {**row, "source_url": row.get("source_url", prior_entry.get("source_url"))}
        for row in prior_entry.get("observations", ()) if row["period_end"] < end
    ]
    age = (date.fromisoformat(bundle["asof"]) - date.fromisoformat(end)).days
    series[alias] = {
        "title": alias,
        "unit": "percent",
        "frequency": "M",
        "status": "stale" if age > FRESHNESS["M"] else "available",
        "formula": (
            "Latest rate comes directly from the dated NSO release. Earlier observations, "
            "where present, retain their original source."
            + (" Published IIP rates are estimates." if alias.startswith("vn_iip_") else "")
        ),
        "latest": observation,
        "observations": [*history, observation],
        "published": published,
        "source_url": url,
        "source_basis": "verified_official_release",
        "age_days": age,
        **provenance,
    }


def apply_observed_monthly_releases(bundle, releases):
    """Keep dated CPI and IIP rates current without deriving unobserved index levels."""
    series = bundle.get("series", {})
    for level_alias in ("vn_cpi", "vn_iip"):
        level = series.get(level_alias, {}).get("latest")
        level_period = level["period_end"][:7] if level else ""
        for comparison in ("mom", "yoy"):
            alias = f"{level_alias}_{comparison}"
            fact = releases.get("metrics", {}).get(alias.replace("vn_", "vn_release_", 1), {})
            if (
                fact.get("status") == "available"
                and fact.get("value") is not None
                and fact.get("unit") == "fraction"
                and fact.get("source_content_sha256")
                and level_period <= fact["asof"] <= bundle["asof"][:7]
            ):
                apply_monthly_rate(
                    bundle, alias, fact["asof"], fact["value"] * 100, fact["published"], fact["source"],
                    source_content_sha256=fact["source_content_sha256"],
                )


def change(source, offset, freq, title):
    by_period = {row["period"]: row for row in source.get("observations", [])}
    rows = []
    for row in by_period.values():
        year, part = map(
            int,
            re.fullmatch(
                r"(\d{4})-(\d{2})" if freq == "M" else r"(\d{4})-Q([1-4])", row["period"]
            ).groups(),
        )
        count = 12 if freq == "M" else 4
        prior_index = year * count + part - 1 - offset
        prior_period = f"{prior_index // count:04d}-" + (
            f"{prior_index % count + 1:02d}" if freq == "M" else f"Q{prior_index % count + 1}"
        )
        prior = by_period.get(prior_period)
        if prior and prior["value"] > 0:
            rows.append(
                {
                    **row,
                    "value": (row["value"] / prior["value"] - 1) * 100,
                    "prior_period": prior_period,
                }
            )
    return {
        **source,
        "title": title,
        "unit": "percent",
        "formula": f"(same-base, same-frequency level / level {offset} periods earlier - 1)*100; not seasonally adjusted or annualized",
        "observations": rows,
        "latest": rows[-1] if rows else None,
        "status": source["status"] if rows else "missing",
    }


def summary(bundle):
    result = {k: v for k, v in bundle.items() if k not in ("series", "raw_series")} | {
        "series": {
            alias: {k: v for k, v in entry.items() if k != "observations"}
            for alias, entry in bundle.get("series", {}).items()
        }
    }
    if "monetary_releases" in result:
        # Canonical metrics already carry each fact. Avoid repeating all four
        # metrics inside every source record in CLI context.
        monetary = result["monetary_releases"]
        result["monetary_releases"] = {
            k: v for k, v in monetary.items() if k not in ("metrics", "releases")
        } | {
            "releases": [
                {k: v for k, v in r.items() if k != "metrics"} for r in monetary.get("releases", [])
            ]
        }
    return result


def tool(bundle, indicator, asof, look_back_days=None):
    if asof != bundle.get("asof"):
        raise ValueError("Macro request date differs from canonical snapshot")
    days = 365 if look_back_days is None else look_back_days
    if type(days) is not int or not 1 <= days <= 36500:
        raise ValueError("Invalid macro lookback")
    start = (date.fromisoformat(asof) - timedelta(days=days)).isoformat()
    if indicator in ("vn_credit_stock", "vn_credit_ytd", "vn_credit_yoy", "vn_new_deposit_rate"):
        from desktop.monetary_vietnam import tool as monetary_tool

        return monetary_tool(bundle.get("monetary_releases", {}), indicator)
    if indicator.startswith("vn_fx_") or indicator.startswith("vn_fx:"):
        from desktop.fx_vietnam import tool as fx_tool

        return fx_tool(bundle.get("bank_fx", {}), indicator)
    if indicator.startswith("vn_release_"):
        release = bundle.get("official_releases", {})
        metric = release.get("metrics", {}).get(indicator)
        return json.dumps(
            {
                "indicator": indicator,
                "metric": metric,
                "scope": release.get("scope"),
                "sources": release.get("releases", []),
                "status": "available"
                if metric and metric.get("value") is not None
                else "unavailable",
            },
            ensure_ascii=False,
        )
    if indicator.startswith("vn_nsdp:"):
        series = bundle.get("raw_series", {}).get(indicator.split(":", 1)[1])
        if not series:
            code = indicator.split(":", 1)[1]
            choices = [
                key
                for key, entry in bundle.get("raw_series", {}).items()
                if entry["indicator"] == code
            ]
            return json.dumps(
                {
                    "status": "ambiguous" if choices else "unsupported",
                    "reason": "Select explicit frequency/base dimensions"
                    if choices
                    else "Unknown VN NSDP indicator",
                    "choices": choices,
                }
            )
        result = {
            **series,
            "status": "ambiguous" if series.get("conflicting_observations") else "available",
            "scope": "Raw source values and dimensions; not normalized. Check unit multiplier and definition before using. Conflicting observations are retained separately and must not be treated as a validated single value.",
        }
    else:
        series = bundle.get("series", {}).get(indicator)
        if not series:
            return json.dumps(
                {
                    "status": "unsupported",
                    "reason": "Unsupported VN alias",
                    "available": list(bundle.get("series", {})),
                }
            )
        result = {**series}
    result["observations"] = [
        r for r in series.get("observations", []) if r["period_end"] >= start
    ][-40:]
    result["window_start"] = start
    result["coverage"] = (
        "Source file may lag newer press releases; latest is a file observation, not a claim of the latest national release. No observations in window means missing coverage."
    )
    return json.dumps(result, ensure_ascii=False, allow_nan=False)


def metrics(bundle):
    result = {}
    for alias, entry in bundle.get("series", {}).items():
        latest = entry.get("latest")
        unit = entry.get("unit", "unknown")
        value = latest["value"] if latest else None
        format_name = "workbook" if entry.get("source_url") in WORKBOOKS.values() else "SDMX"
        formula = entry.get(
            "formula",
            f"Official NSDP {format_name} "
            + str(entry.get("indicator", alias))
            + "; unit multiplier applied "
            + str(entry.get("unit_multiplier_applied", "unknown")),
        )
        if entry.get("base_period"):
            formula += "; price base " + entry["base_period"]
        if latest and latest.get("attributes", {}).get("preliminary"):
            formula += "; preliminary observation"
        if unit == "percent":
            value = value / 100 if value is not None else None
            unit = "fraction"
            formula += "; raw percent divided by 100"
        if entry.get("source_basis") == "dated_official_file_retrieved_later":
            formula += "; official file dated " + entry["server_modified_at"] + ", retrieved later"
        if entry.get("source_basis") == ARCHIVE_BASIS:
            formula += "; verified archive observed " + entry["archive_verified_at"]
        if entry.get("reason"):
            formula += "; " + entry["reason"]
        formula += (
            "; source status "
            + entry["status"]
            + "; observation is not necessarily the latest official release"
        )
        result[alias] = {
            "value": value,
            "unit": unit,
            "formula": formula,
            "source": entry.get("source_url", "NSDP Vietnam; unavailable"),
            "asof": latest["period_end"] if latest else bundle.get("asof"),
            "status": entry["status"] if latest else "missing",
        }
        if entry.get("published"):
            result[alias]["published"] = entry["published"]
    return result
