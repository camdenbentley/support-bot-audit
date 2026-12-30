import unittest
from decimal import Decimal

from support_bot_audit.parsing import (
    InputError, iso, normalize_email, normalize_order, parse_bool,
    parse_datetime, parse_money, parse_timezone, split_money,
)


class DateTests(unittest.TestCase):
    def test_supported_formats(self):
        cases = [
            ("2026-12-01 10:22:33 -0600", "2026-12-01T16:22:33Z"),
            ("2026-12-01 10:22:33 -06:00", "2026-12-01T16:22:33Z"),
            ("2026-12-01T16:22:33Z", "2026-12-01T16:22:33Z"),
            ("2026-12-01T16:22:33+00:00", "2026-12-01T16:22:33Z"),
            ("2026-12-01 16:22:33 UTC", "2026-12-01T16:22:33Z"),
            ("2026-12-01", "2026-12-01T00:00:00Z"),
            ("2026/12/01 16:22", "2026-12-01T16:22:00Z"),
            ("12/01/2026 10:22 AM", "2026-12-01T10:22:00Z"),
            ("12/01/2026 12:22 AM", "2026-12-01T00:22:00Z"),
            ("12/01/2026 12:22 PM", "2026-12-01T12:22:00Z"),
            ("Dec 1, 2026 10:22 PM", "2026-12-01T22:22:00Z"),
            ("December 1, 2026", "2026-12-01T00:00:00Z"),
            ("1 Dec 2026 08:00", "2026-12-01T08:00:00Z"),
            ("2026-12-01T16:22:33.1Z", "2026-12-01T16:22:33.100000Z"),
            ("2026-12-01T16:22:33.123456789Z", "2026-12-01T16:22:33.123456Z"),
            ("2026-12-01 22:00:00 +0530", "2026-12-01T16:30:00Z"),
        ]
        for value, expected in cases[:16]:
            with self.subTest(value=value):
                self.assertEqual(iso(parse_datetime(value)), expected)

    def test_unix_timestamps(self):
        self.assertEqual(iso(parse_datetime("1767225600")), "2026-01-01T00:00:00Z")
        self.assertEqual(iso(parse_datetime("1767225600000")), "2026-01-01T00:00:00Z")

    def test_day_first(self):
        self.assertEqual(iso(parse_datetime("02/03/2026", day_first=True)), "2026-03-02T00:00:00Z")
        self.assertEqual(iso(parse_datetime("02.03.2026", day_first=True)), "2026-03-02T00:00:00Z")

    def test_default_timezone(self):
        tz = parse_timezone("America/Chicago")
        self.assertEqual(iso(parse_datetime("2026-12-01 10:00", default_tz=tz)), "2026-12-01T16:00:00Z")
        self.assertEqual(iso(parse_datetime("2026-07-01 10:00", default_tz=tz)), "2026-07-01T15:00:00Z")
        self.assertEqual(iso(parse_datetime("2026-12-01 10:00Z", default_tz=tz)), "2026-12-01T10:00:00Z")

    def test_end_of_day(self):
        self.assertEqual(iso(parse_datetime("2026-12-01", end_of_day=True)), "2026-12-01T23:59:59.999999Z")
        self.assertEqual(iso(parse_datetime("2026-12-01 10:00", end_of_day=True)), "2026-12-01T10:00:00Z")

    def test_invalid_dates(self):
        for value in ["", "yesterday", "2026-02-30", "2026-13-01", "2026-12-01 25:00",
                      "2026-12-01 13:00 PM", "2026-12-01 10:00 +2500", "Foo 1, 2026",
                      "2026-12-01 10:00:00Z UTC", "12345"]:
            with self.subTest(value=value), self.assertRaises(InputError):
                parse_datetime(value, "file.csv:2")

    def test_invalid_timezone(self):
        for value in ["Mars/Olympus", "+99:00", "+01:99"]:
            with self.subTest(value=value), self.assertRaises(InputError):
                parse_timezone(value)


class MoneyTests(unittest.TestCase):
    def test_money(self):
        cases = {
            "": "0", "0": "0", "12.30": "12.30", "$1,234.56": "1234.56",
            "USD 20.00": "20.00", "20.00 EUR": "20.00", "-$5.00": "-5.00",
            "$-5.00": "-5.00", "($1,200.50)": "-1200.50", "€19,95": "19.95",
            "1.234,56 €": "1234.56", "£8": "8", ".50": "0.50", "−4.25": "-4.25",
            "US$ 7.00": "7.00", "+3": "3",
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(parse_money(value), Decimal(expected))

    def test_currency_detection(self):
        self.assertEqual(split_money("€3.00"), (Decimal("3.00"), "EUR"))
        self.assertEqual(split_money("CA$3.00"), (Decimal("3.00"), "CAD"))
        self.assertEqual(split_money("3.00 GBP"), (Decimal("3.00"), "GBP"))
        self.assertEqual(split_money("$3.00"), (Decimal("3.00"), None))

    def test_invalid_money(self):
        for value in ["abc", "NaN", "Infinity", "1e5", "--3", "12,34,56", "$3 EUR",
                      "$", "(-3)", "3.2.1", "1 000"]:
            with self.subTest(value=value), self.assertRaises(InputError):
                parse_money(value)

    def test_identifiers(self):
        self.assertEqual(normalize_email(" Maya <MAYA@Example.COM> "), "maya@example.com")
        self.assertEqual(normalize_email("mailto:a@example.com"), "a@example.com")
        self.assertEqual(normalize_email("no email"), "")
        self.assertEqual(normalize_order(" '#1001 "), "1001")
        self.assertEqual(normalize_order("Order #SC-1001"), "sc-1001")
        self.assertEqual(normalize_order("0012"), "0012")

    def test_booleans(self):
        self.assertTrue(parse_bool("Yes"))
        self.assertFalse(parse_bool("0"))
        self.assertIsNone(parse_bool(""))
        with self.assertRaises(InputError):
            parse_bool("maybe")


if __name__ == "__main__":
    unittest.main()
