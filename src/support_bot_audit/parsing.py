"""Parsing helpers for timestamps, money, email addresses, and order numbers."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone, tzinfo
from decimal import Decimal, InvalidOperation
from typing import Optional


class InputError(ValueError):
    """An input file or option cannot be used."""


ZERO = Decimal("0")
UTC = timezone.utc

MONTHS = {
    name: i + 1
    for i, names in enumerate([
        ("jan", "january"), ("feb", "february"), ("mar", "march"),
        ("apr", "april"), ("may",), ("jun", "june"), ("jul", "july"),
        ("aug", "august"), ("sep", "sept", "september"), ("oct", "october"),
        ("nov", "november"), ("dec", "december"),
    ])
    for name in names
}


def parse_timezone(value: str) -> tzinfo:
    v = value.strip()
    if v.upper() in ("UTC", "Z", "GMT"):
        return UTC
    m = re.fullmatch(r"(?:UTC|GMT)?([+-])(\d{2})(?::?(\d{2}))?", v, re.I)
    if m:
        hours, minutes = int(m.group(2)), int(m.group(3) or 0)
        if hours > 23 or minutes > 59:
            raise InputError(f"invalid timezone '{value}'")
        delta = timedelta(hours=hours, minutes=minutes)
        return timezone(-delta if m.group(1) == "-" else delta)
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(v)
    except Exception as exc:
        raise InputError(
            f"invalid timezone '{value}'; use UTC, an offset such as -06:00, or an IANA name"
        ) from exc


def parse_datetime(
    value: str,
    where: str = "date",
    default_tz: tzinfo = UTC,
    day_first: bool = False,
    end_of_day: bool = False,
) -> datetime:
    """Parse common export timestamps and return an aware UTC datetime."""
    original = value
    v = value.strip().replace("\u202f", " ").replace("\u00a0", " ")
    try:
        if not v:
            raise ValueError("empty date")
        if re.fullmatch(r"\d{10}(?:\.\d+)?|\d{13}(?:\.\d+)?", v):
            n = float(v)
            if n >= 100000000000:
                n /= 1000
            return datetime.fromtimestamp(n, tz=UTC)

        tz: Optional[tzinfo] = None
        named = re.search(r"\s+(UTC|GMT|Z)$", v, re.I)
        if named:
            tz = UTC
            v = v[: named.start()].strip()

        m = re.match(r"^([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})(.*)$", v)
        if m:
            month = MONTHS[m.group(1).lower()]
            v = f"{int(m.group(3)):04d}-{month:02d}-{int(m.group(2)):02d}{m.group(4)}"
        else:
            m = re.match(r"^(\d{1,2})\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})(.*)$", v)
            if m:
                month = MONTHS[m.group(2).lower()]
                v = f"{int(m.group(3)):04d}-{month:02d}-{int(m.group(1)):02d}{m.group(4)}"

        m = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(.*)$", v)
        if m:
            year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
            rest = m.group(4)
        else:
            m = re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})(.*)$", v)
            if not m:
                raise ValueError("unrecognized date")
            a, b = int(m.group(1)), int(m.group(2))
            month, day = (b, a) if day_first else (a, b)
            year, rest = int(m.group(3)), m.group(4)

        hour = minute = second = micro = 0
        if not rest.strip():
            if end_of_day:
                hour, minute, second, micro = 23, 59, 59, 999999
        else:
            rest = re.sub(r"^(?:,\s*at\s+|,\s*|\s+at\s+)", " ", rest, flags=re.I)
            t = re.fullmatch(
                r"[T\s]+(\d{1,2}):(\d{2})(?::(\d{2})(?:[.,](\d{1,9}))?)?"
                r"\s*(AM|PM|A\.M\.|P\.M\.)?"
                r"\s*(Z|[+-]\d{2}(?::?\d{2})?|UTC|GMT)?",
                rest,
                re.I,
            )
            if not t:
                raise ValueError("unrecognized time")
            hour, minute = int(t.group(1)), int(t.group(2))
            second = int(t.group(3) or 0)
            micro = int((t.group(4) or "").ljust(6, "0")[:6] or 0)
            ampm = (t.group(5) or "").upper().replace(".", "")
            if ampm:
                if not 1 <= hour <= 12:
                    raise ValueError("invalid 12-hour time")
                hour = hour % 12 + (12 if ampm == "PM" else 0)
            off = t.group(6)
            if off:
                if tz is not None:
                    raise ValueError("multiple timezones")
                tz = parse_timezone(off)
        return datetime(
            year, month, day, hour, minute, second, micro, tzinfo=tz or default_tz
        ).astimezone(UTC)
    except (ValueError, KeyError, OverflowError, OSError) as exc:
        raise InputError(f"{where}: invalid date '{original}'") from exc


SYMBOLS = {
    "US$": "USD", "CA$": "CAD", "C$": "CAD", "A$": "AUD", "AU$": "AUD",
    "$": None, "€": "EUR", "£": "GBP", "¥": None,
}


def split_money(value: str, where: str = "amount") -> tuple[Decimal, Optional[str]]:
    """Parse money and return the amount plus any unambiguous currency code."""
    original = value
    v = value.strip().replace("\u00a0", " ").replace("\u2212", "-")
    if not v:
        return ZERO, None

    def fail() -> InputError:
        return InputError(f"{where}: invalid amount '{original}'")

    accounting = False
    if v.startswith("(") and v.endswith(")"):
        accounting = True
        v = v[1:-1].strip()

    signs = 0
    negative = accounting
    currencies: list[Optional[str]] = []

    m = re.match(r"^([+-])\s*", v)
    if m:
        signs += 1
        negative = negative or m.group(1) == "-"
        v = v[m.end():]

    for sym in sorted(SYMBOLS, key=len, reverse=True):
        if v.upper().startswith(sym):
            currencies.append(SYMBOLS[sym])
            v = v[len(sym):].strip()
            break
    else:
        m = re.match(r"^([A-Z]{3})\s*", v)
        if m:
            currencies.append(m.group(1))
            v = v[m.end():]

    m = re.match(r"^([+-])\s*", v)
    if m:
        signs += 1
        negative = negative or m.group(1) == "-"
        v = v[m.end():]

    for sym in sorted(SYMBOLS, key=len, reverse=True):
        if v.endswith(sym):
            currencies.append(SYMBOLS[sym])
            v = v[: -len(sym)].strip()
            break
    else:
        m = re.search(r"\s*([A-Z]{3})$", v)
        if m:
            currencies.append(m.group(1))
            v = v[: m.start()].strip()

    if len(currencies) > 1 or signs > 1 or (accounting and signs):
        raise fail()

    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", v):
        v = v.replace(",", "")
    elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+,\d{1,2}", v):
        v = v.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d+,\d{1,2}", v):
        v = v.replace(",", ".")
    elif not re.fullmatch(r"(?:\d+(?:\.\d*)?|\.\d+)", v):
        raise fail()
    try:
        amount = Decimal(v)
    except InvalidOperation as exc:
        raise fail() from exc
    if not amount.is_finite():
        raise fail()
    currency = currencies[0] if currencies else None
    return (-amount if negative else amount), currency


def parse_money(value: str, where: str = "amount") -> Decimal:
    return split_money(value, where)[0]


EMAIL_RE = re.compile(
    r"[A-Za-z0-9!#$%&'*+/=?^_{|}~.\-]+@"
    r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,}"
)


def normalize_email(value: str) -> str:
    m = EMAIL_RE.search(value.strip())
    return m.group(0).strip(".").casefold() if m else ""


def normalize_order(value: str) -> str:
    v = value.strip().lstrip("'").strip()
    m = re.match(r"^order\s*(?:number|no\.?|#)?\s*[:#-]?\s*(.*)$", v, flags=re.I)
    if m and m.group(1) and re.search(r"\d", m.group(1)):
        v = m.group(1)
    return v.lstrip("#").strip().casefold()


def status_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.strip().casefold()).strip("_")


TRUE = {"1", "true", "yes", "y", "t", "bot", "ai", "automated", "automation"}
FALSE = {"0", "false", "no", "n", "f", "human", "agent"}


def parse_bool(value: str, where: str = "value") -> Optional[bool]:
    v = value.strip().lower()
    if not v:
        return None
    if v in TRUE:
        return True
    if v in FALSE:
        return False
    raise InputError(f"{where}: invalid boolean '{value}' (use true/false or yes/no)")


def iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
