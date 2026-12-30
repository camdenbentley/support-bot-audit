from decimal import Decimal

from helpers import Fixture, order, refund, ticket
from support_bot_audit.audit import AuditOptions, analyze
from support_bot_audit.parsing import InputError, parse_datetime


class LinkingTests(Fixture):
    def two_orders(self):
        return [
            order(),
            order(**{"Name": "#1002", "Created at": "2026-12-01 12:00:00 -0600", "Id": "551234567890"}),
        ]

    def linked(self, t, orders=None, **kw):
        result = self.first(tickets=[t], orders=self.two_orders() if orders is None else orders, **kw)
        return [o["name"] for o in result["orders"]], result["match_method"]

    def test_order_field_precedes_subject_and_email(self):
        self.assertEqual(self.linked(ticket(subject="About #1002")), (["#1001"], "order_field"))

    def test_subject_precedes_transcript(self):
        t = ticket(order_number="", subject="Order 1001", transcript="Actually #1002")
        self.assertEqual(self.linked(t), (["#1001"], "subject"))

    def test_transcript_precedes_email(self):
        t = ticket(order_number="", transcript="Please check my order number 1001.")
        self.assertEqual(self.linked(t), (["#1001"], "transcript"))

    def test_email_uses_latest_order(self):
        t = ticket(order_number="", customer_email=" BUYER@example.com ")
        self.assertEqual(self.linked(t), (["#1002"], "email"))

    def test_email_all_orders(self):
        t = ticket(order_number="")
        self.assertEqual(self.linked(t, email_match="all"), (["#1001", "#1002"], "email"))

    def test_email_ignores_future_orders(self):
        future = [order(**{"Created at": "2026-12-10 10:00:00 -0600"})]
        self.assertEqual(self.linked(ticket(order_number=""), future), ([], "none"))

    def test_prefixed_and_multiple_orders(self):
        orders = [order(Name="SC-1001"), order(Name="SC-1002")]
        t = ticket(order_number="", transcript="I need help with sc-1001 and #SC-1002.")
        self.assertEqual(self.linked(t, orders), (["#SC-1001", "#SC-1002"], "transcript"))

    def test_multiple_orders_in_field(self):
        self.assertEqual(
            self.linked(ticket(order_number="1001, 1002")),
            (["#1001", "#1002"], "order_field"),
        )

    def test_internal_shopify_id(self):
        self.assertEqual(
            self.linked(ticket(order_number="551234567890")),
            (["#1002"], "order_field"),
        )

    def test_bare_numbers_and_partial_matches_do_not_link(self):
        t = ticket(order_number="", customer_email="other@example.com",
                   transcript="Call 1001 or read #10011 or #10010. Email #1001@example.com")
        self.assertEqual(self.linked(t), ([], "none"))

    def test_unknown_order_warns_and_falls_back(self):
        report = self.audit(tickets=[ticket(order_number="#9999")], orders=self.two_orders())
        self.assertEqual(report["tickets"][0]["match_method"], "email")
        self.assertTrue(any("missing" in w for w in report["warnings"]))

    def test_gift_recipient_explicit_order(self):
        t = ticket(customer_email="recipient@example.com")
        report = self.audit(tickets=[t], refunds=[refund()])
        self.assertEqual(report["tickets"][0]["reasons"], ["refund"])

    def test_order_from_ticket_without_email_links_repeat_contact(self):
        first = ticket(customer_email="")
        second = ticket(ticket_id="T2", created_at="2026-12-03", closed_at="", status="open", order_number="")
        report = self.audit(tickets=[first, second])
        self.assertEqual(report["tickets"][0]["reasons"], ["repeat_contact"])


