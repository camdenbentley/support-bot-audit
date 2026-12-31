"""Link support conversations to orders and evaluate whether resolutions lasted."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

from .inputs import (
    SPAM, Event, Order, OrderIndex, ReaderOptions, Ticket, combine_events,
    read_events, read_orders, read_tickets,
)
from .intents import IntentMatcher, validate_rules
from .parsing import ZERO, InputError, iso, normalize_order

REFUND_KINDS = {"refund", "partial_refund"}
EXPLICIT = {"order_field", "subject", "transcript"}


@dataclass
class AuditOptions:
    window_days: float = 14
    as_of: Optional[datetime] = None
    cost_per_chat: Optional[Decimal] = None
    cost_currency: str = "USD"
    cost_scope: str = "bot"
    cost_basis: str = "all"
    email_match: str = "latest"
    repeat_scope: str = "customer"
    undated: str = "review"
    repeat_match: str = "all"
    unknown_intent: str = "review"
    intent_rules: Optional[dict[str, list[str]]] = None
    mature_only: bool = False
    redact: bool = False
    since: Optional[datetime] = None
    until: Optional[datetime] = None

    def validate(self) -> None:
        if not (0 < self.window_days <= 3650):
            raise InputError("--window must be greater than 0 and at most 3650 days")
        if self.cost_per_chat is not None and (
            not self.cost_per_chat.is_finite() or self.cost_per_chat < 0
        ):
            raise InputError("--cost-per-chat must be a non-negative amount")
        for name, allowed in (
            ("cost_scope", ("bot", "all")),
            ("cost_basis", ("all", "resolved")),
            ("email_match", ("latest", "all")),
            ("repeat_scope", ("customer", "order")),
            ("repeat_match", ("all", "intent")),
            ("unknown_intent", ("review", "include", "ignore")),
            ("undated", ("review", "flag", "ignore")),
        ):
            if getattr(self, name) not in allowed:
                raise InputError(f"invalid {name}: {getattr(self, name)}")
        if self.since and self.until and self.since > self.until:
            raise InputError("--since must not be after --until")
        if self.intent_rules is not None:
            validate_rules(self.intent_rules)
            if self.repeat_match != "intent":
                raise InputError("intent_rules requires repeat_match='intent'")
        if self.repeat_match != "intent" and self.unknown_intent != "review":
            raise InputError("unknown_intent requires repeat_match='intent'")


@dataclass
class Link:
    orders: list[str] = field(default_factory=list)
    method: str = "none"
    emails: set[str] = field(default_factory=set)
    unknown_refs: list[str] = field(default_factory=list)


def link_ticket(t: Ticket, index: OrderIndex, email_match: str = "latest") -> Link:
    link = Link()
    if t.email:
        link.emails.add(t.email)

    candidates = [
        ("order_field", index.explicit(t.order_ref)),
        ("subject", index.extract(t.subject)),
        ("transcript", index.extract(t.transcript)),
    ]
    for method, found in candidates:
        if found:
            link.orders = list(found)
            link.method = method
            break

    if t.order_ref:
        whole = index.lookup(t.order_ref)
        if whole is None:
            for part in re.split(r"[,;|]+", t.order_ref.strip("[] ")):
                part = part.strip().strip('"\'')
                if part and not index.lookup(part) and any(c.isdigit() for c in part):
                    key = normalize_order(part)
                    if key and key not in link.unknown_refs:
                        link.unknown_refs.append(key)

    if not link.orders and t.email:
        end = t.closed_at or t.created_at
        eligible: list[tuple[datetime, Order]] = []
        for o in index.by_email.get(t.email, []):
            created = o.created_at or o.paid_at
            if created is None or created <= end:
                eligible.append((created or t.created_at, o))
        if email_match == "all":
            eligible.sort(key=lambda x: (x[0], x[1].key))
            link.orders = [o.key for _, o in eligible]
        elif eligible:
            before = [x for x in eligible if x[0] <= t.created_at]
            pool = before or eligible
            latest = max(pool, key=lambda x: (x[0], x[1].key))
            link.orders = [latest[1].key]
        if link.orders:
            link.method = "email"

    for key in link.orders:
        o = index.orders[key]
        # Add the order's email when the ticket itself has no customer email.
        if not t.email and o.email:
            link.emails.add(o.email)
    return link


def money_str(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def rate(n: int, d: int) -> Optional[float]:
    return round(n / d, 4) if d else None


def add_money(target: dict[str, Decimal], currency: str, amount: Decimal) -> None:
    target[currency] = target.get(currency, ZERO) + amount


def serialize_money(values: dict[str, Decimal]) -> dict[str, str]:
    return {k: money_str(v) for k, v in sorted(values.items())}


def mask_email(email: str) -> str:
    if not email:
        return ""
    local, _, domain = email.partition("@")
    return (local[:1] + "***@" + domain) if domain else "***"


def describe_delay(start: datetime, end: datetime) -> str:
    hours = (end - start).total_seconds() / 3600
    if hours < 24:
        return f"{hours:.1f} hours later"
    return f"{hours / 24:.1f} days later"


@dataclass
class Finding:
    event: Event
    confirmed_time: bool = True
    uncertain_intent: bool = False


@dataclass
class TicketResult:
    ticket: Ticket
    link: Link
    reported: bool
    outcome: str
    findings: list[Finding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    window_complete: bool = True
    ignored_repeat_contacts: int = 0


def analyze(
    tickets: list[Ticket],
    orders: dict[str, Order],
    supplied: Optional[list[Event]] = None,
    options: Optional[AuditOptions] = None,
    warnings: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Analyze already-loaded records and return a JSON-serializable report."""
    opts = options or AuditOptions()
    opts.validate()
    warnings = list(warnings or [])
    as_of = opts.as_of or datetime.now().astimezone()
    if as_of.tzinfo is None:
        raise InputError("as_of must include a timezone")
    window = timedelta(days=opts.window_days)
    index = OrderIndex(orders)
    events = combine_events(index, list(supplied or []), warnings)

    visible: list[Ticket] = []
    excluded_spam = 0
    for original in tickets:
        if original.created_at > as_of:
            continue
        if original.status in SPAM:
            excluded_spam += 1
            continue
        t = replace(original)
        if t.closed_at and t.closed_at > as_of:
            t.closed_at = None
            t.resolved = False
            t.status = "open"
        visible.append(t)
    visible.sort(key=lambda t: (t.created_at, t.id))
    links = {t.id: link_ticket(t, index, opts.email_match) for t in visible}
    matcher = IntentMatcher(opts.intent_rules) if opts.repeat_match == "intent" else None
    uncertain_repeats: set[tuple[str, str]] = set()

    by_order: dict[str, list[Event]] = defaultdict(list)
    by_email_event: dict[str, list[Event]] = defaultdict(list)
    for e in events:
        if e.at is not None and e.at > as_of:
            continue
        if e.order:
            by_order[e.order].append(e)
        elif e.email:
            by_email_event[e.email].append(e)

    ticket_email: dict[str, list[Ticket]] = defaultdict(list)
    ticket_order: dict[str, list[Ticket]] = defaultdict(list)
    for t in visible:
        for email in links[t.id].emails:
            ticket_email[email].append(t)
        for key in links[t.id].orders:
            ticket_order[key].append(t)

    results: list[TicketResult] = []
    excluded_pending = 0
    unknown_reference_count = 0

    for t in visible:
        if opts.since and t.created_at < opts.since:
            continue
        if opts.until and t.created_at > opts.until:
            continue
        link = links[t.id]
        if link.unknown_refs:
            unknown_reference_count += 1
        reopened = t.status in ("reopened", "re_opened")
        reported = t.resolved or reopened
        complete = True
        if reported:
            base = t.closed_at or t.created_at
            complete = base + window <= as_of
        if opts.mature_only:
            base = t.closed_at if reported and t.closed_at else t.created_at
            if base + window > as_of:
                excluded_pending += 1
                continue
        if not reported:
            results.append(TicketResult(t, link, False, "unresolved"))
            continue

        r = TicketResult(t, link, True, "stayed_resolved", window_complete=complete)
        results.append(r)

        related: dict[str, Event] = {}
        for key in link.orders:
            for e in by_order.get(key, []):
                related[e.key] = e
        for key in link.unknown_refs:
            if key not in index.orders:
                for e in by_order.get(key, []):
                    related[e.key] = e
        for email in link.emails:
            for e in by_email_event.get(email, []):
                related[e.key] = e

        candidates: dict[str, Ticket] = {}
        if opts.repeat_scope == "customer":
            for email in link.emails:
                for other in ticket_email.get(email, []):
                    candidates[other.id] = other
        for key in link.orders:
            for other in ticket_order.get(key, []):
                other_link = links[other.id]
                if opts.repeat_scope == "order":
                    candidates[other.id] = other
                elif link.method in EXPLICIT or other_link.method in EXPLICIT:
                    candidates[other.id] = other

        if t.closed_at is None:
            r.notes.append("Resolved ticket has no closing time; timing could not be checked.")
            if t.reopens or t.reopened_at or reopened:
                related[f"reopen:{t.id}"] = Event(
                    key=f"reopen:{t.id}", kind="reopened", at=t.reopened_at,
                    email=t.email, detail="Ticket was reopened",
                )
        else:
            start, end = t.closed_at, t.closed_at + window
            for other in candidates.values():
                if other.id == t.id or other.agent_created:
                    continue
                if start < other.created_at <= end:
                    intent_label = ""
                    if matcher is not None:
                        match = matcher.compare(t, other)
                        if match.status == "different" or (
                            match.status == "unknown" and opts.unknown_intent == "ignore"
                        ):
                            r.ignored_repeat_contacts += 1
                            continue
                        if match.status == "match":
                            reason = match.reason.replace(":", " ")
                            intent_label = f" [same intent - {reason}]"
                        else:
                            intent_label = " [unknown intent]"
                            if opts.unknown_intent == "review":
                                uncertain_repeats.add((t.id, f"repeat:{other.id}"))
                    ev = Event(
                        key=f"repeat:{other.id}", kind="repeat_contact",
                        at=other.created_at, email=other.email,
                        detail=f"New ticket {other.id} ({other.channel}, {other.handler})" + intent_label
                        + (f": {other.subject}" if other.subject else ""),
                    )
                    related[ev.key] = ev

        if t.reopened_at and t.closed_at:
            if t.reopened_at <= t.closed_at:
                related[f"reopen:{t.id}"] = Event(
                    key=f"reopen:{t.id}", kind="reopened", at=None,
                    email=t.email,
                    detail=f"Ticket reopened at {iso(t.reopened_at)}, before its latest recorded closure",
                )
            else:
                related[f"reopen:{t.id}"] = Event(
                    key=f"reopen:{t.id}", kind="reopened", at=t.reopened_at,
                    email=t.email, detail="Ticket was reopened",
                )
        elif (t.reopens or reopened) and f"reopen:{t.id}" not in related:
            count = f"{t.reopens} time(s)" if t.reopens else "at least once"
            related[f"reopen:{t.id}"] = Event(
                key=f"reopen:{t.id}", kind="reopened", at=None,
                email=t.email, detail=f"Ticket reopened {count}",
            )

        for e in related.values():
            o = index.orders.get(e.order)
            if e.at is None:
                if opts.undated == "ignore":
                    continue
                if o and t.closed_at:
                    created = o.created_at or o.paid_at
                    if created and created > t.closed_at + window:
                        continue
                r.findings.append(Finding(e, False))
                continue
            if t.closed_at and t.closed_at < e.at <= t.closed_at + window:
                uncertain_intent = (t.id, e.key) in uncertain_repeats
                r.findings.append(Finding(e, not uncertain_intent, uncertain_intent))

        r.findings.sort(key=lambda f: (
            f.event.at is None,
            f.event.at.timestamp() if f.event.at else 0,
            f.event.kind,
            f.event.key,
        ))
        confirmed = any(f.confirmed_time for f in r.findings)
        uncertain = any(not f.confirmed_time for f in r.findings)
        undated_flagged = any(not f.confirmed_time and not f.uncertain_intent for f in r.findings)
        if confirmed or (undated_flagged and opts.undated == "flag"):
            r.outcome = "false_resolution"
        elif uncertain or r.notes:
            r.outcome = "needs_review"
        elif not link.orders:
            r.outcome = "unmatched"
        if not link.orders:
            r.notes.append("No matching Shopify order found.")
        if link.unknown_refs:
            r.notes.append(
                "Order field references order(s) absent from the order export: "
                + ", ".join("#" + k for k in link.unknown_refs)
            )

    if unknown_reference_count:
        warnings.append(
            f"{unknown_reference_count} ticket(s) reference an order number missing from the Shopify order export."
        )

    # Assign each monetary event to the most recent preceding resolution for additive breakdowns.
    assigned: dict[str, TicketResult] = {}
    event_lookup: dict[str, Event] = {}
    for r in results:
        for f in r.findings:
            e = f.event
            if not f.confirmed_time and opts.undated != "flag":
                continue
            if e.kind not in REFUND_KINDS | {"dispute"}:
                continue
            event_lookup[e.key] = e
            old = assigned.get(e.key)
            if old is None or attribution_key(r) > attribution_key(old):
                assigned[e.key] = r

    attributed: dict[str, list[Event]] = defaultdict(list)
    for key, r in assigned.items():
        attributed[r.ticket.id].append(event_lookup[key])

    def summarize(rows: list[TicketResult]) -> dict[str, Any]:
        counts = Counter(r.outcome for r in rows)
        total = len(rows)
        reported = sum(1 for r in rows if r.reported)
        refunds: dict[str, Decimal] = {}
        disputes: dict[str, Decimal] = {}
        reasons: Counter[str] = Counter()
        uncertain_refunds: set[str] = set()
        uncertain_events: dict[str, Event] = {}
        for r in rows:
            for e in attributed.get(r.ticket.id, []):
                if e.kind in REFUND_KINDS:
                    add_money(refunds, e.currency, e.amount)
                elif e.kind == "dispute":
                    add_money(disputes, e.currency, e.amount)
            for reason in {f.event.kind for f in r.findings
                           if f.confirmed_time or (opts.undated == "flag" and not f.uncertain_intent)}:
                reasons[reason] += 1
            for f in r.findings:
                if not f.confirmed_time and opts.undated == "review" and f.event.kind in REFUND_KINDS:
                    if f.event.key not in uncertain_refunds:
                        uncertain_refunds.add(f.event.key)
                        uncertain_events[f.event.key] = f.event
        pending_money: dict[str, Decimal] = {}
        for e in uncertain_events.values():
            add_money(pending_money, e.currency, e.amount)

        out: dict[str, Any] = {
            "tickets": total,
            "reported_resolved": reported,
            "true_resolved": counts["stayed_resolved"],
            "false_resolutions": counts["false_resolution"],
            "needs_review": counts["needs_review"],
            "unmatched": counts["unmatched"],
            "unresolved": counts["unresolved"],
            "incomplete_windows": sum(1 for r in rows if r.reported and not r.window_complete),
            "reported_resolution_rate": rate(reported, total),
            "true_resolution_rate": rate(counts["stayed_resolved"], total),
            "false_resolution_rate": rate(counts["false_resolution"], reported),
            "refunded_after_resolution": serialize_money(refunds),
            "disputed_after_resolution": serialize_money(disputes),
            "undated_refunds_for_review": serialize_money(pending_money),
            "reasons": dict(sorted(reasons.items())),
        }
        if opts.cost_per_chat is not None:
            scoped = [r for r in rows if opts.cost_scope == "all" or r.ticket.handler == "bot"]
            billed = [r for r in scoped if opts.cost_basis == "all" or r.reported]
            cost = opts.cost_per_chat * len(billed)
            real = sum(1 for r in scoped if r.outcome == "stayed_resolved")
            said = sum(1 for r in scoped if r.reported)
            false = sum(1 for r in billed if r.outcome == "false_resolution")
            out["cost"] = {
                "currency": opts.cost_currency,
                "scope": opts.cost_scope,
                "basis": opts.cost_basis,
                "billed_chats": len(billed),
                "cost_per_chat": str(opts.cost_per_chat),
                "total_cost": money_str(cost),
                "false_resolution_cost": money_str(opts.cost_per_chat * false),
                "cost_per_reported_resolution": money_str(cost / said) if said else None,
                "cost_per_real_resolution": money_str(cost / real) if real else None,
            }
        return out

    groups: dict[str, dict[str, list[TicketResult]]] = {
        "handler": defaultdict(list),
        "agent": defaultdict(list),
        "tag": defaultdict(list),
        "channel": defaultdict(list),
    }
    for r in results:
        t = r.ticket
        groups["handler"][t.handler].append(r)
        groups["agent"][t.agent].append(r)
        groups["channel"][t.channel].append(r)
        labels = list(dict.fromkeys(t.tags + [i for i in t.intents if i not in t.tags]))
        for label in labels or ["(untagged)"]:
            groups["tag"][label].append(r)

    breakdowns: dict[str, dict[str, Any]] = {}
    for group, values in groups.items():
        ordered = sorted(values.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        breakdowns[group] = {name: summarize(rows) for name, rows in ordered}

    rendered = []
    for r in results:
        rendered.append(render_ticket(r, index, opts, attributed.get(r.ticket.id, [])))

    summary = summarize(results)
    if opts.repeat_match == "intent":
        summary["ignored_repeat_contacts"] = sum(r.ignored_repeat_contacts for r in results)
        summary["uncertain_repeat_contacts"] = sum(
            f.uncertain_intent for r in results for f in r.findings
        )
    undated_count = sum(
        1 for r in results if any(not f.confirmed_time and f.event.kind in REFUND_KINDS for f in r.findings)
    )
    if undated_count:
        warnings.append(
            f"{undated_count} resolved ticket(s) link to refunds without a refund timestamp. "
            "Supply --refunds with dated refund records to verify timing; "
            f"current --undated mode: {opts.undated}."
        )
    if opts.cost_per_chat is not None and opts.cost_scope == "bot":
        if results and not any(r.ticket.handler == "bot" for r in results):
            warnings.append(
                "No bot-handled tickets detected; cost covers bot tickets only. "
                "Use --bot-agent to identify a bot or --cost-scope all."
            )

    return {
        "schema_version": 1,
        "settings": {
            "window_days": opts.window_days,
            "as_of": iso(as_of),
            "email_match": opts.email_match,
            "repeat_scope": opts.repeat_scope,
            **({"repeat_match": opts.repeat_match, "unknown_intent": opts.unknown_intent}
               if opts.repeat_match == "intent" else {}),
            "undated": opts.undated,
            "mature_only": opts.mature_only,
            "redacted": opts.redact,
        },
        "summary": summary,
        "matching": dict(sorted(Counter(r.link.method for r in results).items())),
        "excluded": {"spam": excluded_spam, "immature": excluded_pending},
        "breakdowns": breakdowns,
        "tickets": rendered,
        "warnings": list(dict.fromkeys(warnings)),
    }


def attribution_key(r: TicketResult) -> tuple:
    closed = r.ticket.closed_at
    return (
        closed.timestamp() if closed else float("-inf"),
        1 if r.link.method in EXPLICIT else 0,
        r.ticket.id,
    )


def render_ticket(
    r: TicketResult,
    index: OrderIndex,
    opts: AuditOptions,
    attributed: list[Event],
) -> dict[str, Any]:
    t = r.ticket
    flagged = r.outcome == "false_resolution"
    evidence = []
    reasons = []
    refunds: dict[str, Decimal] = {}
    for e in attributed:
        if e.kind in REFUND_KINDS:
            add_money(refunds, e.currency, e.amount)

    for f in r.findings:
        e = f.event
        o = index.orders.get(e.order)
        order_name = o.name if o else ("#" + e.order if e.order else "")
        label = e.kind.replace("_", " ")
        parts = [label]
        if order_name:
            parts.append(f"on order {order_name}")
        if e.kind in REFUND_KINDS or e.kind == "dispute" or (e.kind == "return" and e.amount):
            parts.append(f"{e.currency} {money_str(e.amount)}")
        if e.at:
            parts.append(f"at {iso(e.at)}")
            if t.closed_at:
                parts.append(f"({describe_delay(t.closed_at, e.at)})")
        else:
            parts.append("(timestamp unavailable)")
        if e.detail and not opts.redact:
            parts.append(f"- {e.detail}")
        elif e.detail and e.kind == "repeat_contact":
            parts.append("- " + e.detail.split(": ", 1)[0])
        if f.confirmed_time or (opts.undated == "flag" and not f.uncertain_intent):
            if e.kind not in reasons:
                reasons.append(e.kind)
        evidence.append({
            "type": e.kind,
            "at": iso(e.at),
            "order": order_name or None,
            "amount": money_str(e.amount) if e.kind in REFUND_KINDS | {"dispute", "return"} else None,
            "currency": e.currency if e.kind in REFUND_KINDS | {"dispute", "return"} else None,
            "timing_known": f.confirmed_time,
            "description": " ".join(parts),
        })

    uncertain_reasons = []
    for f in r.findings:
        if not f.confirmed_time and opts.undated != "flag" and f.event.kind not in uncertain_reasons:
            uncertain_reasons.append(f.event.kind)

    subject = t.subject
    agent = t.agent
    if opts.redact:
        subject = ""
    items: list[str] = []
    for key in r.link.orders:
        for item in index.orders[key].items:
            if item not in items:
                items.append(item)

    return {
        "ticket_id": t.id,
        "source": t.source,
        "status": t.status,
        "outcome": r.outcome,
        "flagged": flagged,
        "reasons": reasons,
        "review_reasons": uncertain_reasons,
        "customer_email": mask_email(t.email) if opts.redact else t.email,
        "handler": t.handler,
        "agent": agent,
        "channel": t.channel,
        "tags": list(dict.fromkeys(t.tags + t.intents)),
        "subject": subject,
        "created_at": iso(t.created_at),
        "closed_at": iso(t.closed_at),
        "match_method": r.link.method,
        "orders": [
            {
                "name": index.orders[k].name,
                "created_at": iso(index.orders[k].created_at),
                "financial_status": index.orders[k].financial,
            }
            for k in r.link.orders
        ],
        "items": [] if opts.redact else items,
        "refunded_after_resolution": serialize_money(refunds),
        "window_complete": r.window_complete,
        "evidence": evidence,
        "notes": list(r.notes) if not opts.redact else [
            n for n in r.notes if not n.startswith("Order field references")
        ],
    }


def run_audit(
    tickets: list[str],
    orders: list[str],
    refunds: Optional[list[str]] = None,
    returns: Optional[list[str]] = None,
    options: Optional[AuditOptions] = None,
    reader: Optional[ReaderOptions] = None,
    mapping: Optional[dict[str, str]] = None,
    source: str = "auto",
    bot_agents: Optional[list[str]] = None,
    bot_tags: Optional[list[str]] = None,
    resolved_statuses: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Load CSV files and run a complete audit."""
    reader = reader or ReaderOptions()
    warnings: list[str] = []
    ticket_rows = read_tickets(
        tickets, warnings, reader, mapping, source,
        extra_resolved=resolved_statuses, bot_agents=bot_agents, bot_tags=bot_tags,
    )
    order_rows = read_orders(orders, warnings, reader)
    index = OrderIndex(order_rows)
    events: list[Event] = []
    if refunds:
        events.extend(read_events(refunds, index, warnings, reader, "refund", "refund"))
    if returns:
        events.extend(read_events(returns, index, warnings, reader, "return", "return"))

    if refunds and returns:
        refund_signatures = {
            (e.kind, e.at, e.amount, e.currency, e.order, e.email, e.detail)
            for e in events if e.key.startswith("refund:")
        }
        events = [
            e for e in events
            if not (
                e.key.startswith("return:")
                and (e.kind, e.at, e.amount, e.currency, e.order, e.email, e.detail) in refund_signatures
            )
        ]
    return analyze(ticket_rows, order_rows, events, options, warnings)
