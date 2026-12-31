import contextlib
import io
import json
import unittest

from helpers import Fixture, order, refund, ticket

from support_bot_audit.parsing import InputError
from support_bot_audit.cli import main
from support_bot_audit.render import render


def followup(**kw):
    row = dict(
        ticket_id="T2",
        created_at="2026-12-04 10:00:00 -0600",
        closed_at="2026-12-04 11:00:00 -0600",
        status="closed",
        tags="shipping",
        subject="Delivery update",
    )
    row.update(kw)
    return ticket(**row)


class IntentTests(Fixture):
    def test_default_counts_all_and_intent_ignores_different_topics(self):
        rows = [ticket(), followup(tags="sizing", subject="Which size should I buy?")]
        self.assertEqual(self.first(tickets=rows)["outcome"], "false_resolution")
        report = self.audit(tickets=rows, repeat_match="intent")
        self.assertEqual(report["tickets"][0]["outcome"], "stayed_resolved")
        self.assertEqual(report["summary"]["ignored_repeat_contacts"], 1)
        self.assertIn("Ignored repeat contacts", render(report, "text"))

    def test_equivalent_topics_match(self):
        rows = [
            ticket(tags="", subject="Where is my parcel?"),
            followup(tags="", subject="Package has not arrived"),
        ]
        first = self.first(tickets=rows, repeat_match="intent")
        self.assertEqual(first["outcome"], "false_resolution")
        self.assertIn("same intent - shipping", first["evidence"][0]["description"])

    def test_explicit_intents_take_precedence(self):
        rows = [
            ticket(intent="shipping", tags="vip"),
            followup(intent="sizing", tags="vip", subject="Shipping question about size"),
        ]
        self.assertEqual(self.first(tickets=rows, repeat_match="intent")["outcome"], "stayed_resolved")
        rows[1]["intent"] = "delivery"
        self.assertEqual(self.first(tickets=rows, repeat_match="intent")["outcome"], "false_resolution")

    def test_generic_tags_do_not_create_matches(self):
        rows = [
            ticket(tags="vip", subject="Please cancel my order"),
            followup(tags="vip", subject="How do I clean this?"),
        ]
        self.assertEqual(self.first(tickets=rows, repeat_match="intent")["outcome"], "stayed_resolved")

    def test_address_change_is_separate_from_delivery(self):
        rows = [
            ticket(tags="", subject="Change shipping address"),
            followup(tags="", subject="Where is my parcel?"),
        ]
        self.assertEqual(self.first(tickets=rows, repeat_match="intent")["outcome"], "stayed_resolved")

    def test_unknown_intent_modes(self):
        rows = [ticket(), followup(tags="", subject="", transcript="")]
        report = self.audit(tickets=rows, repeat_match="intent")
        first = report["tickets"][0]
        self.assertEqual(first["outcome"], "needs_review")
        self.assertEqual(first["review_reasons"], ["repeat_contact"])
        self.assertEqual(report["summary"]["uncertain_repeat_contacts"], 1)
        self.assertEqual(
            self.first(tickets=rows, repeat_match="intent", unknown_intent="include")["outcome"],
            "false_resolution")
        self.assertEqual(
            self.first(tickets=rows, repeat_match="intent", unknown_intent="ignore")["outcome"],
            "stayed_resolved")
        # Unknown-intent handling is independent of undated refund handling.
        first = self.first(tickets=rows, repeat_match="intent", undated="flag")
        self.assertEqual(first["outcome"], "needs_review")
        self.assertEqual(first["reasons"], [])

    def test_transcript_fallback_and_similar_subjects(self):
        rows = [
            ticket(tags="", subject="", transcript="I would like to cancel."),
            followup(tags="", subject="Cancel purchase", transcript=""),
        ]
        self.assertEqual(self.first(tickets=rows, repeat_match="intent")["outcome"], "false_resolution")
        rows = [
            ticket(tags="", subject="Engraving on silver bracelet"),
            followup(tags="", subject="Re: engraving on silver bracelet"),
        ]
        first = self.first(tickets=rows, repeat_match="intent")
        self.assertEqual(first["outcome"], "false_resolution")
        self.assertIn("similar subjects", first["evidence"][0]["description"])

    def test_custom_rules_and_redaction(self):
        rows = [
            ticket(tags="", subject="Loyalty rewards disappeared", transcript=""),
            followup(tags="", subject="My reward points vanished", transcript=""),
        ]
        rules = {"loyalty": ["loyalty rewards", "reward points"]}
        report = self.audit(tickets=rows, repeat_match="intent", intent_rules=rules, redact=True)
        first = report["tickets"][0]
        self.assertEqual(first["outcome"], "false_resolution")
        description = first["evidence"][0]["description"]
        self.assertIn("loyalty", description)
        self.assertNotIn("vanished", description)

    def test_other_events_still_flag_tickets(self):
        rows = [ticket(), followup(tags="sizing", subject="Size question")]
        first = self.first(tickets=rows, refunds=[refund()], repeat_match="intent")
        self.assertEqual(first["outcome"], "false_resolution")
        self.assertEqual(first["reasons"], ["refund"])

    def test_invalid_library_options(self):
        with self.assertRaisesRegex(InputError, "repeat_match"):
            self.audit(intent_rules={"x": ["y"]})
        with self.assertRaises(InputError):
            self.audit(repeat_match="intent", intent_rules={"x": []})

    def call(self, *args):
        out, err = io.StringIO(), io.StringIO()
        tickets = self.csv([ticket(), followup(tags="", subject="Engraving error"), ])
        orders = self.csv([order()])
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["-t", tickets, "-o", orders, "--as-of", "2026-12-30", *map(str, args)])
        return code, out.getvalue(), err.getvalue()

    def test_cli_rules_and_protection(self):
        path = self.dir / "rules.json"
        path.write_text(json.dumps({"shipping": ["engraving error"]}), encoding="utf-8")
        code, out, err = self.call("--repeat-match", "intent", "--intent-rules", path, "--format", "json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["tickets"][0]["outcome"], "false_resolution")

        code, _, err = self.call("--repeat-match", "intent", "--intent-rules", path,
                                 "--output", path, "--force")
        self.assertEqual(code, 2)
        self.assertIn("must not overwrite", err)
        code, _, err = self.call("--intent-rules", path)
        self.assertEqual(code, 2)
        self.assertIn("require --repeat-match intent", err)

        for content in ["[]", '{"x": []}', '{"x": ["a"], "x": ["b"]}', "not json"]:
            with self.subTest(content=content):
                path.write_text(content, encoding="utf-8")
                code, _, _ = self.call("--repeat-match", "intent", "--intent-rules", path)
                self.assertEqual(code, 2)

    def test_default_settings_remain_compatible(self):
        self.assertNotIn("repeat_match", self.audit()["settings"])


if __name__ == "__main__":
    unittest.main()