class EventTests(Fixture):
    def test_stayed_resolved(self):
        report = self.audit()
        self.assertEqual(report["tickets"][0]["outcome"], "stayed_resolved")
        self.assertEqual(report["summary"]["true_resolution_rate"], 1.0)

    def test_refund_before_or_at_closure_is_ignored(self):
        for when in ["2026-12-02 10:30:00 -0600", "2026-12-02 11:00:00 -0600"]:
            with self.subTest(when=when):
                t = self.first(refunds=[refund(**{"Created at": when})])
                self.assertEqual(t["outcome"], "stayed_resolved")

    def test_window_boundary_and_custom_window(self):
        exact = refund(**{"Created at": "2026-12-16 11:00:00 -0600"})
        after = refund(**{"Created at": "2026-12-16 11:00:01 -0600"})
        self.assertTrue(self.first(refunds=[exact])["flagged"])
        self.assertFalse(self.first(refunds=[after])["flagged"])
        self.assertTrue(self.first(refunds=[after], window_days=15)["flagged"])
        self.assertFalse(self.first(refunds=[exact], window_days=3)["flagged"])

    def test_timezone_comparison(self):
        # 17:30 UTC is after 11:00 at -0600 (17:00 UTC).
        t = self.first(refunds=[refund(**{"Created at": "2026-12-02T17:30:00Z"})])
        self.assertTrue(t["flagged"])
        t = self.first(refunds=[refund(**{"Created at": "2026-12-02T16:30:00Z"})])
        self.assertFalse(t["flagged"])

    def test_partial_refund(self):
        t = self.first(refunds=[refund(Amount="25.50")])
        self.assertEqual(t["reasons"], ["partial_refund"])
        self.assertEqual(t["refunded_after_resolution"], {"USD": "25.50"})

    def test_cancellation(self):
        o = order(**{"Cancelled at": "2026-12-04 09:00:00 -0600"})
        self.assertEqual(self.first(orders=[o])["reasons"], ["cancellation"])

    def test_disputes_in_order_export(self):
        o = order(**{"Dispute date": "2026-12-05", "Dispute status": "lost"})
        report = self.audit(orders=[o])
        self.assertEqual(report["tickets"][0]["reasons"], ["dispute"])
        self.assertEqual(report["summary"]["disputed_after_resolution"], {"USD": "100.00"})
        self.assertEqual(report["summary"]["refunded_after_resolution"], {})

    def test_chargeback_and_return_events(self):
        t = self.first(refunds=[refund(Type="chargeback")])
        self.assertEqual(t["reasons"], ["dispute"])
        row = {"Order": "#1001", "Date": "2026-12-04", "Amount": "30"}
        report = self.audit(returns=[row])
        self.assertEqual(report["tickets"][0]["reasons"], ["return"])
        self.assertEqual(report["summary"]["refunded_after_resolution"], {})

    def test_failed_and_nonrefund_transactions_ignored(self):
        rows = [
            refund(Status="failed"),
            refund(**{"Refund ID": "R2", "Type": "charge"}),
            refund(**{"Refund ID": "R3", "Type": "dispute_reversal"}),
        ]
        self.assertFalse(self.first(refunds=rows)["flagged"])

    def test_unknown_event_type(self):
        with self.assertRaisesRegex(InputError, "unknown event type"):
            self.audit(refunds=[refund(Type="mystery")])

    def test_undated_modes(self):
        o = order(**{"Financial Status": "partially_refunded", "Refunded Amount": "12.00"})
        review = self.audit(orders=[o])
        self.assertEqual(review["tickets"][0]["outcome"], "needs_review")
        self.assertEqual(review["summary"]["refunded_after_resolution"], {})
        self.assertEqual(review["summary"]["undated_refunds_for_review"], {"USD": "12.00"})
        flagged = self.audit(orders=[o], undated="flag")
        self.assertEqual(flagged["tickets"][0]["outcome"], "false_resolution")
        self.assertEqual(flagged["summary"]["refunded_after_resolution"], {"USD": "12.00"})
        self.assertFalse(flagged["tickets"][0]["evidence"][0]["timing_known"])
        ignored = self.audit(orders=[o], undated="ignore")
        self.assertEqual(ignored["tickets"][0]["outcome"], "stayed_resolved")

    def test_dated_order_refund_column(self):
        o = order(**{"Financial Status": "refunded", "Refunded Amount": "100", "Refunded at": "2026-12-04"})
        self.assertEqual(self.first(orders=[o])["reasons"], ["refund"])

    def test_detailed_refunds_replace_aggregate(self):
        o = order(**{"Financial Status": "refunded", "Refunded Amount": "100"})
        report = self.audit(orders=[o], refunds=[refund(**{"Created at": "2026-12-02 10:30:00 -0600"})])
        self.assertEqual(report["tickets"][0]["outcome"], "stayed_resolved")

    def test_partial_detail_leaves_remainder_for_review(self):
        o = order(**{"Financial Status": "refunded", "Refunded Amount": "100"})
        t = self.first(orders=[o], refunds=[refund(Amount="30")])
        self.assertEqual(t["outcome"], "false_resolution")
        self.assertEqual(t["review_reasons"], ["partial_refund"])

    def test_refund_status_without_amount(self):
        full = self.first(orders=[order(**{"Financial Status": "refunded"})])
        self.assertEqual(full["evidence"][0]["amount"], "100.00")
        partial = self.first(orders=[order(**{"Financial Status": "partially_refunded"})])
        self.assertEqual(partial["review_reasons"], ["partial_refund"])

    def test_voided_order(self):
        t = self.first(orders=[order(**{"Financial Status": "voided"})])
        self.assertEqual(t["review_reasons"], ["cancellation"])

    def test_duplicate_refund_records_count_once(self):
        row = refund()
        report = self.audit(refunds=[row, dict(row)])
        self.assertEqual(report["summary"]["refunded_after_resolution"], {"USD": "100.00"})

    def test_conflicting_refund_ids(self):
        with self.assertRaisesRegex(InputError, "conflicting duplicate event"):
            self.audit(refunds=[refund(), refund(Amount="3")])

    def test_email_only_refund(self):
        row = {"Email": "buyer@example.com", "Date": "2026-12-04", "Amount": "-10.00"}
        t = self.first(refunds=[row])
        self.assertEqual(t["reasons"], ["refund"])
        self.assertEqual(t["refunded_after_resolution"], {"USD": "10.00"})

    def test_refund_for_unknown_explicit_order(self):
        report = self.audit(
            tickets=[ticket(order_number="9999", customer_email="")],
            refunds=[refund(**{"Order": "9999", "Email": "buyer@example.com"})],
        )
        self.assertEqual(report["tickets"][0]["reasons"], ["refund"])

    def test_shared_refund_counted_once_and_attributed_to_latest(self):
        second = ticket(ticket_id="T2", created_at="2026-12-02 12:00:00 -0600",
                        closed_at="2026-12-02 13:00:00 -0600", assignee="Jordan Lee")
        report = self.audit(tickets=[ticket(), second], refunds=[refund()])
        self.assertEqual(report["summary"]["false_resolutions"], 2)
        self.assertEqual(report["summary"]["refunded_after_resolution"], {"USD": "100.00"})
        self.assertEqual(report["breakdowns"]["handler"]["human"]["refunded_after_resolution"], {"USD": "100.00"})
        self.assertEqual(report["breakdowns"]["handler"]["bot"]["refunded_after_resolution"], {})

    def test_multiple_currencies_stay_separate(self):
        orders = [order(), order(Name="#1002", Email="b@example.com", Currency="EUR")]
        tickets = [ticket(), ticket(ticket_id="T2", customer_email="b@example.com", order_number="1002")]
        refunds = [refund(), refund(**{"Refund ID": "R2", "Order": "#1002", "Amount": "40"})]
        report = self.audit(tickets=tickets, orders=orders, refunds=refunds)
        self.assertEqual(report["summary"]["refunded_after_resolution"], {"EUR": "40.00", "USD": "100.00"})


