"""Expose all dated VN statement records without a silent four-period cap."""

import csv
import io
from datetime import date

from tradingagents.dataflows.errors import NoMarketDataError


def _published_rows(book, freq, cutoff):
    from desktop.vietnam import _published

    period = "years" if freq == "annual" else "quarters"
    return sorted(
        (row for row in book.get(period, ()) if _published(row, cutoff)),
        key=lambda row: (
            int(row["yearReport"]),
            int(row.get("lengthReport", 5)),
            str(row["publicDate"]),
        ),
    )


def latest(bundle):
    """All numeric fields for each most recent published quarter and year."""
    from desktop.financial_metrics import number, period

    result = {
        "scope": "Latest published period for each frequency and statement. Raw VND except "
                 "per-share/ratio/share-count fields. Rows for the same period can be revisions. "
                 "Cash flow as reported; identify cumulative vs discrete before summing. "
                 "Use the statement tools for the full retained history.",
        "source": "Vietcap published financial statements",
        "statements": {},
    }
    for kind in ("income", "balance", "cash"):
        book = bundle.get("statements", {}).get(kind, {})
        labels = book.get("fields", {})
        statement = {}
        included = set()
        for freq in ("quarterly", "annual"):
            rows = _published_rows(book, freq, bundle["analysis_date"])
            records = []
            last_period = period(rows[-1]) if rows else None
            for row in rows:
                if period(row) != last_period:
                    continue
                values = {
                    key: value
                    for key in labels
                    if (value := number(row.get(key))) is not None
                }
                if values:
                    included.update(values)
                    year, quarter = period(row)
                    suffix = f"Q{quarter}" if freq == "quarterly" else "FY"
                    records.append({
                        "period": f"{year}-{suffix}",
                        "published": str(row["publicDate"])[:10],
                        "values": values,
                    })
            statement[freq] = {"status": "available" if records else "unavailable", "records": records}
        statement["field_labels"] = {key: title for key, title in labels.items() if key in included}
        result["statements"][kind] = statement
    return result


def read(bundle, kind, freq="quarterly", cutoff=None):
    if not isinstance(freq, str) or freq.strip().lower() not in ("annual", "quarterly"):
        raise ValueError("Financial statement frequency must be annual or quarterly")
    freq = freq.strip().lower()
    cutoff = cutoff or bundle["analysis_date"]
    date.fromisoformat(cutoff)
    if cutoff > bundle["analysis_date"]:
        raise ValueError("Requested statement date is after the analysis snapshot")
    book = bundle["statements"][kind]
    rows = _published_rows(book, freq, cutoff)
    fields = [
        (key, title)
        for key, title in book["fields"].items()
        if any(row.get(key) is not None for row in rows)
    ]
    if not rows or not fields:
        raise NoMarketDataError(
            bundle["ticker"],
            detail=f"No labelled {freq} {kind} statement values published by {cutoff}",
        )
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Period / publication date", *[f"{title} [{key}]" for key, title in fields]])
    for row in rows:
        label = f"{row['yearReport']}{'-FY' if freq == 'annual' else '-Q' + str(row.get('lengthReport'))} public:{str(row['publicDate'])[:10]}"
        writer.writerow([label, *["" if row.get(key) is None else row[key] for key, _ in fields]])
    return (
        f"Vietcap {kind} financial statements published by {cutoff}; raw VND except per-share/ratio/share-count fields.\n"
        f"Retained provider records: {len(rows)} ({freq}); all eligible records in this snapshot, not an exhaustive filing archive.\n"
        "One source period/record per row. Repeated periods may be revisions; do not sum duplicate periods. "
        "Periods as reported; do not assume CFO quarter vs YTD. Empty cell is missing, not zero. "
        "Restated data are not a guaranteed point-in-time vintage.\n" + output.getvalue()
    )
