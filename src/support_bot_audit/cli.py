"""Command-line interface for support-bot-audit."""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Optional

from . import __version__
from .audit import AuditOptions, run_audit
from .intents import load_rules
from .inputs import ALIASES, ReaderOptions, parse_overrides, ticket_mappings
from .parsing import InputError, parse_datetime, parse_money, parse_timezone
from .render import FORMATS, clean, render

SOURCES = ("auto", "gorgias", "zendesk", "shopify-inbox", "intercom", "reamaze", "generic")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="support-bot-audit",
        description="Audit helpdesk resolutions against Shopify orders, refunds, and repeat contacts.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("-t", "--tickets", action="append", metavar="CSV",
                   help="helpdesk ticket CSV; repeat for multiple exports")
    p.add_argument("-o", "--orders", action="append", metavar="CSV",
                   help="Shopify orders CSV; repeat for multiple exports")
    p.add_argument("-r", "--refunds", action="append", default=[], metavar="CSV",
                   help="dated refunds, disputes, or returns CSV; repeatable")
    p.add_argument("--returns", action="append", default=[], metavar="CSV",
                   help="returns CSV (rows without a type are treated as returns); repeatable")
    p.add_argument("--map", action="append", default=[], metavar="FIELD=COLUMN",
                   dest="mapping", help="override a ticket column mapping; empty COLUMN disables the field")
    p.add_argument("--source", choices=SOURCES, default="auto",
                   help="helpdesk export type (default: auto)")
    p.add_argument("--show-mapping", action="store_true",
                   help="print detected ticket column mappings and exit")
    p.add_argument("--list-fields", action="store_true",
                   help="list ticket fields accepted by --map and exit")
    p.add_argument("-w", "--window", type=float, default=14, metavar="DAYS",
                   help="days after resolution to check (default: 14)")
    p.add_argument("--cost-per-chat", metavar="AMOUNT",
                   help="support cost per conversation, for example 0.99")
    p.add_argument("--cost-currency", default="USD", metavar="CODE",
                   help="currency for support costs (default: USD)")
    p.add_argument("--cost-scope", choices=("bot", "all"), default="bot",
                   help="which conversations incur --cost-per-chat (default: bot)")
    p.add_argument("--cost-basis", choices=("all", "resolved"), default="all",
                   help="bill all in-scope chats or only reported resolutions (default: all)")
    p.add_argument("--bot-agent", action="append", default=[], metavar="NAME",
                   help="additional exact assignee name to classify as a bot; repeatable")
    p.add_argument("--bot-tag", action="append", default=[], metavar="TAG",
                   help="additional tag identifying bot-handled tickets; repeatable")
    p.add_argument("--resolved-status", action="append", default=[], metavar="STATUS",
                   help="additional status to treat as resolved; repeatable")
    p.add_argument("--email-match", choices=("latest", "all"), default="latest",
                   help="orders linked when matching by email (default: latest)")
    p.add_argument("--repeat-scope", choices=("customer", "order"), default="customer",
                   help="define repeat contacts by customer or by shared order (default: customer)")
    p.add_argument("--repeat-match", choices=("all", "intent"), default="all",
                   help="count all repeat contacts or only those about the same issue (default: all)")
    p.add_argument("--unknown-intent", choices=("review", "include", "ignore"), default="review",
                   help="with --repeat-match intent, handle repeat contacts whose intent is unknown (default: review)")
    p.add_argument("--intent-rules", metavar="JSON",
                   help="JSON file adding topic rules for --repeat-match intent")
    p.add_argument("--undated", choices=("review", "flag", "ignore"), default="review",
                   help="handling for events without timestamps (default: review)")
    p.add_argument("--as-of", metavar="DATE",
                   help="audit cutoff; date-only values include the whole day (default: now)")
    p.add_argument("--since", metavar="DATE", help="include tickets created on or after this date")
    p.add_argument("--until", metavar="DATE", help="include tickets created on or before this date")
    p.add_argument("--mature-only", action="store_true",
                   help="exclude tickets whose observation window has not finished")
    p.add_argument("--timezone", default="UTC", metavar="TZ",
                   help="timezone for timestamps without an offset (default: UTC)")
    p.add_argument("--day-first", action="store_true",
                   help="read numeric dates as DD/MM/YYYY instead of MM/DD/YYYY")
    p.add_argument("-f", "--format", choices=FORMATS + ("markdown",), default="text",
                   help="report format (default: text)")
    p.add_argument("--output", metavar="FILE", help="write the report to a file instead of stdout")
    p.add_argument("--force", action="store_true", help="overwrite an existing output file")
    p.add_argument("--limit", type=int, default=-1, metavar="N",
                   help="maximum tickets shown per section in text, Markdown, or HTML; -1 shows all")
    p.add_argument("--summary", action="store_true", help="omit individual tickets (except CSV)")
    p.add_argument("--all-tickets", action="store_true",
                   help="include every ticket in CSV output, not only flagged and review tickets")
    p.add_argument("--redact", action="store_true",
                   help="mask customer emails and omit subjects and free-text details")
    p.add_argument("--quiet", action="store_true", help="suppress warnings on stderr")
    p.add_argument("--fail-on", choices=("never", "flagged", "review"), default="never",
                   help="exit with code 1 if flagged tickets exist, or also if reviews exist")
    return p


