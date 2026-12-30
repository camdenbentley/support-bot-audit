"""Read helpdesk, Shopify order, and refund exports with automatic column mapping."""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from decimal import Decimal
from pathlib import Path
from typing import Optional

from .parsing import (
    UTC, ZERO, InputError, normalize_email, normalize_order, parse_bool,
    parse_datetime, split_money, status_key,
)


def normalize_header(name: str) -> str:
    return re.sub(r"[\W_]+", "_", name.replace("\ufeff", "").strip().casefold()).strip("_")


ALIASES: dict[str, list[str]] = {
    "ticket_id": [
        "ticket_id", "conversation_id", "chat_id", "ticket", "ticket_number",
        "ticket_no", "conversation_slug", "slug", "case_id", "case_number",
        "thread_id", "id",
    ],
    "email": [
        "customer_email", "requester_email", "customer_email_address",
        "requester_email_address", "contact_email", "user_email", "end_user_email",
        "user_contact_email", "customer_requester_email", "visitor_email",
        "sender_email", "author_email", "shopper_email", "buyer_email",
        "ticket_requester_email", "requester", "user_contact", "customer",
        "user", "contact", "email",
    ],
    "created_at": [
        "created_at", "creation_date", "created_date", "created_datetime",
        "ticket_created_timestamp", "ticket_created_time", "ticket_created_date",
        "ticket_created_at", "ticket_created", "created", "created_time",
        "start_time", "started_at", "conversation_started", "conversation_started_at",
        "conversation_created_at", "chat_started_at", "started", "start_date",
        "time_created", "date_created", "opened_at", "date", "timestamp",
    ],
    "closed_at": [
        "closed_at", "closed_date", "closed_datetime", "closed_time", "closed",
        "solved_at", "solved_timestamp", "solved_date", "solved_time", "solved",
        "resolved_at", "resolved_date", "resolved_datetime", "resolved_time",
        "resolved", "resolution_date", "last_closed_at", "last_closed",
        "last_closed_at_time", "last_solved_at", "date_closed", "date_solved",
        "date_resolved", "archived_at", "ended_at", "end_time", "conversation_closed_at",
        "ticket_solved_at", "ticket_closed_at", "ticket_solved_timestamp",
    ],
    "status": [
        "status", "ticket_status", "state", "conversation_state", "conversation_status",
        "chat_status", "current_status", "ticket_status_category", "status_category",
        "resolution_status", "is_closed",
    ],
    "channel": [
        "channel", "initial_channel", "ticket_channel", "conversation_channel",
        "source_channel", "source", "via", "conversation_source", "origin",
        "ticket_via", "channel_type", "type_of_channel", "category_name",
        "conversation_started_by_channel", "medium",
    ],
    "agent": [
        "assignee_name", "assignee", "assigned_to", "assigned_agent", "agent_name",
        "agent", "admin_user", "teammate_assigned", "assigned_teammate",
        "current_assignee", "ticket_assignee", "ticket_assignee_name",
        "teammate", "staff", "staff_name", "assigned_staff", "handled_by",
        "resolved_by", "closed_by", "assignee_email", "admin_assignee",
        "assignee_user_name", "owner", "admin_name",
    ],
    "handled_by_bot": [
        "handled_by_bot", "is_bot", "bot", "bot_handled", "resolved_by_bot",
        "bot_resolved", "ai_resolved", "resolved_by_ai", "ai_agent_resolved",
        "automated_resolution", "is_automated", "handled_by_ai", "fin_resolved",
        "ai_handled", "automated",
    ],
    "tags": [
        "tags", "ticket_tags", "tag_list", "conversation_tags", "labels", "tag",
        "topics", "conversation_topic",
    ],
    "intent": [
        "intent", "ai_intent", "detected_intent", "contact_reason", "category",
        "ticket_category", "ticket_type", "type",
    ],
    "subject": [
        "subject", "ticket_subject", "title", "conversation_title",
        "conversation_subject", "chat_subject", "topic",
    ],
    "order_number": [
        "order_number", "order_name", "order", "shopify_order", "shopify_order_number",
        "shopify_order_name", "order_no", "order_id", "shopify_order_id",
        "linked_order", "related_order", "external_order_id", "order_reference",
        "ticket_order_number", "custom_order_number",
    ],
    "transcript": [
        "transcript", "message_text", "messages", "message", "conversation",
        "description", "ticket_description", "body", "content", "first_message",
        "message_body", "initial_message", "conversation_transcript", "excerpt",
    ],
    "reopened_at": [
        "reopened_at", "reopen_at", "last_reopened_at", "reopened_date",
        "reopened_timestamp", "reopen_date",
    ],
    "reopens": [
        "reopens", "reopen_count", "reopened_count", "number_of_reopens",
        "count_of_reopens", "reopened", "reopens_count",
    ],
    "updated_at": [
        "updated_at", "updated", "updated_date", "last_updated_at",
        "last_updated", "ticket_updated_at", "updated_timestamp",
    ],
    "created_by_agent": [
        "created_by_an_agent", "created_by_agent", "agent_initiated",
    ],
}

