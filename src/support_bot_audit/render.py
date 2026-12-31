"""Render audit reports as text, JSON, CSV, Markdown, or standalone HTML."""

from __future__ import annotations

import csv
import html
import io
import json
import re
from decimal import Decimal
from typing import Any, Optional

from .parsing import InputError

FORMATS = ("text", "json", "csv", "md", "html")
GROUP_NAMES = {
    "handler": "Bot vs human",
    "agent": "Agent",
    "tag": "Tag / intent",
    "channel": "Channel",
}


def clean(value: Any) -> str:
    s = "" if value is None else str(value)
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", "", s)
    return re.sub(r"[\r\n\t]+", " ", s)


def pct(value: Optional[float]) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def money(values: dict[str, str]) -> str:
    if not values:
        return "0.00"
    return "; ".join(f"{cur} {Decimal(amount):,.2f}" for cur, amount in values.items())


def group_rows(report: dict[str, Any], group: str) -> tuple[list[str], list[list[str]]]:
    header = [GROUP_NAMES[group], "Tickets", "Reported", "True", "False", "Review", "Unmatched", "Refunded"]
    cost = "cost" in report["summary"]
    if cost:
        header.append("Cost/real")
    rows = []
    for name, s in report["breakdowns"][group].items():
        row = [
            name, str(s["tickets"]), pct(s["reported_resolution_rate"]),
            pct(s["true_resolution_rate"]), str(s["false_resolutions"]),
            str(s["needs_review"]), str(s["unmatched"]),
            money(s["refunded_after_resolution"]),
        ]
        if cost:
            c = s["cost"]
            row.append(
                f'{c["currency"]} {c["cost_per_real_resolution"]}'
                if c["cost_per_real_resolution"] is not None else "n/a"
            )
        rows.append([clean(x) for x in row])
    return header, rows


def summary_lines(report: dict[str, Any]) -> list[tuple[str, str]]:
    s = report["summary"]
    lines = [
        ("Tickets audited", str(s["tickets"])),
        ("Reported resolved", f'{s["reported_resolved"]} ({pct(s["reported_resolution_rate"])})'),
        ("Verified resolutions", f'{s["true_resolved"]} ({pct(s["true_resolution_rate"])})'),
        ("False resolutions", f'{s["false_resolutions"]} ({pct(s["false_resolution_rate"])} of reported resolutions)'),
        ("Needs review", str(s["needs_review"])),
        ("Unmatched resolutions", str(s["unmatched"])),
        ("Refunded after resolution", money(s["refunded_after_resolution"])),
    ]
    if s["disputed_after_resolution"]:
        lines.append(("Disputed after resolution", money(s["disputed_after_resolution"])))
    if s["undated_refunds_for_review"]:
        lines.append(("Undated refunds for review", money(s["undated_refunds_for_review"])))
    if s["incomplete_windows"]:
        lines.append(("Windows still open", str(s["incomplete_windows"])))
    if "ignored_repeat_contacts" in s:
        lines.append(("Ignored repeat contacts", str(s["ignored_repeat_contacts"])))
        lines.append(("Unknown-intent contacts", str(s["uncertain_repeat_contacts"])))
    c = s.get("cost")
    if c:
        cur = c["currency"]
        lines.extend([
            ("Support cost", f'{cur} {c["total_cost"]} ({c["billed_chats"]} chat(s); scope: {c["scope"]}, basis: {c["basis"]})'),
            ("Cost per reported resolution", f'{cur} {c["cost_per_reported_resolution"]}' if c["cost_per_reported_resolution"] is not None else "n/a"),
            ("Cost per real resolution", f'{cur} {c["cost_per_real_resolution"]}' if c["cost_per_real_resolution"] is not None else "n/a"),
            ("Cost of false resolutions", f'{cur} {c["false_resolution_cost"]}'),
        ])
    return lines


def heading(report: dict[str, Any]) -> str:
    st = report["settings"]
    return f'Window: {st["window_days"]:g} days | As of: {st["as_of"]}'


def text_table(header: list[str], rows: list[list[str]]) -> list[str]:
    widths = [len(h) for h in header]
    for row in rows:
        for i, v in enumerate(row):
            widths[i] = max(widths[i], len(v))

    def line(row: list[str]) -> str:
        cells = []
        for i, v in enumerate(row):
            cells.append(v.ljust(widths[i]) if i == 0 else v.rjust(widths[i]))
        return "  ".join(cells).rstrip()
    return [line(header), line(["-" * w for w in widths])] + [line(r) for r in rows]


def sections(report: dict[str, Any]) -> list[tuple[str, list[dict[str, Any]]]]:
    return [
        ("Flagged tickets", [t for t in report["tickets"] if t["outcome"] == "false_resolution"]),
        ("Tickets needing review", [t for t in report["tickets"] if t["outcome"] == "needs_review"]),
    ]