def write_output(path: Path, content: str, force: bool) -> None:
    if path.exists() and not force:
        raise InputError(f"{path}: already exists; use --force to overwrite")
    if path.is_dir():
        raise InputError(f"{path}: output path is a directory")
    if not path.parent.is_dir():
        raise InputError(f"{path.parent}: output directory does not exist")
    fd, tmp = tempfile.mkstemp(prefix=".support-bot-audit-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        if force:
            os.replace(tmp, path)
        else:
            try:
                os.link(tmp, path)
            except FileExistsError as exc:
                raise InputError(f"{path}: already exists; use --force to overwrite") from exc
            except OSError:
                # Some filesystems do not support hard links.
                with open(path, "x", encoding="utf-8", newline="") as f:
                    f.write(content)
            os.remove(tmp)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def same_file(a: Path, b: Path) -> bool:
    try:
        if a.exists() and b.exists():
            return os.path.samefile(a, b)
    except OSError:
        pass
    return a.resolve() == b.resolve()


def run(args: argparse.Namespace) -> int:
    if args.list_fields:
        for name in ALIASES:
            print(name)
        return 0
    if not args.tickets:
        raise InputError("--tickets is required")
    overrides = parse_overrides(args.mapping)
    if args.show_mapping:
        data = [
            {"file": m.table.path, "source": m.source, "columns": m.describe()}
            for m in ticket_mappings(args.tickets, overrides, args.source)
        ]
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0
    if not args.orders:
        raise InputError("--orders is required")
    if not math.isfinite(args.window):
        raise InputError("--window must be a finite number")
    if args.limit < -1:
        raise InputError("--limit must be -1 or greater")
    if not re.fullmatch(r"[A-Za-z]{3}", args.cost_currency):
        raise InputError("--cost-currency must be a three-letter currency code")

    tz = parse_timezone(args.timezone)
    if args.repeat_match != "intent" and (
        args.intent_rules is not None or args.unknown_intent != "review"
    ):
        raise InputError("--intent-rules and --unknown-intent require --repeat-match intent")
    intent_rules = load_rules(args.intent_rules) if args.intent_rules is not None else None

    def date(value: Optional[str], name: str, end: bool = False):
        if value is None:
            return None
        return parse_datetime(value, name, tz, args.day_first, end_of_day=end)

    if args.cost_per_chat is not None and not args.cost_per_chat.strip():
        raise InputError("--cost-per-chat cannot be empty")
    opts = AuditOptions(
        window_days=args.window,
        as_of=date(args.as_of, "--as-of", True),
        cost_per_chat=parse_money(args.cost_per_chat, "--cost-per-chat")
        if args.cost_per_chat is not None else None,
        cost_currency=args.cost_currency.upper(),
        cost_scope=args.cost_scope,
        cost_basis=args.cost_basis,
        email_match=args.email_match,
        repeat_scope=args.repeat_scope,
        repeat_match=args.repeat_match,
        unknown_intent=args.unknown_intent,
        intent_rules=intent_rules,
        undated=args.undated,
        mature_only=args.mature_only,
        redact=args.redact,
        since=date(args.since, "--since"),
        until=date(args.until, "--until", True),
    )
    opts.validate()

    output = Path(args.output) if args.output else None
    if output:
        inputs = args.tickets + args.orders + args.refunds + args.returns
        if args.intent_rules is not None:
            inputs = inputs + [args.intent_rules]
        if any(same_file(output, Path(p)) for p in inputs):
            raise InputError("output file must not overwrite an input file")
        if output.exists() and not args.force:
            raise InputError(f"{output}: already exists; use --force to overwrite")

    report = run_audit(
        args.tickets, args.orders, args.refunds, args.returns,
        options=opts, reader=ReaderOptions(tz=tz, day_first=args.day_first),
        mapping=overrides, source=args.source, bot_agents=args.bot_agent,
        bot_tags=args.bot_tag, resolved_statuses=args.resolved_status,
    )
    content = render(
        report, args.format,
        limit=None if args.limit == -1 else args.limit,
        summary_only=args.summary, include_all=args.all_tickets,
    )
    if not args.quiet:
        for warning in report["warnings"]:
            print("warning: " + clean(warning), file=sys.stderr)
    if output:
        write_output(output, content, args.force)
    else:
        sys.stdout.write(content)

    s = report["summary"]
    if args.fail_on == "flagged" and s["false_resolutions"]:
        return 1
    if args.fail_on == "review" and (s["false_resolutions"] or s["needs_review"]):
        return 1
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    # Support transcripts can exceed the default CSV field limit.
    csv.field_size_limit(max(csv.field_size_limit(), 10_000_000))
    try:
        return run(args)
    except (InputError, OSError, csv.Error) as exc:
        print(f"support-bot-audit: error: {clean(exc)}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        try:
            sys.stdout = open(os.devnull, "w")
        except OSError:
            pass
        return 0