ORDER_ALIASES: dict[str, list[str]] = {
    "name": ["name", "order", "order_name", "order_number", "order_no", "order_id", "id"],
    "id": ["id", "order_id", "shopify_order_id"],
    "email": ["email", "customer_email", "customer_email_address", "contact_email", "buyer_email"],
    "financial": ["financial_status", "payment_status", "financial_state"],
    "paid_at": ["paid_at", "payment_date"],
    "refunded": ["refunded_amount", "refund_amount", "total_refunded", "amount_refunded", "refunds"],
    "total": ["total", "order_total", "total_price", "order_total_price"],
    "cancelled_at": ["cancelled_at", "canceled_at", "cancelled_date", "canceled_date", "cancellation_date"],
    "created_at": ["created_at", "created", "order_date", "order_created_at", "date"],
    "currency": ["currency", "order_currency"],
    "lineitem": ["lineitem_name", "lineitem_title", "line_item_name", "product_name"],
    "refunded_at": ["refunded_at", "refund_date", "refund_at", "last_refunded_at", "refund_created_at"],
    "dispute_at": ["dispute_at", "dispute_date", "disputed_at", "chargeback_at", "chargeback_date", "dispute_initiated_at"],
    "dispute_status": ["dispute_status", "chargeback_status", "chargeback", "dispute"],
}

EVENT_ALIASES: dict[str, list[str]] = {
    "id": ["refund_id", "return_id", "dispute_id", "chargeback_id", "transaction_id", "id"],
    "order": ["order", "order_name", "order_number", "shopify_order", "shopify_order_number",
              "shopify_order_name", "name", "order_id", "shopify_order_id", "order_no"],
    "email": ["email", "customer_email", "requester_email", "buyer_email"],
    "date": ["created_at", "refunded_at", "refund_date", "processed_at", "transaction_date",
             "initiated_at", "dispute_date", "disputed_at", "return_date", "returned_at",
             "requested_at", "date", "timestamp", "created", "cancelled_at", "canceled_at"],
    "amount": ["amount", "refunded_amount", "refund_amount", "total", "value", "dispute_amount"],
    "type": ["type", "kind", "event_type", "transaction_type", "event"],
    "status": ["status", "refund_status", "transaction_status", "return_status", "dispute_status"],
    "currency": ["currency", "presentment_currency", "currency_code"],
    "reason": ["reason", "note", "notes", "description", "details"],
}


@dataclass
class Table:
    path: str
    headers: list[str]
    rows: list[tuple[int, dict[int, str]]]

    def column(self, wanted: str) -> Optional[int]:
        for i, h in enumerate(self.headers):
            if h == wanted:
                return i
        key = normalize_header(wanted)
        for i, h in enumerate(self.headers):
            if normalize_header(h) == key and (key or h.strip() == wanted.strip()):
                return i
        return None


def read_table(path: str | Path) -> Table:
    p = Path(path)
    try:
        raw = p.read_bytes()
    except OSError as exc:
        raise InputError(f"{p}: {exc.strerror or exc}") from exc
    try:
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = raw.decode("utf-16")
        else:
            text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError(f"{p}: save the file as UTF-8 or UTF-16 CSV") from exc
    if not text.strip():
        raise InputError(f"{p}: file is empty")
    try:
        first = ""
        for line in text.splitlines():
            if line.strip():
                first = line
                break
        delimiter = ","
        counts = [(len(next(csv.reader([first], delimiter=d))), d) for d in [",", "\t", ";"]]
        delimiter = max(counts, key=lambda x: x[0])[1]
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        headers: list[str] = []
        rows: list[tuple[int, dict[int, str]]] = []
        for values in reader:
            if not any(v.strip() for v in values):
                continue
            if not headers:
                headers = [v.replace("\ufeff", "").strip() for v in values]
                seen: set[str] = set()
                for h in headers:
                    k = normalize_header(h)
                    if k and k in seen:
                        raise InputError(f"{p}: duplicate column '{h}'")
                    seen.add(k)
                continue
            if len(values) > len(headers) and any(v.strip() for v in values[len(headers):]):
                raise InputError(f"{p}:{reader.line_num}: more fields than header columns")
            rows.append((reader.line_num, {i: v.strip() for i, v in enumerate(values[:len(headers)])}))
    except (csv.Error, StopIteration) as exc:
        raise InputError(f"{p}: invalid CSV: {exc}") from exc
    if not headers:
        raise InputError(f"{p}: no CSV header found")
    return Table(str(p), headers, rows)


@dataclass
class Mapping:
    table: Table
    columns: dict[str, int]
    source: str = "generic"

    def describe(self) -> dict[str, str]:
        return {k: self.table.headers[v] for k, v in self.columns.items()}

    def get(self, row: dict[int, str], name: str) -> str:
        idx = self.columns.get(name)
        return row.get(idx, "") if idx is not None else ""