class RepeatAndMetricTests(Fixture):
    def later(self, **kw):
        data = dict(ticket_id="T2", created_at="2026-12-04 10:00:00 -0600",
                    closed_at="", status="open", order_number="")
        data.update(kw)
        return ticket(**data)

    def test_repeat_contact_even_if_later_ticket_open(self):
        report = self.audit(tickets=[ticket(), self.later()])
        self.assertEqual(report["tickets"][0]["reasons"], ["repeat_contact"])
        self.assertEqual(report["summary"]["reported_resolved"], 1)
        self.assertEqual(report["summary"]["reported_resolution_rate"], 0.5)
        self.assertEqual(report["summary"]["true_resolution_rate"], 0)

    def test_overlapping_ticket_is_not_repeat_after_resolution(self):
        t = self.later(created_at="2026-12-02 10:30:00 -0600")
        self.assertFalse(self.audit(tickets=[ticket(), t])["tickets"][0]["flagged"])

    def test_spam_and_agent_created_tickets_not_repeat(self):
        for other in [self.later(status="spam"), self.later(**{"Created by an agent": "true"})]:
            with self.subTest(other=other):
                self.assertFalse(self.audit(tickets=[ticket(), other])["tickets"][0]["flagged"])

    def test_repeat_scope(self):
        orders = [order(), order(Name="#1002")]
        other = self.later(order_number="#1002")
        customer = self.audit(tickets=[ticket(), other], orders=orders)
        scoped = self.audit(tickets=[ticket(), other], orders=orders, repeat_scope="order")
        self.assertTrue(customer["tickets"][0]["flagged"])
        self.assertFalse(scoped["tickets"][0]["flagged"])

    def test_unrelated_customers(self):
        other = self.later(customer_email="someone@example.com")
        self.assertFalse(self.audit(tickets=[ticket(), other])["tickets"][0]["flagged"])

    def test_reopened_ticket(self):
        t = ticket(status="reopened", **{"Reopened at": "2026-12-03"})
        result = self.first(tickets=[t])
        self.assertEqual(result["reasons"], ["reopened"])
        t2 = ticket(Reopens="2")
        self.assertEqual(self.first(tickets=[t2])["outcome"], "needs_review")

    def test_open_ticket_with_old_closed_time_not_reported(self):
        t = self.first(tickets=[ticket(status="open")], refunds=[refund()])
        self.assertEqual(t["outcome"], "unresolved")

    def test_missing_closed_time(self):
        t = self.first(tickets=[ticket(closed_at="")])
        self.assertEqual(t["outcome"], "needs_review")

    def test_closed_before_created(self):
        with self.assertRaisesRegex(InputError, "closed before"):
            self.audit(tickets=[ticket(closed_at="2026-12-01")])

    def test_unmatched(self):
        t = self.first(tickets=[ticket(order_number="", customer_email="nobody@example.com")])
        self.assertEqual(t["outcome"], "unmatched")

    def test_as_of_excludes_future_data(self):
        report = self.audit(
            tickets=[ticket(), self.later(ticket_id="T3", created_at="2026-12-20")],
            refunds=[refund(**{"Created at": "2026-12-10"})],
            as_of=parse_datetime("2026-12-05"),
        )
        self.assertEqual(report["summary"]["tickets"], 1)
        self.assertEqual(report["summary"]["false_resolutions"], 0)
        self.assertEqual(report["summary"]["incomplete_windows"], 1)

    def test_as_of_before_closure(self):
        t = self.first(as_of=parse_datetime("2026-12-02 10:30:00 -0600"))
        self.assertEqual(t["outcome"], "unresolved")

    def test_mature_only_keeps_followups_as_context(self):
        report = self.audit(
            tickets=[ticket(), self.later()],
            as_of=parse_datetime("2026-12-05"), mature_only=True,
        )
        self.assertEqual(report["summary"]["tickets"], 0)
        self.assertEqual(report["excluded"]["immature"], 2)

    def test_date_filters_keep_followup_context(self):
        report = self.audit(tickets=[ticket(), self.later()], until=parse_datetime("2026-12-02 23:59"))
        self.assertEqual(report["summary"]["tickets"], 1)
        self.assertTrue(report["tickets"][0]["flagged"])

    def test_costs(self):
        tickets = [
            ticket(),
            ticket(ticket_id="T2", customer_email="b@example.com", order_number="1002"),
            ticket(ticket_id="T3", customer_email="c@example.com", order_number="", assignee="Human Person"),
        ]
        orders = [order(), order(Name="#1002", Email="b@example.com")]
        report = self.audit(tickets=tickets, orders=orders, refunds=[refund()], cost_per_chat=Decimal("0.99"))
        c = report["summary"]["cost"]
        self.assertEqual(c["billed_chats"], 2)
        self.assertEqual(c["total_cost"], "1.98")
        self.assertEqual(c["cost_per_real_resolution"], "1.98")
        self.assertEqual(c["false_resolution_cost"], "0.99")
        all_cost = self.audit(tickets=tickets, orders=orders, refunds=[refund()],
                              cost_per_chat=Decimal("1.50"), cost_scope="all")["summary"]["cost"]
        self.assertEqual(all_cost["total_cost"], "4.50")
        self.assertEqual(all_cost["cost_per_real_resolution"], "4.50")

    def test_cost_basis_and_zero_real_resolutions(self):
        other = self.later(customer_email="x@example.com")
        report = self.audit(tickets=[ticket(), other], refunds=[refund()],
                            cost_per_chat=Decimal("1"), cost_basis="resolved")
        self.assertEqual(report["summary"]["cost"]["billed_chats"], 1)
        self.assertIsNone(report["summary"]["cost"]["cost_per_real_resolution"])

    def test_breakdowns(self):
        report = self.audit(tickets=[ticket(tags="shipping, urgent", intent="shipping")])
        self.assertEqual(set(report["breakdowns"]["tag"]), {"shipping", "urgent"})
        self.assertIn("chat", report["breakdowns"]["channel"])
        untagged = self.audit(tickets=[ticket(tags="")])
        self.assertIn("(untagged)", untagged["breakdowns"]["tag"])

    def test_empty_exports(self):
        report = analyze([], {}, options=AuditOptions())
        self.assertEqual(report["summary"]["tickets"], 0)
