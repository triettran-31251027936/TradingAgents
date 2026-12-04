"""Observe HOSE odd-lot top of book from TVSI's public board, without trading."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
import json
import time

from desktop.market_board import phase
from desktop.paper import tick
from desktop.vietnam import TZ, digest, symbol

SOURCE = "https://prs.tvsi.com.vn/banggia/hsx/odd"
WS_URL = "wss://streamprs.tvsi.com.vn:5000/ws"
BASE64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/="
MAX_DECODED = 4_000_000


def valid_for(quote, ticker, analysis_date):
    return bool(
        quote and quote.get("status") == "observed" and quote.get("ticker") == ticker
        and str(quote.get("observed_at", ""))[:10] == analysis_date
    )


def decode(frame):
    """Decode the LZ-String Base64 wire format used by the public board."""
    if not isinstance(frame, str) or not frame or len(frame) > 1_000_000:
        raise ValueError("Invalid TVSI frame")
    codes = (BASE64.index(char) for char in frame)
    bits = ((code >> bit) & 1 for code in codes for bit in range(5, -1, -1))

    def read(width):
        value = 0
        for bit in range(width):
            value |= next(bits) << bit
        return value

    try:
        start = read(2)
        if start not in (0, 1):
            raise ValueError("Empty TVSI message")
        previous = chr(read(8 if start == 0 else 16))
        dictionary = ["", "", "", previous]
        width, remaining = 3, 4
        result, size = [previous], 1
        while size <= MAX_DECODED:
            code = read(width)
            if code in (0, 1):
                dictionary.append(chr(read(8 if code == 0 else 16)))
                code = len(dictionary) - 1
                remaining -= 1
            elif code == 2:
                # The wire format encodes UTF-16 code units.
                raw = "".join(result).encode("utf-16-le", "surrogatepass").decode("utf-16-le")
                return json.loads(raw)
            if remaining == 0:
                remaining = 1 << width
                width += 1
            if code < len(dictionary):
                entry = dictionary[code]
            elif code == len(dictionary):
                entry = previous + previous[0]
            else:
                raise ValueError("Invalid TVSI dictionary code")
            if not entry:
                raise ValueError("Invalid TVSI dictionary entry")
            result.append(entry)
            size += len(entry)
            dictionary.append(previous + entry[0])
            remaining -= 1
            previous = entry
            if remaining == 0:
                remaining = 1 << width
                width += 1
    except (StopIteration, UnicodeError) as exc:
        raise ValueError("Incomplete TVSI frame") from exc
    raise ValueError("TVSI decoded message exceeds limit")


def _row_fields(message, ticker):
    matches = [row for row in message.split("$") if row.startswith(ticker + "|")]
    if not matches:
        return None
    if len(matches) != 1:
        raise ValueError("Duplicate TVSI issuer row")
    fields = {}
    for prop in matches[0].split("|")[1:]:
        if "*" not in prop:
            continue
        index, value, *_ = prop.split("*", 2)
        if index in fields:
            raise ValueError("Duplicate TVSI issuer field")
        fields[index] = value
    return fields


def _integer(fields, index, multiplier=1, *, allow_zero=False):
    try:
        value = Decimal(fields.get(index, "")) * multiplier
    except InvalidOperation:
        return None
    minimum = 0 if allow_zero else 1
    return int(value) if value.is_finite() and minimum <= value < 10**12 and value == int(value) else None


def board_row(message, ticker):
    fields = _row_fields(message, ticker)
    if not fields or fields.get("47") != "HSX":
        raise ValueError("No unique HOSE issuer row")
    return {
        "best_bid_vnd": _integer(fields, "76", 1000), "best_bid_shares": _integer(fields, "77"),
        "best_ask_vnd": _integer(fields, "82", 1000), "best_ask_shares": _integer(fields, "83"),
        "last_match_vnd": _integer(fields, "66", 1000), "last_match_shares": _integer(fields, "69"),
        "cumulative_shares": _integer(fields, "70", allow_zero=True),
        "cumulative_value_vnd": _integer(fields, "71", allow_zero=True),
    }


class OddLotTape:
    """Reconcile explicit prints within one uninterrupted public connection."""

    def __init__(self, ticker, initial_total, initial_value=None):
        self.ticker = ticker
        self.total = initial_total
        self.value = initial_value
        self.verified = []
        self.ambiguous = 0
        self.invalidated = False

    def update(self, message, observed, server_clock):
        if self.invalidated:
            return
        fields = _row_fields(message, self.ticker)
        if not fields:
            return
        if "70" not in fields:
            if "71" in fields:
                self.value = None
            return
        current = _integer(fields, "70", allow_zero=True)
        current_value = _integer(fields, "71", allow_zero=True)
        previous, self.total = self.total, current
        previous_value = self.value
        if current != previous or "71" in fields:
            self.value = current_value
        if previous is None or current is None or previous == current:
            return
        if current < previous:
            self.invalidated = True
            self.ambiguous += 1
            return
        quantity = _integer(fields, "69")
        price = _integer(fields, "66", 1000)
        amount = current_value - previous_value if current_value is not None and previous_value is not None else None
        price_source = "explicit"
        if "66" not in fields and quantity and amount is not None and amount > 0 and amount % quantity == 0:
            price = amount // quantity
            price_source = "cumulative_value_delta"
        if (
            quantity != current - previous
            or price is None
            or (amount is not None and amount != price * quantity)
            or price % tick("HOSE", price)
            or server_clock is None
            or abs((observed - server_clock).total_seconds()) > 5
            or phase(observed, "HOSE") != "continuous"
            or phase(server_clock, "HOSE") != "continuous"
            or observed.date() != server_clock.date()
        ):
            self.ambiguous += 1
            return
        self.verified.append({
            "price_vnd": price, "shares": quantity, "price_source": price_source,
            "traded_value_delta_vnd": amount,
            "previous_cumulative_shares": previous, "cumulative_shares": current,
            "observed_at": observed.isoformat(), "board_server_clock": server_clock.isoformat(),
            "frame_sha256": digest(message),
        })


def observe(ticker, asof, *, sample_seconds=0):
    from websockets.exceptions import WebSocketException
    from websockets.sync.client import connect

    if not 0 <= sample_seconds <= 15:
        raise ValueError("Odd-lot sample window must be between 0 and 15 seconds")
    name = symbol(ticker)
    unavailable = {"status": "unavailable", "source": SOURCE, "ticker": name + ".VN"}
    now = datetime.now(TZ)
    if now.date().isoformat() != asof or phase(now, "HOSE") != "continuous":
        return {**unavailable, "reason": "No same-day continuous HOSE session"}
    try:
        with connect(WS_URL, origin="https://prs.tvsi.com.vn", open_timeout=4, close_timeout=1,
                     max_size=1_000_000) as ws:
            for kind in (4, 2, 3, 5, 6):
                ws.send(json.dumps({"msgType": kind}))
            end = time.monotonic() + 6
            stamp = row = observed = None
            while (left := end - time.monotonic()) > 0:
                frame = decode(ws.recv(timeout=left))
                if frame.get("msgType") == 1:
                    stamp = datetime.fromtimestamp(int(frame["message"]) / 1000, TZ)
                if frame.get("msgType") == 4:
                    row = board_row(frame["message"], name)
                    observed = datetime.now(TZ)
                if row is not None and stamp is not None:
                    break
            tape = OddLotTape(
                name, row["cumulative_shares"] if row else None,
                row["cumulative_value_vnd"] if row else None,
            )
            snapshot_clock = stamp
            end_sample = time.monotonic() + sample_seconds
            while (left := end_sample - time.monotonic()) > 0:
                try:
                    update = decode(ws.recv(timeout=left))
                except TimeoutError:
                    break
                current_time = datetime.now(TZ)
                if update.get("msgType") == 1:
                    stamp = datetime.fromtimestamp(int(update["message"]) / 1000, TZ)
                elif update.get("msgType") == 2:
                    tape.update(update["message"], current_time, stamp)
                elif update.get("msgType") == 4:
                    new_snapshot = board_row(update["message"], name)
                    tape.total = new_snapshot["cumulative_shares"]
                    tape.value = new_snapshot["cumulative_value_vnd"]
        if row is None or snapshot_clock is None or abs((observed - snapshot_clock).total_seconds()) > 5:
            raise ValueError("No timely server clock adjacent to the board snapshot")
        if phase(observed, "HOSE") != "continuous":
            raise ValueError("HOSE continuous session has ended")
        return {
            **unavailable, **row, "status": "observed",
            "observed_at": observed.isoformat(), "board_server_clock": snapshot_clock.isoformat(),
            "sample": {"seconds": sample_seconds, "reconciled_updates": tape.verified,
                       "ambiguous_updates": tape.ambiguous},
            "scope": "Odd-lot board snapshot. Observation/server time is not an exchange trade timestamp. "
                     "Displayed quantity is indicative and does not itself trigger a simulated fill.",
        }
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, WebSocketException) as exc:
        return {**unavailable, "reason": type(exc).__name__}