def parse_overrides(values: list[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for value in values:
        if "=" not in value:
            raise InputError(f"--map expects FIELD=COLUMN, got '{value}'")
        key, col = value.split("=", 1)
        key = key.strip()
        if key not in ALIASES:
            raise InputError(
                f"unknown mapping field '{key}'; choose from: {', '.join(ALIASES)}"
            )
        result[key] = col.strip()
    return result


def detect_source(table: Table) -> str:
    h = {normalize_header(x) for x in table.headers}
    if "initial_channel" in h and ("creation_date" in h or "closed_date" in h):
        return "gorgias"
    if "slug" in h and ("tag_list" in h or "author_email" in h or "category" in h):
        return "reamaze"
    if any(x.startswith("requester") for x in h) or "ticket_channel" in h or "solved_timestamp" in h:
        return "zendesk"
    if "conversation_id" in h and (
        h & {"teammate_assigned", "user_email", "conversation_state", "admin_user",
             "last_closed_at", "user_contact_email", "conversation_title", "fin_resolved"}
    ):
        return "intercom"
    if h & {"chat_id", "shopper_email", "visitor_email"}:
        return "shopify-inbox"
    return "generic"


def build_mapping(
    table: Table,
    aliases: dict[str, list[str]],
    overrides: Optional[dict[str, str]] = None,
    source: str = "generic",
    allow_missing_overrides: bool = False,
) -> Mapping:
    columns: dict[str, int] = {}
    used: set[int] = set()
    disabled: set[str] = set()
    for key, wanted in (overrides or {}).items():
        if key not in aliases:
            raise InputError(f"unknown mapping field '{key}'")
        if not wanted:
            disabled.add(key)
            continue
        idx = table.column(wanted)
        if idx is None:
            if allow_missing_overrides:
                continue
            raise InputError(
                f"{table.path}: mapped column '{wanted}' for {key} not found; "
                f"available columns: {', '.join(table.headers)}"
            )
        if idx in used:
            raise InputError(f"{table.path}: column '{wanted}' is mapped to more than one field")
        columns[key] = idx
        used.add(idx)

    for key, names in aliases.items():
        if key in columns or key in disabled:
            continue
        candidates = list(names)
        if source == "reamaze":
            if key == "email":
                candidates = ["author_email", "author"] + candidates
            elif key == "channel":
                candidates = ["category", "category_name"] + candidates
        if aliases is ORDER_ALIASES:
            # Shopify's first header is sometimes written as "#".
            if key == "name":
                for i, h in enumerate(table.headers):
                    if h.strip() in ("#", "#order", "#Order"):
                        if i not in used:
                            columns[key] = i
                            used.add(i)
                        break
                if key in columns:
                    continue
        for name in candidates:
            found = None
            for i, h in enumerate(table.headers):
                if normalize_header(h) == name and i not in used:
                    found = i
                    break
            if found is not None:
                columns[key] = found
                used.add(found)
                break
    return Mapping(table, columns, source)


RESOLVED = {
    "resolved", "solved", "closed", "done", "archived", "complete", "completed",
    "auto_done", "ai_agent_done", "ai_resolved", "resolved_by_ai", "bot_resolved",
    "auto_resolved", "autoresolved", "automatically_resolved", "ended", "finished",
}
REAMAZE_STATUS = {
    "0": "open", "1": "responded", "2": "done", "3": "spam", "4": "archived",
    "5": "on_hold", "6": "auto_done", "7": "ai_agent_assigned",
    "8": "ai_agent_done", "9": "spam",
}
SPAM = {"spam", "deleted", "trash", "junk"}

BOT_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:ai|a\.i\.|bot|bots|chatbot|chatbots|automation|automated|"
    r"automatic|virtual assistant|autopilot|sidekick)(?:$|[^a-z0-9])",
    re.I,
)
BOT_TAGS = {
    "ai", "bot", "ai_agent", "ai_resolved", "ai_agent_resolved", "resolved_by_ai",
    "resolved_by_bot", "bot_resolved", "handled_by_bot", "handled_by_ai",
    "automated_resolution", "ai_automated", "fin_resolved", "fin_ai",
    "ai_agent_automated", "automated", "automate_resolved",
}


def split_tags(value: str) -> list[str]:
    v = value.strip()
    if not v:
        return []
    parts: list[str]
    if v.startswith("["):
        try:
            data = json.loads(v)
            if isinstance(data, list):
                parts = [str(x) for x in data]
            else:
                parts = [v]
        except json.JSONDecodeError:
            parts = v.strip("[]").split(",")
    elif "," in v:
        parts = v.split(",")
    elif ";" in v:
        parts = v.split(";")
    elif "|" in v:
        parts = v.split("|")
    else:
        parts = [v]
    out: list[str] = []
    for p in parts:
        p = p.strip().strip("\"'").strip().casefold()
        if p and p not in out:
            out.append(p)
    return out


@dataclass
class ReaderOptions:
    tz: tzinfo = UTC
    day_first: bool = False

    def dt(self, value: str, where: str) -> Optional[datetime]:
        if not value.strip() or value.strip().lower() in ("null", "none", "n/a", "-"):
            return None
        return parse_datetime(value, where, self.tz, self.day_first)


@dataclass
class Ticket:
    id: str
    email: str
    created_at: datetime
    closed_at: Optional[datetime] = None
    status: str = ""
    resolved: bool = False
    channel: str = "unknown"
    agent: str = "Unassigned"
    handler: str = "unknown"
    tags: list[str] = field(default_factory=list)
    intents: list[str] = field(default_factory=list)
    subject: str = ""
    order_ref: str = ""
    transcript: str = ""
    reopened_at: Optional[datetime] = None
    reopens: int = 0
    source: str = "generic"
    agent_created: bool = False
    updated_at: Optional[datetime] = None


def classify(
    agent: str,
    flag: Optional[bool],
    tags: list[str],
    status: str,
    bot_agents: list[str],
    bot_tags: list[str],
) -> str:
    if flag is not None:
        return "bot" if flag else "human"
    a = agent.strip().casefold()
    if a and any(a == b.strip().casefold() for b in bot_agents):
        return "bot"
    custom_tags = {status_key(t) for t in bot_tags}
    normalized_tags = {status_key(t) for t in tags}
    if normalized_tags & custom_tags:
        return "bot"
    if a in ("fin", "fin ai", "intercom fin") or (a and BOT_RE.search(re.sub(r"[_\-]", " ", a))):
        return "bot"
    if status in ("ai_agent_done", "ai_agent_assigned", "ai_resolved", "resolved_by_ai", "bot_resolved", "auto_done"):
        return "bot"
    if normalized_tags & BOT_TAGS:
        return "bot"
    if a and a not in ("unassigned", "-", "none", "null"):
        return "human"
    return "unknown"


def merge_ticket(base: Ticket, other: Ticket, warnings: list[str]) -> None:
    """Merge repeated rows from message-level exports into one ticket."""
    if other.email and base.email and other.email != base.email:
        raise InputError(
            f"duplicate ticket id '{base.id}' has different customer emails; "
            "audit different helpdesks separately or make ticket IDs unique"
        )
    if other.created_at != base.created_at:
        base.created_at = min(base.created_at, other.created_at)
    if other.updated_at and base.updated_at and other.updated_at > base.updated_at:
        base.status = other.status or base.status
        base.resolved = other.resolved
        base.closed_at = other.closed_at or base.closed_at
        base.updated_at = other.updated_at
        if other.agent != "Unassigned":
            base.agent = other.agent
            base.handler = other.handler
    elif other.closed_at and (base.closed_at is None or other.closed_at > base.closed_at):
        base.closed_at = other.closed_at
        if other.status:
            base.status = other.status
            base.resolved = other.resolved

    if not base.email:
        base.email = other.email
    if not base.order_ref:
        base.order_ref = other.order_ref
    if not base.subject:
        base.subject = other.subject
    if base.channel in ("", "unknown"):
        base.channel = other.channel
    if base.agent == "Unassigned" and other.agent != "Unassigned":
        base.agent = other.agent
    if base.handler == "unknown":
        base.handler = other.handler
    for tag in other.tags:
        if tag not in base.tags:
            base.tags.append(tag)
    for intent in other.intents:
        if intent not in base.intents:
            base.intents.append(intent)
    if other.transcript and other.transcript != base.transcript:
        existing = base.transcript.split("\n\n") if base.transcript else []
        if other.transcript not in existing:
            base.transcript = (base.transcript + "\n\n" + other.transcript).strip()
    if other.reopened_at:
        base.reopened_at = max(base.reopened_at, other.reopened_at) if base.reopened_at else other.reopened_at
    base.reopens = max(base.reopens, other.reopens)


def ticket_mappings(
    paths: list[str],
    overrides: Optional[dict[str, str]] = None,
    source: str = "auto",
) -> list[Mapping]:
    overrides = overrides or {}
    tables = [read_table(p) for p in paths]
    result = []
    for t in tables:
        detected = detect_source(t) if source == "auto" else source
        result.append(build_mapping(
            t, ALIASES, overrides, detected, allow_missing_overrides=len(tables) > 1
        ))
    for key, wanted in overrides.items():
        if wanted and not any(t.column(wanted) is not None for t in tables):
            raise InputError(f"mapped column '{wanted}' for {key} not found in any ticket file")
    return result


def read_tickets(
    paths: list[str],
    warnings: list[str],
    options: Optional[ReaderOptions] = None,
    overrides: Optional[dict[str, str]] = None,
    source: str = "auto",
    extra_resolved: Optional[list[str]] = None,
    bot_agents: Optional[list[str]] = None,
    bot_tags: Optional[list[str]] = None,
) -> list[Ticket]:
    options = options or ReaderOptions()
    resolved_states = set(RESOLVED)
    resolved_states.update(status_key(s) for s in (extra_resolved or []))
    tickets: dict[str, Ticket] = {}
    merged: dict[str, int] = {}

    for mp in ticket_mappings(paths, overrides, source):
        t = mp.table
        for required in ("ticket_id", "created_at"):
            if required not in mp.columns:
                raise InputError(
                    f"{t.path}: could not detect {required}; use --map {required}=COLUMN. "
                    f"Available columns: {', '.join(t.headers)}"
                )
        if "email" not in mp.columns and "order_number" not in mp.columns and \
                "subject" not in mp.columns and "transcript" not in mp.columns:
            raise InputError(f"{t.path}: need a customer email, order number, subject, or transcript column")
        if "status" not in mp.columns and "closed_at" not in mp.columns:
            raise InputError(f"{t.path}: need a status or closed-time column; use --map")

        # Zendesk stores ticket tags as space-separated tokens.
        zendesk_tags = (
            mp.source == "zendesk" or
            ("tags" in mp.columns and normalize_header(t.headers[mp.columns["tags"]]) == "ticket_tags")
        )

        for line, row in t.rows:
            where = f"{t.path}:{line}"

            def g(name: str) -> str:
                return mp.get(row, name)

            tid = g("ticket_id")
            if not tid:
                raise InputError(f"{where}: missing ticket id")
            created = options.dt(g("created_at"), where + " created time")
            closed = options.dt(g("closed_at"), where + " closed time")
            if created is None:
                if tid in tickets:
                    created = tickets[tid].created_at
                else:
                    raise InputError(f"{where}: missing created time for ticket '{tid}'")
            raw_email = g("email")
            email = normalize_email(raw_email)
            if raw_email and not email:
                col = normalize_header(t.headers[mp.columns["email"]])
                if "@" in raw_email or "email" in col:
                    warnings.append(f"{where}: invalid customer email; ticket '{tid}' will be matched by order only")

            status = status_key(g("status"))
            if mp.source == "reamaze" and status in REAMAZE_STATUS:
                status = REAMAZE_STATUS[status]
            if "status" in mp.columns:
                mapped_status = normalize_header(t.headers[mp.columns["status"]])
                if mapped_status == "is_closed" and status in ("true", "yes", "1"):
                    status = "closed"
                elif mapped_status == "is_closed" and status in ("false", "no", "0"):
                    status = "open"
                resolved = status in resolved_states
            else:
                resolved = closed is not None
                status = "closed" if resolved else "open"

            tags = split_tags(g("tags"))
            if zendesk_tags:
                expanded: list[str] = []
                if not g("tags").strip().startswith("[") and not re.search(r"[,;|]", g("tags")):
                    for tag in tags:
                        expanded.extend(tag.split())
                    tags = list(dict.fromkeys(expanded))
            flag = parse_bool(g("handled_by_bot"), where + " handled_by_bot")
            agent = g("agent") or "Unassigned"
            handler = classify(agent, flag, tags, status, bot_agents or [], bot_tags or [])
            reopen_s = g("reopens")
            reopens = 0
            if reopen_s:
                if reopen_s.lower() in ("true", "yes"):
                    reopens = 1
                elif reopen_s.lower() not in ("false", "no", "-"):
                    try:
                        number = Decimal(reopen_s)
                        if not number.is_finite() or number < 0 or number != int(number):
                            raise ValueError()
                        reopens = int(number)
                    except (ArithmeticError, ValueError, OverflowError) as exc:
                        raise InputError(f"{where}: invalid reopen count '{reopen_s}'") from exc

            agent_created_s = g("created_by_agent")
            agent_created = False
            if agent_created_s:
                agent_created = agent_created_s.lower() in ("true", "yes", "1", "y")

            channel = re.sub(r"\s+", " ", g("channel").strip().casefold()) or "unknown"
            if mp.source == "shopify-inbox" and channel == "unknown":
                channel = "chat"
            if channel in ("mail", "e-mail", "email"):
                channel = "email"
            elif channel in ("web", "web_form", "web form", "webform"):
                channel = "web"
            elif channel in ("chat", "live chat", "live_chat", "native_messaging", "messaging"):
                channel = "chat"

            ticket = Ticket(
                id=tid, email=email, created_at=created, closed_at=closed,
                status=status, resolved=resolved, channel=channel, agent=agent,
                handler=handler, tags=tags, intents=split_tags(g("intent")),
                subject=g("subject"), order_ref=g("order_number"),
                transcript=g("transcript"),
                reopened_at=options.dt(g("reopened_at"), where + " reopened time"),
                reopens=reopens, source=mp.source, agent_created=agent_created,
                updated_at=options.dt(g("updated_at"), where + " updated time"),
            )
            if closed is not None and closed < created:
                raise InputError(f"{where}: ticket '{tid}' closed before it was created")
            if tid in tickets:
                merge_ticket(tickets[tid], ticket, warnings)
                merged[tid] = merged.get(tid, 0) + 1
            else:
                tickets[tid] = ticket
    # Repeated message rows are normal; only report them in the data-quality summary.
    return list(tickets.values())


@dataclass
class Order:
    key: str
    name: str
    email: str = ""
    created_at: Optional[datetime] = None
    paid_at: Optional[datetime] = None
    financial: str = ""
    refunded: Decimal = ZERO
    total: Decimal = ZERO
    cancelled_at: Optional[datetime] = None
    refunded_at: Optional[datetime] = None
    dispute_at: Optional[datetime] = None
    dispute_status: str = ""
    currency: str = ""
    internal_id: str = ""
    items: list[str] = field(default_factory=list)


def display_order(name: str) -> str:
    n = name.strip().lstrip("'").strip()
    if not n:
        return n
    return n if n.startswith("#") else "#" + n


def read_orders(
    paths: list[str], warnings: list[str], options: Optional[ReaderOptions] = None
) -> dict[str, Order]:
    options = options or ReaderOptions()
    orders: dict[str, Order] = {}
    for path in paths:
        t = read_table(path)
        mp = build_mapping(t, ORDER_ALIASES)
        if "name" not in mp.columns:
            raise InputError(
                f"{path}: could not detect Shopify order name column; expected Name, #order, or Order"
            )
        if not ({"email"} & set(mp.columns)):
            warnings.append(f"{path}: no customer email column; orders can only be linked by order number")
        if not ({"refunded", "financial", "cancelled_at", "dispute_at", "dispute_status"} & set(mp.columns)):
            warnings.append(f"{path}: no refund, financial status, cancellation, or dispute columns found")
        current: Optional[Order] = None
        for line, row in t.rows:
            where = f"{t.path}:{line}"

            def g(name: str) -> str:
                return mp.get(row, name)

            raw_name = g("name")
            key = normalize_order(raw_name)
            if not key:
                if current is None:
                    raise InputError(f"{where}: missing order name")
                order = current
            elif key in orders:
                order = orders[key]
            else:
                order = Order(key=key, name=display_order(raw_name))
                orders[key] = order
            current = order

            raw_email = g("email")
            email = normalize_email(raw_email)
            if raw_email and not email:
                warnings.append(f"{where}: invalid email on order {order.name}")
            if email:
                if order.email and order.email != email:
                    raise InputError(
                        f"{where}: order {order.name} has conflicting customer emails; "
                        "audit separate stores separately"
                    )
                order.email = email

            for name in ("created_at", "paid_at", "cancelled_at", "refunded_at", "dispute_at"):
                value = options.dt(g(name), f"{where} {name}")
                if value is not None:
                    previous = getattr(order, name)
                    if previous is not None and previous != value:
                        raise InputError(f"{where}: conflicting {name} values for order {order.name}")
                    setattr(order, name, value)

            for col, attr in (("total", "total"), ("refunded", "refunded")):
                raw = g(col)
                if raw:
                    amount, cur = split_money(raw, f"{where} {col}")
                    if col == "refunded":
                        amount = abs(amount)
                    previous = getattr(order, attr)
                    # Shopify order-level amounts are not additive across line items.
                    marker = f"_{attr}"
                    if hasattr(order, marker) and previous != amount:
                        raise InputError(
                            f"{where}: conflicting {col} amounts for order {order.name}; "
                            "use one current export of each order"
                        )
                    setattr(order, attr, amount)
                    setattr(order, marker, True)
                    if cur and not order.currency:
                        order.currency = cur

            financial = status_key(g("financial"))
            if financial:
                if order.financial and order.financial != financial:
                    raise InputError(f"{where}: conflicting financial statuses for order {order.name}")
                order.financial = financial
            currency = g("currency").upper()
            if currency:
                if order.currency and order.currency != currency:
                    raise InputError(f"{where}: conflicting currencies for order {order.name}")
                order.currency = currency
            if g("id") and not order.internal_id:
                order.internal_id = g("id").lstrip("'")
            if g("dispute_status"):
                order.dispute_status = status_key(g("dispute_status"))
            if g("lineitem"):
                order.items.append(g("lineitem"))
    for order in orders.values():
        if not order.currency:
            order.currency = "USD"
    return orders


@dataclass
class Event:
    key: str
    kind: str
    at: Optional[datetime]
    amount: Decimal = ZERO
    currency: str = "USD"
    order: str = ""
    email: str = ""
    detail: str = ""


EVENT_TYPES = {
    "refund": "refund", "refunded": "refund", "full_refund": "refund",
    "partial_refund": "partial_refund", "partially_refunded": "partial_refund",
    "return": "return", "returns": "return", "returned": "return", "exchange": "return",
    "cancellation": "cancellation", "cancel": "cancellation", "cancelled": "cancellation",
    "canceled": "cancellation", "void": "cancellation", "voided": "cancellation",
    "dispute": "dispute", "chargeback": "dispute", "charge_back": "dispute",
    "disputed": "dispute", "inquiry": "dispute", "charged_back": "dispute",
}
IGNORED_EVENT_TYPES = {
    "charge", "sale", "capture", "authorization", "payout", "payout_failure",
    "dispute_reversal", "chargeback_reversal", "refund_failure", "adjustment",
    "shipping_label", "shipping_label_adjustment", "reserve", "reserved_funds",
    "payout_refund", "fee", "transfer", "credit", "debit", "retry",
}
FAILED_EVENT_STATES = {
    "failed", "failure", "error", "cancelled", "canceled", "voided", "void",
    "declined", "rejected", "denied",
}


class OrderIndex:
    def __init__(self, orders: dict[str, Order]):
        self.orders = orders
        self.by_email: dict[str, list[Order]] = {}
        self.internal: dict[str, Order] = {}
        for o in orders.values():
            if o.email:
                self.by_email.setdefault(o.email, []).append(o)
            if o.internal_id:
                self.internal[o.internal_id.casefold()] = o
        # Match distinctive alphabetic order names even without a leading '#'.
        custom = [
            o for o in orders.values()
            if re.search(r"[^\W\d_]", o.key) and re.search(r"\d", o.key)
        ]
        custom.sort(key=lambda o: len(o.key), reverse=True)
        self.custom = (
            re.compile(
                r"(?<![\w])#?(" + "|".join(re.escape(o.key) for o in custom) + r")(?![\w])",
                re.I,
            ) if custom else None
        )

    def lookup(self, value: str) -> Optional[Order]:
        k = normalize_order(value)
        return self.orders.get(k) or self.internal.get(k)

    def explicit(self, value: str) -> list[str]:
        if not value.strip():
            return []
        direct = self.lookup(value)
        if direct:
            return [direct.key]
        found: list[str] = []
        for part in re.split(r"[,;|]+|\s+(?:and|&)\s+", value.strip("[] "), flags=re.I):
            part = part.strip().strip("\"'")
            o = self.lookup(part) if part else None
            if o and o.key not in found:
                found.append(o.key)
        if not found:
            found = self.extract(value)
        return found

    def extract(self, text: str) -> list[str]:
        if not text:
            return []
        # Remove email addresses so that user domains or local parts cannot create links.
        text = re.sub(r"\S+@\S+", " ", text)
        matches: list[tuple[int, str]] = []
        token = r"([A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*)"
        patterns = [
            re.compile(r"(?<![\w#&])#\s?" + token),
            re.compile(
                r"\b(?:orders?|purchases?|receipts?)\b\s*"
                r"(?:(?:number|num|no\.?|id)\b\s*)?(?:is\b\s*)?[:#=\-]?\s*#?\s*"
                + token, re.I,
            ),
        ]
        for pattern in patterns:
            for m in re.finditer("(?=" + pattern.pattern + ")", text, pattern.flags):
                inner = pattern.match(text, m.start())
                key = normalize_order(inner.group(1))
                o = self.orders.get(key)
                if o is None and re.fullmatch(r"\d{6,}", key):
                    o = self.internal.get(key)
                if o:
                    matches.append((m.start(), o.key))
        if self.custom:
            for m in self.custom.finditer(text):
                matches.append((m.start(), self.orders[normalize_order(m.group(1))].key))
        out: list[str] = []
        for _, key in sorted(matches):
            if key not in out:
                out.append(key)
        return out


def refund_kind(amount: Decimal, order: Optional[Order], requested: str = "refund") -> str:
    if requested == "partial_refund":
        return "partial_refund"
    if order is not None:
        if order.total > 0 and amount > 0:
            return "partial_refund" if amount < order.total else "refund"
        if order.financial == "partially_refunded":
            return "partial_refund"
    return "refund"


def read_events(
    paths: list[str],
    index: OrderIndex,
    warnings: list[str],
    options: Optional[ReaderOptions] = None,
    default_type: str = "refund",
    prefix: str = "event",
) -> list[Event]:
    options = options or ReaderOptions()
    events: list[Event] = []
    seen: dict[tuple, Event] = {}
    counter = 0
    for path in paths:
        t = read_table(path)
        mp = build_mapping(t, EVENT_ALIASES)
        if "order" not in mp.columns and "email" not in mp.columns:
            raise InputError(f"{path}: refund/return CSV needs an order or customer email column")
        if "date" not in mp.columns and "amount" not in mp.columns:
            raise InputError(f"{path}: refund/return CSV needs a date or amount column")
        for line, row in t.rows:
            where = f"{t.path}:{line}"

            def g(name: str) -> str:
                return mp.get(row, name)

            raw_type = status_key(g("type")) or default_type
            if raw_type in IGNORED_EVENT_TYPES:
                continue
            if raw_type not in EVENT_TYPES:
                raise InputError(
                    f"{where}: unknown event type '{g('type')}'; expected refund, partial_refund, "
                    "return, cancellation, chargeback, or dispute"
                )
            state = status_key(g("status"))
            if state in FAILED_EVENT_STATES:
                continue
            kind = EVENT_TYPES[raw_type]
            order_ref = g("order")
            order = index.lookup(order_ref) if order_ref else None
            email = normalize_email(g("email"))
            if order:
                email = email or order.email
            if not order and not email:
                if not order_ref:
                    raise InputError(f"{where}: refund/return row has no order or customer email")
                warnings.append(f"{where}: event refers to unknown order '{order_ref}' and has no email; skipped")
                continue
            if order_ref and not order:
                # An unmatched event for a named order must not be attached to a different order.
                warnings.append(
                    f"{where}: event refers to unknown order '{order_ref}'; "
                    "only tickets explicitly mentioning that order can match it"
                )
            amount, cur = split_money(g("amount"), where + " amount")
            amount = abs(amount)
            at = options.dt(g("date"), where + " event date")
            currency = g("currency").upper() or cur or (order.currency if order else "USD")
            if kind in ("refund", "partial_refund"):
                kind = refund_kind(amount, order, kind)
            if kind == "dispute" and not g("amount") and order:
                amount = order.total
            order_key = order.key if order else normalize_order(order_ref)
            counter += 1
            event_id = g("id")
            signature = (
                (kind if kind not in ("partial_refund",) else "refund", "id", event_id)
                if event_id else
                (kind, order_key, email, at, amount, currency, g("reason"))
            )
            ev = Event(
                key=f"{prefix}:{counter}", kind=kind, at=at, amount=amount,
                currency=currency, order=order_key, email=email,
                detail=g("reason") or (f"status {g('status')}" if g("status") else ""),
            )
            if signature in seen:
                old = seen[signature]
                if (old.order, old.at, old.amount, old.currency) != (ev.order, ev.at, ev.amount, ev.currency):
                    raise InputError(f"{where}: conflicting duplicate event id '{event_id}'")
                continue
            seen[signature] = ev
            events.append(ev)
    return events


def combine_events(index: OrderIndex, supplied: list[Event], warnings: list[str]) -> list[Event]:
    """Combine order-level Shopify fields with detailed refund/return/dispute records."""
    result = list(supplied)
    by_order: dict[str, list[Event]] = {}
    for e in supplied:
        if e.order:
            by_order.setdefault(e.order, []).append(e)

    for o in index.orders.values():
        own = by_order.get(o.key, [])
        refunds = [e for e in own if e.kind in ("refund", "partial_refund")]
        aggregate = o.refunded
        inferred = False
        if not aggregate and o.financial in ("refunded", "partially_refunded"):
            if o.financial == "refunded":
                aggregate = o.total
            inferred = True

        if aggregate > 0 or (inferred and not refunds):
            recorded = sum((e.amount for e in refunds), ZERO)
            remainder = aggregate - recorded
            if remainder > 0 or (inferred and not refunds and not aggregate):
                kind = refund_kind(remainder, o)
                if not refunds:
                    if o.financial == "partially_refunded":
                        kind = "partial_refund"
                    elif o.financial == "refunded":
                        kind = "refund"
                result.append(Event(
                    key=f"order:{o.key}:refund", kind=kind, at=o.refunded_at,
                    amount=remainder, currency=o.currency, order=o.key, email=o.email,
                    detail="Shopify order export" + (" (remainder not covered by refund records)" if refunds else ""),
                ))
            elif refunds and aggregate > 0 and recorded > aggregate:
                warnings.append(
                    f"order {o.name}: refund records total {recorded:.2f} {o.currency}, "
                    f"more than the order export's {aggregate:.2f}; using refund records"
                )
        if o.cancelled_at:
            if not any(e.kind == "cancellation" and e.at == o.cancelled_at for e in own):
                result.append(Event(
                    key=f"order:{o.key}:cancellation", kind="cancellation",
                    at=o.cancelled_at, currency=o.currency, order=o.key,
                    email=o.email, detail="Shopify order cancelled",
                ))
        elif o.financial == "voided" and not any(e.kind == "cancellation" for e in own):
            result.append(Event(
                key=f"order:{o.key}:cancellation", kind="cancellation", at=None,
                currency=o.currency, order=o.key, email=o.email,
                detail="Shopify financial status is voided",
            ))

        dispute = (
            o.dispute_at is not None
            or o.financial in ("chargeback", "charged_back", "disputed", "dispute")
            or o.dispute_status not in ("", "none", "no", "false", "0", "n_a")
        )
        if dispute and not any(e.kind == "dispute" for e in own):
            result.append(Event(
                key=f"order:{o.key}:dispute", kind="dispute", at=o.dispute_at,
                amount=o.total, currency=o.currency, order=o.key, email=o.email,
                detail="Shopify dispute" + (f" ({o.dispute_status})" if o.dispute_status else ""),
            ))
    return result
