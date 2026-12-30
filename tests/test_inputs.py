import unittest
from decimal import Decimal

from helpers import Fixture, order, ticket
from support_bot_audit.inputs import (
    classify, parse_overrides, read_orders, read_table, read_tickets,
    split_tags, ticket_mappings,
)
from support_bot_audit.parsing import InputError


class InputTests(Fixture):
    def load(self, rows, **kw):
        return read_tickets([self.csv(rows)], [], **kw)

    def test_vendor_layouts(self):
        layouts = [
            ("gorgias", {
                "Ticket ID": "1", "Creation date": "2026-12-02 10:00",
                "Closed date": "2026-12-02 11:00", "Initial channel": "email",
                "Assignee name": "AI Agent", "Assignee email": "bot@example.com",
                "Customer email": "buyer@example.com",
            }),
            ("zendesk", {
                "Id": "1", "Status": "solved", "Requester": "buyer@example.com",
                "Ticket created - Timestamp": "2026-12-02 10:00",
                "Solved - Timestamp": "2026-12-02 11:00", "Ticket channel": "web",
                "Ticket tags": "shipping damaged", "Assignee name": "Jordan",
            }),
            ("intercom", {
                "Conversation ID": "1", "Created at": "2026-12-02 10:00",
                "Last closed at": "2026-12-02 11:00", "Conversation state": "closed",
                "User email": "buyer@example.com", "Teammate assigned": "Fin",
            }),
            ("reamaze", {
                "slug": "1", "created_at": "2026-12-02 10:00",
                "archived_at": "2026-12-02 11:00", "status": "8",
                "author_email": "buyer@example.com", "tag_list": '["shipping", "vip"]',
                "category": "chat",
            }),
            ("shopify-inbox", {
                "Chat ID": "1", "Started at": "2026-12-02 10:00",
                "Ended at": "2026-12-02 11:00", "Shopper email": "buyer@example.com",
                "Handled by bot": "true",
            }),
            ("generic", {
                "id": "1", "created": "2026-12-02 10:00", "resolved_at": "2026-12-02 11:00",
                "email": "buyer@example.com", "status": "resolved", "agent": "Jordan",
            }),
        ]
        for source, row in layouts:
            with self.subTest(source=source):
                [t] = self.load([row])
                self.assertEqual(t.source, source)
                self.assertEqual(t.id, "1")
                self.assertEqual(t.email, "buyer@example.com")
                self.assertTrue(t.resolved)
                self.assertIsNotNone(t.closed_at)

    def test_reamaze_numeric_statuses(self):
        base = {"slug": "1", "created_at": "2026-12-02", "author_email": "a@example.com"}
        for status, expected in [("0", False), ("1", False), ("2", True), ("3", False), ("4", True), ("8", True)]:
            with self.subTest(status=status):
                [t] = self.load([dict(base, status=status)])
                self.assertEqual(t.resolved, expected)

    def test_mapping_override_and_disable(self):
        row = {"Case": "9", "Opened": "2026-12-02", "Buyer": "buyer@example.com",
               "State X": "fixed", "Status": "open"}
        overrides = parse_overrides([
            "ticket_id=Case", "created_at=Opened", "email=Buyer", "status=State X",
        ])
        [t] = self.load([row], overrides=overrides, extra_resolved=["fixed"])
        self.assertEqual((t.id, t.email, t.resolved), ("9", "buyer@example.com", True))
        [disabled] = self.load([ticket()], overrides={"order_number": ""})
        self.assertEqual(disabled.order_ref, "")

    def test_invalid_mappings(self):
        for value in ["email", "unknown=Email"]:
            with self.subTest(value=value), self.assertRaises(InputError):
                parse_overrides([value])
        with self.assertRaises(InputError):
            self.load([ticket()], overrides={"email": "Missing"})
        with self.assertRaises(InputError):
            self.load([ticket()], overrides={"email": "subject", "subject": "subject"})

    def test_override_across_multiple_files(self):
        a = self.csv([{"Reference": "1", "created_at": "2026-12-02", "status": "closed", "email": "a@example.com"}])
        b = self.csv([ticket(ticket_id="2")])
        maps = ticket_mappings([a, b], {"ticket_id": "Reference"})
        self.assertEqual(maps[0].describe()["ticket_id"], "Reference")
        self.assertEqual(maps[1].describe()["ticket_id"], "ticket_id")

    def test_bot_classification(self):
        cases = [
            ("AI Agent", None, [], "bot"),
            ("support_bot", None, [], "bot"),
            ("Talbot", None, [], "human"),
            ("Jordan Lee", None, [], "human"),
            ("Unassigned", None, [], "unknown"),
            ("Jordan Lee", True, [], "bot"),
            ("AI Agent", False, [], "human"),
            ("Unassigned", None, ["ai-resolved"], "bot"),
            ("Fin", None, [], "bot"),
        ]
        for agent, flag, tags, expected in cases:
            with self.subTest(agent=agent, flag=flag):
                self.assertEqual(classify(agent, flag, tags, "closed", [], []), expected)
        self.assertEqual(classify("Maya", None, [], "", ["maya"], []), "bot")
        self.assertEqual(classify("Maya", None, ["auto"], "", [], ["Auto"]), "bot")

    def test_assignee_email_never_used_as_customer(self):
        row = {"id": "1", "created_at": "2026-12-02", "status": "closed",
               "Assignee email": "agent@example.com", "Subject": "#1001"}
        [t] = self.load([row])
        self.assertEqual(t.email, "")

    def test_duplicate_message_rows_merge(self):
        rows = [ticket(transcript="First message"), ticket(transcript="Second message #1001")]
        [t] = self.load(rows)
        self.assertEqual(t.transcript, "First message\n\nSecond message #1001")

    def test_updated_snapshot(self):
        rows = [
            ticket(updated_at="2026-12-02 17:00Z", closed_at="2026-12-02 17:00Z"),
            ticket(status="open", updated_at="2026-12-03 17:00Z", closed_at="2026-12-02 17:00Z"),
        ]
        [t] = self.load(rows)
        self.assertFalse(t.resolved)

    def test_conflicting_duplicate_tickets(self):
        with self.assertRaisesRegex(InputError, "different customer emails"):
            self.load([ticket(), ticket(customer_email="other@example.com")])

    def test_required_ticket_columns(self):
        with self.assertRaisesRegex(InputError, "ticket_id"):
            self.load([{"created_at": "2026-12-02", "email": "a@example.com", "status": "closed"}])
        with self.assertRaisesRegex(InputError, "status or closed"):
            self.load([{"id": "1", "created_at": "2026-12-02", "email": "a@example.com"}])

    def test_invalid_ticket_values(self):
        for kw in [{"ticket_id": ""}, {"created_at": ""}, {"handled_by_bot": "perhaps"}, {"Reopens": "-1"}]:
            with self.subTest(kw=kw), self.assertRaises(InputError):
                self.load([ticket(**kw)])

    def test_invalid_email_warning(self):
        warnings = []
        path = self.csv([ticket(customer_email="not-an-email")])
        [t] = read_tickets([path], warnings)
        self.assertEqual(t.email, "")
        self.assertEqual(len(warnings), 1)

    def test_tags(self):
        self.assertEqual(split_tags('["A", "b", "a"]'), ["a", "b"])
        self.assertEqual(split_tags("a; b"), ["a", "b"])
        self.assertEqual(split_tags("a|b"), ["a", "b"])
        self.assertEqual(split_tags(""), [])
        row = {"Id": "1", "Requester": "a@example.com", "Created": "2026-12-02",
               "Status": "solved", "Ticket tags": "shipping damaged"}
        self.assertEqual(self.load([row])[0].tags, ["shipping", "damaged"])

    def test_csv_encodings_delimiters_and_multiline(self):
        text = 'id;created_at;status;email;transcript\n1;2026-12-02;closed;a@example.com;"line one\nline two"\n'
        for encoding in ["utf-8-sig", "utf-16", "utf-8"]:
            with self.subTest(encoding=encoding):
                path = self.dir / "encoded.csv"
                path.write_bytes(text.encode(encoding))
                [t] = read_tickets([str(path)], [])
                self.assertEqual(t.transcript, "line one\nline two")
        path = self.csv([ticket()], delimiter="\t")
        self.assertEqual(read_tickets([path], [])[0].id, "T1")

    def test_bad_csv_files(self):
        path = self.dir / "bad.csv"
        for content in [b"", b"a,a\n1,2\n", b"a,b\n1,2,3\n", b"\xff\x00bad", b'a,b\n"unterminated,2\n']:
            with self.subTest(content=content), self.assertRaises(InputError):
                path.write_bytes(content)
                read_table(path)
        with self.assertRaises(InputError):
            read_table(self.dir / "missing.csv")

    def test_shopify_line_items_not_summed(self):
        rows = [
            order(**{"Refunded Amount": "20", "Financial Status": "partially_refunded"}),
            {"Name": "#1001", "Lineitem name": "Second item"},
            {"Name": "", "Lineitem name": "Third item"},
        ]
        o = read_orders([self.csv(rows)], [])["1001"]
        self.assertEqual(o.refunded, Decimal("20"))
        self.assertEqual(o.total, Decimal("100"))
        self.assertEqual(len(o.items), 3)

    def test_repeated_order_values_not_summed(self):
        o = order(**{"Refunded Amount": "20"})
        loaded = read_orders([self.csv([o, dict(o)])], [])
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded["1001"].refunded, Decimal("20"))

    def test_order_header_variants(self):
        rows = [{"#order": "1001", "Email": "a@example.com", "Refunded Amount": "0"}]
        self.assertIn("1001", read_orders([self.csv(rows)], []))
        rows = [{"#": "1001", "Email": "a@example.com"}]
        self.assertIn("1001", read_orders([self.csv(rows)], []))
        with self.assertRaises(InputError):
            read_orders([self.csv([{"Email": "a@example.com"}])], [])

    def test_conflicting_orders(self):
        with self.assertRaisesRegex(InputError, "conflicting"):
            read_orders([self.csv([order(), order(Total="99")])], [])
        with self.assertRaisesRegex(InputError, "conflicting"):
            read_orders([self.csv([order(), order(Email="other@example.com")])], [])

    def test_orphan_order_continuation(self):
        with self.assertRaisesRegex(InputError, "missing order name"):
            read_orders([self.csv([{"Name": "", "Email": "a@example.com"}])], [])


if __name__ == "__main__":
    unittest.main()