def limited(items: list, limit: Optional[int]) -> list:
    return items if limit is None or limit < 0 else items[:limit]


def ticket_context(t: dict[str, Any]) -> str:
    orders = ", ".join(o["name"] for o in t["orders"]) or "no order"
    return clean(
        f'{t["handler"]} ({t["agent"]}) | {t["channel"]} | '
        f'{t["customer_email"] or "no email"} | {orders} via {t["match_method"]}'
    )


def render_text(report: dict[str, Any], limit: Optional[int] = None, summary_only: bool = False) -> str:
    out = ["Support bot audit", heading(report), ""]
    lines = summary_lines(report)
    width = max(len(k) for k, _ in lines)
    out.extend(f"{k.ljust(width)}  {v}" for k, v in lines)
    for group, name in GROUP_NAMES.items():
        out.extend(["", f"Breakdown: {name}"])
        out.extend(text_table(*group_rows(report, group)))
    if not summary_only:
        for title, items in sections(report):
            if title != "Flagged tickets" and not items:
                continue
            out.extend(["", f"{title} ({len(items)})"])
            if not items:
                out.append("None.")
            shown = limited(items, limit)
            for t in shown:
                out.append(f'- {clean(t["ticket_id"])} | {ticket_context(t)}')
                if t["subject"]:
                    out.append(f'  Subject: {clean(t["subject"])}')
                for e in t["evidence"]:
                    out.append(f'  * {clean(e["description"])}')
                for n in t["notes"]:
                    out.append(f'  Note: {clean(n)}')
            if len(shown) < len(items):
                out.append(f"... {len(items) - len(shown)} more; use --limit -1 to show all.")
    return "\n".join(out) + "\n"


def md(value: Any) -> str:
    s = html.escape(clean(value), quote=False)
    s = s.replace("\\", "\\\\")
    for ch in ("|", chr(96), "*", "_", "[", "]"):
        s = s.replace(ch, "\\" + ch)
    return s


def markdown_table(header: list[str], rows: list[list[str]]) -> list[str]:
    return [
        "| " + " | ".join(md(h) for h in header) + " |",
        "|" + "|".join("---" for _ in header) + "|",
    ] + ["| " + " | ".join(md(v) for v in row) + " |" for row in rows]


def render_md(report: dict[str, Any], limit: Optional[int] = None, summary_only: bool = False) -> str:
    out = ["# Support bot audit", "", md(heading(report)), ""]
    out.extend(markdown_table(["Metric", "Value"], [[k, v] for k, v in summary_lines(report)]))
    for group, name in GROUP_NAMES.items():
        out.extend(["", f"## {name}", ""])
        out.extend(markdown_table(*group_rows(report, group)))
    if not summary_only:
        for title, items in sections(report):
            if title != "Flagged tickets" and not items:
                continue
            out.extend(["", f"## {title} ({len(items)})", ""])
            if not items:
                out.append("None.")
                continue
            shown = limited(items, limit)
            rows = []
            for t in shown:
                evidence = "; ".join(
                    [e["description"] for e in t["evidence"]] + t["notes"]
                )
                rows.append([
                    t["ticket_id"], t["handler"], t["channel"],
                    ", ".join(o["name"] for o in t["orders"]),
                    t["match_method"], evidence,
                ])
            out.extend(markdown_table(
                ["Ticket", "Handler", "Channel", "Orders", "Matched by", "Evidence"], rows
            ))
            if len(shown) < len(items):
                out.extend(["", f"{len(items) - len(shown)} more ticket(s) omitted by --limit."])
    if report["warnings"]:
        out.extend(["", "## Warnings", ""])
        out.extend("- " + md(w) for w in report["warnings"])
    return "\n".join(out) + "\n"


def csv_safe(value: Any) -> str:
    s = "" if value is None else str(value)
    if s.lstrip().startswith(("=", "+", "-", "@")) or s.startswith(("\t", "\r", "\n")):
        return "'" + s
    return s


CSV_FIELDS = [
    "ticket_id", "outcome", "reasons", "review_reasons", "handler", "agent",
    "channel", "tags", "customer_email", "subject", "created_at", "closed_at",
    "orders", "match_method", "refunded_after_resolution", "window_complete",
    "evidence", "notes",
]


def render_csv(report: dict[str, Any], include_all: bool = False) -> str:
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=CSV_FIELDS, lineterminator="\n")
    writer.writeheader()
    for t in report["tickets"]:
        if not include_all and t["outcome"] not in ("false_resolution", "needs_review"):
            continue
        row = {}
        for k in CSV_FIELDS:
            v: Any = t[k]
            if k == "orders":
                v = ", ".join(o["name"] for o in v)
            elif k == "evidence":
                v = " | ".join(e["description"] for e in v)
            elif k == "refunded_after_resolution":
                v = money(v) if v else ""
            elif isinstance(v, list):
                v = ", ".join(str(x) for x in v)
            elif isinstance(v, bool):
                v = "true" if v else "false"
            row[k] = csv_safe(v)
        writer.writerow(row)
    return buf.getvalue()


