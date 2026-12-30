import contextlib
import csv
import io
import json
import os
import subprocess
import sys
import unittest

from helpers import EXAMPLES, ROOT, Fixture, order, refund, ticket
from support_bot_audit.cli import main


class CLITests(Fixture):
    def setUp(self):
        super().setUp()
        self.base = [
            "--tickets", str(EXAMPLES / "gorgias_tickets.csv"),
            "--orders", str(EXAMPLES / "shopify_orders.csv"),
            "--as-of", "2026-12-30",
        ]

    def run_cli(self, *args, base=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(self.base if base is None else base) + list(args))
        return code, out.getvalue(), err.getvalue()

    def test_bundled_gorgias_example(self):
        code, out, err = self.run_cli("--refunds", str(EXAMPLES / "refunds.csv"), "--format", "json", "--cost-per-chat", "0.99")
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        outcomes = {t["ticket_id"]: t["outcome"] for t in report["tickets"]}
        self.assertEqual({k for k, v in outcomes.items() if v == "false_resolution"},
                         {"G101", "G102", "G103", "G111"})
        self.assertEqual(outcomes["G110"], "unresolved")
        self.assertEqual(outcomes["G109"], "needs_review")
        self.assertEqual(report["summary"]["tickets"], 13)
        self.assertEqual(report["summary"]["refunded_after_resolution"], {"USD": "88.00"})

    def test_bundled_zendesk_example(self):
        code, out, err = self.run_cli("--tickets", str(EXAMPLES / "zendesk_tickets.csv"), "--format", "json")
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertEqual(report["summary"]["tickets"], 17)

    def test_all_formats(self):
        expected = {
            "text": "Flagged tickets",
            "md": "# Support bot audit",
            "markdown": "# Support bot audit",
            "html": "<!DOCTYPE html>",
            "csv": "ticket_id,outcome",
            "json": '"schema_version"',
        }
        for fmt, needle in expected.items():
            with self.subTest(fmt=fmt):
                code, out, err = self.run_cli("--format", fmt)
                self.assertEqual(code, 0, err)
                self.assertIn(needle, out)

    def test_summary_and_limit(self):
        _, out, _ = self.run_cli("--summary")
        self.assertNotIn("Flagged tickets", out)
        _, out, _ = self.run_cli("--summary", "--format", "json")
        self.assertNotIn("tickets", json.loads(out))
        _, out, _ = self.run_cli("--refunds", str(EXAMPLES / "refunds.csv"), "--limit", "1")
        self.assertIn("3 more", out)

    def test_csv_includes_all_when_requested(self):
        _, out, _ = self.run_cli("--format", "csv")
        rows = list(csv.DictReader(io.StringIO(out)))
        self.assertEqual({r["ticket_id"] for r in rows}, {"G101", "G102", "G103", "G106", "G108", "G109", "G113"})
        _, out, _ = self.run_cli("--format", "csv", "--all-tickets")
        self.assertEqual(len(list(csv.DictReader(io.StringIO(out)))), 13)

    def test_show_mapping_and_fields(self):
        code, out, _ = self.run_cli("--show-mapping", base=["--tickets", str(EXAMPLES / "zendesk_tickets.csv")])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)[0]["source"], "zendesk")
        code, out, _ = self.run_cli("--list-fields", base=[])
        self.assertEqual(code, 0)
        self.assertIn("handled_by_bot", out.splitlines())

    def test_mapping_override(self):
        row = ticket()
        row["Buyer"] = row.pop("customer_email")
        path = self.csv([row])
        code, out, err = self.run_cli("--map", "email=Buyer", "--format", "json", base=[
            "--tickets", path, "--orders", str(EXAMPLES / "shopify_orders.csv")])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["tickets"][0]["customer_email"], "buyer@example.com")

    def test_output_protection(self):
        path = self.dir / "audit.html"
        self.assertEqual(self.run_cli("--format", "html", "--output", str(path))[0], 0)
        original = path.read_text()
        self.assertEqual(self.run_cli("--output", str(path))[0], 2)
        self.assertEqual(path.read_text(), original)
        self.assertEqual(self.run_cli("--output", str(path), "--force", "--format", "json")[0], 0)
        json.loads(path.read_text())
        source = self.dir / "orders.csv"
        source.write_text((EXAMPLES / "shopify_orders.csv").read_text())
        code, _, err = self.run_cli("--orders", str(source), "--output", str(source), "--force")
        # The extra --orders appends the same orders; output must still never overwrite an input.
        self.assertEqual(code, 2)
        self.assertIn("overwrite an input", err)

    def test_invalid_options(self):
        cases = [
            ["--window", "0"], ["--window", "nan"], ["--window", "inf"],
            ["--cost-per-chat", "-1"], ["--cost-per-chat", ""],
            ["--as-of", "bad"], ["--timezone", "Nowhere/City"],
            ["--limit", "-2"], ["--cost-currency", "dollars"],
            ["--since", "2026-12-20", "--until", "2026-12-01"],
        ]
        for args in cases:
            with self.subTest(args=args):
                code, out, err = self.run_cli(*args)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn("error:", err)

    def test_missing_inputs(self):
        self.assertEqual(self.run_cli(base=[])[0], 2)
        self.assertEqual(self.run_cli(base=["--tickets", str(EXAMPLES / "gorgias_tickets.csv")])[0], 2)
        self.assertEqual(self.run_cli("--tickets", str(self.dir / "missing.csv"))[0], 2)

    def test_failure_exit_codes(self):
        clean = self.custom()[:4] + ["--as-of", "2026-12-30"]
        tickets = self.csv([ticket()])
        clean[1] = tickets
        self.assertEqual(self.run_cli("--fail-on", "review", base=clean)[0], 0)
        self.assertEqual(self.run_cli("--fail-on", "flagged", base=clean)[0], 0)
        self.assertEqual(self.run_cli("--fail-on", "review")[0], 1)
        self.assertEqual(self.run_cli("--refunds", str(EXAMPLES / "refunds.csv"), "--fail-on", "flagged")[0], 1)

    def test_warnings_and_quiet(self):
        _, _, err = self.run_cli()
        self.assertIn("without a refund timestamp", err)
        _, _, err = self.run_cli("--quiet")
        self.assertEqual(err, "")

    def custom(self, **kw):
        t = self.csv([ticket(**kw)])
        o = self.csv([order()])
        r = self.csv([refund()])
        return ["--tickets", t, "--orders", o, "--refunds", r, "--as-of", "2026-12-30"]

    def test_redaction(self):
        tickets = [
            ticket(),
            ticket(ticket_id="T2", created_at="2026-12-04", closed_at="", status="open",
                   subject="Private follow-up: buyer@example.com"),
        ]
        base = [
            "--tickets", self.csv(tickets), "--orders", self.csv([order()]),
            "--as-of", "2026-12-30", "--redact",
        ]
        for fmt in ["text", "json", "csv", "md", "html"]:
            with self.subTest(fmt=fmt):
                code, out, err = self.run_cli("--format", fmt, base=base)
                self.assertEqual(code, 0, err)
                self.assertNotIn("buyer@example.com", out)
                self.assertNotIn("Private follow-up", out)

    def test_escaping(self):
        base = self.custom(subject="<script>alert(1)</script>", ticket_id='=HYPERLINK("x")', agent="Bot | AI")
        _, out, _ = self.run_cli("--format", "html", base=base)
        self.assertNotIn("<script>", out)
        self.assertIn("&lt;script&gt;", out)
        _, out, _ = self.run_cli("--format", "csv", base=base)
        row = list(csv.DictReader(io.StringIO(out)))[0]
        self.assertTrue(row["ticket_id"].startswith("'="))
        _, out, _ = self.run_cli("--format", "md", base=base)
        self.assertNotIn("<script>", out)

    def test_module_entrypoint(self):
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        result = subprocess.run(
            [sys.executable, "-m", "support_bot_audit", *self.base, "--summary", "--quiet"],
            cwd=str(ROOT), env=env, text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Support bot audit", result.stdout)


if __name__ == "__main__":
    unittest.main()