def esc(value: Any) -> str:
    return html.escape(clean(value), quote=True)


def html_table(header: list[str], rows: list[list[str]]) -> str:
    h = "".join(f"<th>{esc(x)}</th>" for x in header)
    body = "".join(
        "<tr>" + "".join(f"<td>{esc(x)}</td>" for x in row) + "</tr>"
        for row in rows
    )
    return f'<div class="scroll"><table><thead><tr>{h}</tr></thead><tbody>{body}</tbody></table></div>'


def render_html(report: dict[str, Any], limit: Optional[int] = None, summary_only: bool = False) -> str:
    s = report["summary"]
    cards = [
        ("Reported resolved", pct(s["reported_resolution_rate"])),
        ("Verified resolutions", pct(s["true_resolution_rate"])),
        ("False resolutions", str(s["false_resolutions"])),
        ("Refunded after resolution", money(s["refunded_after_resolution"])),
    ]
    if "cost" in s:
        c = s["cost"]
        value = f'{c["currency"]} {c["cost_per_real_resolution"]}' if c["cost_per_real_resolution"] is not None else "n/a"
        cards.append(("Cost per real resolution", value))
    out = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>Support bot audit</title>",
        """<style>
body{font-family:system-ui,-apple-system,Segoe UI,sans-serif;margin:0;background:#f6f7f9;color:#17202a}
main{max-width:1200px;margin:auto;padding:28px 18px}h1{margin-bottom:6px}h2{margin-top:32px}
.cards{display:flex;flex-wrap:wrap;gap:12px;margin:22px 0}.card{background:white;border:1px solid #dde1e6;border-radius:8px;padding:16px;flex:1;min-width:160px}
.card b{display:block;font-size:1.5rem;margin-top:6px}.scroll{overflow-x:auto;background:white;border:1px solid #dde1e6;border-radius:8px}
table{border-collapse:collapse;width:100%;font-size:14px}th,td{text-align:left;padding:9px 11px;border-bottom:1px solid #e8ebef;vertical-align:top}
th{background:#edf0f4}article{background:white;border:1px solid #dde1e6;border-radius:8px;padding:14px 18px;margin:12px 0}
article h3{margin:0 0 6px}.muted{color:#56616d;font-size:14px}.warning{background:#fff7df;padding:12px 18px;border-radius:8px}
@media print{body{background:white}article{break-inside:avoid}}
</style>""",
        "</head><body><main>",
        f"<h1>Support bot audit</h1><p class=\"muted\">{esc(heading(report))}</p>",
        '<div class="cards">' + "".join(
            f'<div class="card">{esc(k)}<b>{esc(v)}</b></div>' for k, v in cards
        ) + "</div>",
    ]
    out.append(html_table(["Metric", "Value"], [[k, v] for k, v in summary_lines(report)]))
    for group, name in GROUP_NAMES.items():
        out.append(f"<h2>{esc(name)}</h2>")
        out.append(html_table(*group_rows(report, group)))
    if not summary_only:
        for title, items in sections(report):
            if title != "Flagged tickets" and not items:
                continue
            out.append(f"<h2>{esc(title)} ({len(items)})</h2>")
            if not items:
                out.append("<p>None.</p>")
            shown = limited(items, limit)
            for t in shown:
                out.append(f'<article><h3>Ticket {esc(t["ticket_id"])}</h3>')
                out.append(f'<p class="muted">{esc(ticket_context(t))}</p>')
                if t["subject"]:
                    out.append(f'<p>{esc(t["subject"])}</p>')
                details = [e["description"] for e in t["evidence"]] + t["notes"]
                if details:
                    out.append("<ul>" + "".join(f"<li>{esc(d)}</li>" for d in details) + "</ul>")
                out.append("</article>")
            if len(shown) < len(items):
                out.append(f"<p>{len(items) - len(shown)} more ticket(s) omitted by --limit.</p>")
    if report["warnings"]:
        out.append('<h2>Warnings</h2><ul class="warning">' + "".join(
            f"<li>{esc(w)}</li>" for w in report["warnings"]
        ) + "</ul>")
    out.append("</main></body></html>")
    return "\n".join(out) + "\n"


def render(
    report: dict[str, Any],
    format: str = "text",
    limit: Optional[int] = None,
    summary_only: bool = False,
    include_all: bool = False,
) -> str:
    if format == "markdown":
        format = "md"
    if format == "text":
        return render_text(report, limit, summary_only)
    if format == "md":
        return render_md(report, limit, summary_only)
    if format == "html":
        return render_html(report, limit, summary_only)
    if format == "csv":
        return render_csv(report, include_all)
    if format == "json":
        data = report
        if summary_only:
            data = {k: v for k, v in report.items() if k != "tickets"}
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    raise InputError(f"unknown output format '{format}'")
