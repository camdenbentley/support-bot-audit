# support-bot-audit

Check whether customer support conversations marked resolved actually stayed resolved. **support-bot-audit** joins helpdesk exports from Gorgias, Zendesk, Shopify Inbox, Intercom, Re:amaze, or a generic CSV with Shopify orders, then flags resolutions followed by a refund, partial refund, cancellation, return, chargeback, reopening, or another contact from the same customer.

It runs entirely offline with Python's standard library. No API keys or third-party packages are needed.

## Why

AI support tools are often billed per conversation or per automated resolution. A [December 8, 2026 post by @beausterling_ on X](https://x.com/beausterling_/status/2130321764060414036) asked for a way to check each "solved" chat against Shopify orders and flag the refunds, noting that bots bill $0.99 to $1.50 a chat.

For a Shopify merchant, a closed ticket can hide a customer who later received a refund, cancelled an order, opened a chargeback, or contacted support again. This tool compares the helpdesk's reported resolution rate with what happened afterward and breaks the results down by bot and human agent, tag or intent, and channel.

## Installation

Requires Python 3.9 or later.

```bash
pip install git+https://github.com/camdenbentley/support-bot-audit
```

From a local clone:

```bash
pip install .
# Or run without installing:
PYTHONPATH=src python -m support_bot_audit --help
```

## Quick start

1. Export tickets from your helpdesk as CSV.
2. In Shopify admin, open **Orders → Export** and export the orders as CSV. Include orders from before the ticket period so older orders can still be linked.
3. Optionally, export dated refunds or returns. The standard Shopify order export records how much was refunded but not when.

Try the synthetic examples from a clone:

```bash
support-bot-audit --tickets examples/gorgias_tickets.csv --orders examples/shopify_orders.csv --refunds examples/refunds.csv --as-of 2026-12-30 --cost-per-chat 0.99 --quiet --limit 2
```

Output:

```text
Support bot audit
Window: 14 days | As of: 2026-12-30T23:59:59.999999Z

Tickets audited               13
Reported resolved             12 (92.3%)
Verified resolutions          6 (46.2%)
False resolutions             4 (33.3% of reported resolutions)
Needs review                  1
Unmatched resolutions         1
Refunded after resolution     USD 88.00
Disputed after resolution     USD 110.00
Undated refunds for review    USD 31.00
Support cost                  USD 8.91 (9 chat(s); scope: bot, basis: all)
Cost per reported resolution  USD 1.11
Cost per real resolution      USD 2.97
Cost of false resolutions     USD 3.96

Breakdown: Bot vs human
Bot vs human  Tickets  Reported   True  False  Review  Unmatched   Refunded  Cost/real
------------  -------  --------  -----  -----  ------  ---------  ---------  ---------
bot                 9     88.9%  33.3%      4       0          1  USD 88.00   USD 2.97
human               4    100.0%  75.0%      0       1          0       0.00        n/a

Breakdown: Agent
Agent       Tickets  Reported    True  False  Review  Unmatched   Refunded  Cost/real
----------  -------  --------  ------  -----  ------  ---------  ---------  ---------
AI Agent          9     88.9%   33.3%      4       0          1  USD 88.00   USD 2.97
Jordan Lee        3    100.0%  100.0%      0       0          0       0.00        n/a
Priya Shah        1    100.0%    0.0%      0       1          0       0.00        n/a

Breakdown: Tag / intent
Tag / intent  Tickets  Reported    True  False  Review  Unmatched   Refunded  Cost/real
------------  -------  --------  ------  -----  ------  ---------  ---------  ---------
shipping            5     80.0%   60.0%      1       0          0  USD 20.00   USD 2.97
sizing              2    100.0%   50.0%      0       0          1       0.00   USD 1.98
cancel              1    100.0%    0.0%      1       0          0       0.00        n/a
damaged             1    100.0%    0.0%      1       0          0  USD 68.00        n/a
missing-item        1    100.0%    0.0%      0       1          0       0.00        n/a
payment             1    100.0%    0.0%      1       0          0       0.00        n/a
product-care        1    100.0%  100.0%      0       0          0       0.00   USD 0.99
refund              1    100.0%  100.0%      0       0          0       0.00        n/a

Breakdown: Channel
Channel    Tickets  Reported    True  False  Review  Unmatched   Refunded  Cost/real
---------  -------  --------  ------  -----  ------  ---------  ---------  ---------
chat             8     87.5%   37.5%      2       1          1  USD 20.00   USD 2.97
email            4    100.0%   50.0%      2       0          0  USD 68.00   USD 2.97
instagram        1    100.0%  100.0%      0       0          0       0.00        n/a

Flagged tickets (4)
- G101 | bot (AI Agent) | email | maya@example.com | #1001 via order_field
  Subject: Linen cap arrived damaged
  * refund on order #1001 USD 68.00 at 2026-12-04T20:10:00Z (2.1 days later) - Package never arrived
- G102 | bot (AI Agent) | chat | liam@example.com | #1002 via transcript
  Subject: Where is my scarf?
  * partial refund on order #1002 USD 20.00 at 2026-12-06T17:30:00Z (3.0 days later) - Damaged stitching
  * repeat contact at 2026-12-07T17:00:00Z (4.0 days later) - New ticket G113 (chat, human): Still no scarf
... 2 more; use --limit -1 to show all.

Tickets needing review (1)
- G109 | human (Priya Shah) | chat | chloe@example.com | #1009 via order_field
  Subject: Mug arrived chipped
  * refund on order #1009 USD 31.00 (timestamp unavailable) - Shopify order export
```

Remove `--limit` to list every flagged ticket. Run a Zendesk-style export without a separate refund file:

```bash
support-bot-audit --tickets examples/zendesk_tickets.csv --orders examples/shopify_orders.csv --as-of 2026-12-30 --quiet --summary
```

Beginning of the output:

```text
Support bot audit
Window: 14 days | As of: 2026-12-30T23:59:59.999999Z

Tickets audited             4
Reported resolved           4 (100.0%)
Verified resolutions        1 (25.0%)
False resolutions           0 (0.0% of reported resolutions)
Needs review                2
Unmatched resolutions       1
Refunded after resolution   0.00
Undated refunds for review  USD 15.00
Windows still open          1
```

Save reports in other formats:

```bash
support-bot-audit -t tickets.csv -o orders.csv -r refunds.csv --format html --output report.html --redact
support-bot-audit -t tickets.csv -o orders.csv -r refunds.csv --format csv --output report.csv
support-bot-audit -t tickets.csv -o orders.csv --format json --undated flag --window 30
support-bot-audit -t tickets.csv -o orders.csv --format md --mature-only --as-of 2026-12-30
```

Audit each Shopify store separately if order numbers overlap between stores.

## Input files

### Helpdesk tickets

Column names are detected automatically. Check the mapping with:

```bash
support-bot-audit --tickets examples/zendesk_tickets.csv --show-mapping
```

Output:

```text
[
  {
    "file": "examples/zendesk_tickets.csv",
    "source": "zendesk",
    "columns": {
      "ticket_id": "Id",
      "email": "Requester",
      "created_at": "Ticket created - Timestamp",
      "closed_at": "Solved - Timestamp",
      "status": "Status",
      "channel": "Ticket channel",
      "agent": "Assignee name",
      "tags": "Ticket tags",
      "subject": "Subject",
      "transcript": "Description",
      "reopens": "Reopens"
    }
  }
]
```

Recognized layouts include:

| Helpdesk | Example columns |
|---|---|
| Gorgias | `Ticket ID`, `Creation date`, `Closed date`, `Initial channel`, `Assignee name`, `Customer email`, `Tags`, `Message text` |
| Zendesk | `Id`, `Requester`, `Ticket created - Timestamp`, `Solved - Timestamp`, `Ticket channel`, `Ticket tags`, `Reopens` |
| Shopify Inbox | `Chat ID`, `Started at`, `Ended at`, `Shopper email`, `Handled by bot` |
| Intercom | `Conversation ID`, `Created at`, `Last closed at`, `Conversation state`, `User email`, `Teammate assigned` |
| Re:amaze | `slug`, `created_at`, `archived_at`, `status`, `author_email`, `tag_list`, `category` |
| Generic | `ticket_id`, `customer_email`, `created_at`, `closed_at`, `status`, `channel`, `agent`, `tags`, `subject`, `order_number`, `transcript` |

Helpdesk exports vary by account and configuration. Override any ticket field with a repeatable `--map FIELD=COLUMN`:

```bash
support-bot-audit -t tickets.csv -o orders.csv --map "email=Buyer Contact" --map "closed_at=Done time"
```

Use an empty column to disable a field, for example `--map status=`. List all fields with `support-bot-audit --list-fields`. With multiple ticket files, an override applies to each file containing that column; other files use automatic detection for the field.

Ticket ID and creation time are required, as is a status or closing-time column. If there is no status column, a ticket is considered resolved when it has a closing time, as in Gorgias view exports. Resolved, solved, closed, done, archived, and similar statuses count as resolved. A ticket whose current status is reopened is treated as a previously resolved ticket that failed. Spam and deleted tickets are excluded.

Repeated rows with the same ticket ID, such as message-level exports, are merged into one ticket and their text is combined. If two rows share an ID but have different customer emails, the tool stops with an error.

### Shopify orders

The tool recognizes Shopify's `Name`, `Email`, `Financial Status`, `Paid at`, `Refunded Amount`, `Total`, `Cancelled at`, `Lineitem name`, `Created at`, and `Currency` columns, plus alternatives such as `Order Number`. Multi-line Shopify orders are grouped by order name, and order-level totals are not added repeatedly across line items.

If you add a `Refunded at` column to an enriched order export, the tool uses it to date that order's refund. `Dispute date`, `Chargeback date`, and dispute status columns are also recognized.

### Refunds, returns, and disputes

```csv
Refund ID,Order,Type,Created at,Amount,Currency,Status,Reason
R-001,#1001,refund,2026-12-04 14:10:00 -0600,68.00,USD,success,Package never arrived
```

Only an order or email column is strictly required, together with a date or amount. Supported types are `refund`, `partial_refund`, `return`, `cancellation`, `chargeback`, and `dispute`. Shopify Payments transaction types such as `charge` and `dispute_reversal` are ignored, as are failed or cancelled refunds. Use `--returns` for a returns file without a type column. For Shopify Payments data, review the column names of your export; the tool looks for `Order`, `Amount`, `Type`, and a date such as `Transaction Date` or `Created at`.

Detailed refund records take precedence over the aggregate refund in the order export. If the detailed records cover only part of the order's refunded amount, the remainder is treated as an undated refund.

### Dates and money

Supported timestamps include Shopify's `2026-12-01 10:22:33 -0600`, ISO 8601, Unix seconds and milliseconds, US numeric dates, and dates with English month names. Use `--day-first` for day/month/year dates. Timestamps without an offset are interpreted as UTC unless you set `--timezone America/Chicago`. A date without a time is read as the beginning of that day, so prefer full timestamps for refunds.

Money may include currency symbols or codes, thousands separators, and accounting parentheses. Amounts in different currencies are reported separately. Orders without a currency default to USD.

## How the audit works

### Linking

Each ticket is linked using the first available match:

1. The ticket's order-number field.
2. An order reference in the subject.
3. An order reference in the transcript.
4. The customer's email address, case-insensitive.

In text, write order numbers as `#1001` or `order 1001`. Distinctive order names containing letters, such as `SC-1001`, are also recognized directly. By default, email matching selects the customer's latest order created before the ticket. Use `--email-match all` to check all of that customer's orders existing when the ticket closed. If the order field names an unknown order, the tool warns you and tries the remaining matching methods.

### Detecting false resolutions

An event counts when it occurs **after** the ticket closed and no later than the end of the window, 14 days by default. Refunds and cancellations that happened before closing are not treated as false resolutions.

A repeat contact is a new ticket from the same customer or a ticket referencing the same order. Spam tickets and tickets marked as created by an agent do not count as repeat contacts. Use `--repeat-scope order` to count only contacts about the same order.

Events without timestamps are listed under **Tickets needing review** by default. Use `--undated flag` to count them as false resolutions or `--undated ignore` to leave them out.

Use `--repeat-match intent` to count a later ticket only when it appears to concern the same issue:

```bash
support-bot-audit --tickets examples/gorgias_tickets.csv --orders examples/shopify_orders.csv --as-of 2026-12-30 --repeat-match intent --summary
```

This mode works together with `--repeat-scope`. When both tickets have explicit intents, those intents determine the match. Otherwise the tool compares shared tags, built-in English topics recognized in tags, subjects, and transcripts, and similar subjects. Generic tags such as `vip`, `urgent`, and `ai-resolved` are ignored. Topics include shipping, cancellation, returns and refunds, damaged or missing items, sizing, payment, product care, address changes, accounts, discounts, and subscriptions.

If the tool cannot determine whether two contacts concern the same issue, the default `--unknown-intent review` marks the earlier resolution for review. Use `--unknown-intent include` to count that contact as a failed resolution or `ignore` to disregard it. The summary reports how many repeat contacts were ignored and how many need review. Refunds, cancellations, and other order events are unaffected.

Add your own topics or phrases with a JSON file. Custom phrases are added to the built-in rules:

```bash
support-bot-audit -t examples/gorgias_tickets.csv -o examples/shopify_orders.csv --repeat-match intent --intent-rules examples/intent-rules.json
```

```json
{
  "loyalty": ["loyalty rewards", "reward points", "points balance"],
  "engraving": ["engraving", "engraved", "personalization"]
}
```

### Metrics

- **Reported resolved**: resolved tickets divided by all audited tickets.
- **Verified resolutions**: resolved tickets linked to an order, with no false-resolution evidence and nothing needing review, divided by all audited tickets.
- **False resolutions**: resolved tickets followed by at least one adverse event.
- **Unmatched resolutions**: resolved tickets that could not be linked to an order and had no other adverse evidence. These are not counted as verified.
- **Refunded after resolution**: refund amounts counted once across the report. When several tickets are linked to the same refund, each such ticket is flagged, but the money is attributed to the most recently resolved one for breakdowns. A ticket with several tags appears in several tag groups.
- **Cost**: `--cost-per-chat` applies to bot-handled tickets by default. Use `--cost-scope all` for every ticket and `--cost-basis resolved` if your vendor bills only for reported resolutions. Cost per real resolution divides the billed cost by the verified resolutions in that scope.

Tickets whose observation window has not ended are included and counted as **Windows still open**. Use `--mature-only` to exclude them.

### Bot and human classification

An explicit handled-by-bot flag takes priority. Otherwise, the tool recognizes common assignee names such as `AI Agent`, `Fin`, and `Support Bot`, as well as tags such as `ai-resolved` and `bot-resolved`. Other assigned tickets count as human; unassigned tickets without other indicators are unknown. Add your own names with `--bot-agent "Assistant"` or `--bot-tag handled-by-flow`.

## Options

| Option | Default | Description |
|---|---|---|
| `--version` | — | show program's version number and exit |
| `-t`, `--tickets` | required | helpdesk ticket CSV; repeat for multiple exports |
| `-o`, `--orders` | required | Shopify orders CSV; repeat for multiple exports |
| `-r`, `--refunds` | — | dated refunds, disputes, or returns CSV; repeatable |
| `--returns` | — | returns CSV (rows without a type are treated as returns); repeatable |
| `--map` | — | override a ticket column mapping; empty COLUMN disables the field |
| `--source` | auto | helpdesk export type (default: auto) Choices: auto, gorgias, zendesk, shopify-inbox, intercom, reamaze, generic. |
| `--show-mapping` | off | print detected ticket column mappings and exit |
| `--list-fields` | off | list ticket fields accepted by --map and exit |
| `-w`, `--window` | 14 | days after resolution to check (default: 14) |
| `--cost-per-chat` | — | support cost per conversation, for example 0.99 |
| `--cost-currency` | USD | currency for support costs (default: USD) |
| `--cost-scope` | bot | which conversations incur --cost-per-chat (default: bot) Choices: bot, all. |
| `--cost-basis` | all | bill all in-scope chats or only reported resolutions (default: all) Choices: all, resolved. |
| `--bot-agent` | — | additional exact assignee name to classify as a bot; repeatable |
| `--bot-tag` | — | additional tag identifying bot-handled tickets; repeatable |
| `--resolved-status` | — | additional status to treat as resolved; repeatable |
| `--email-match` | latest | orders linked when matching by email (default: latest) Choices: latest, all. |
| `--repeat-scope` | customer | define repeat contacts by customer or by shared order (default: customer) Choices: customer, order. |
| `--repeat-match` | all | count all repeat contacts or only those about the same issue Choices: all, intent. |
| `--unknown-intent` | review | with `--repeat-match intent`, handle contacts with unknown intent Choices: review, include, ignore. |
| `--intent-rules` | — | JSON file adding topic rules for `--repeat-match intent` |
| `--undated` | review | handling for events without timestamps (default: review) Choices: review, flag, ignore. |
| `--as-of` | — | audit cutoff; date-only values include the whole day (default: now) |
| `--since` | — | include tickets created on or after this date |
| `--until` | — | include tickets created on or before this date |
| `--mature-only` | off | exclude tickets whose observation window has not finished |
| `--timezone` | UTC | timezone for timestamps without an offset (default: UTC) |
| `--day-first` | off | read numeric dates as DD/MM/YYYY instead of MM/DD/YYYY |
| `-f`, `--format` | text | report format (default: text) Choices: text, json, csv, md, html, markdown. |
| `--output` | — | write the report to a file instead of stdout |
| `--force` | off | overwrite an existing output file |
| `--limit` | all | maximum tickets shown per section in text, Markdown, or HTML; -1 shows all |
| `--summary` | off | omit individual tickets (except CSV) |
| `--all-tickets` | off | include every ticket in CSV output, not only flagged and review tickets |
| `--redact` | off | mask customer emails and omit subjects and free-text details |
| `--quiet` | off | suppress warnings on stderr |
| `--fail-on` | never | exit with code 1 if flagged tickets exist, or also if reviews exist Choices: never, flagged, review. |

Exit codes: `0` success, `1` findings matched `--fail-on`, `2` invalid input or options. Existing output files are not overwritten unless you pass `--force`, and input files are never overwritten.

## Library usage

```python
from decimal import Decimal

from support_bot_audit.audit import AuditOptions, run_audit
from support_bot_audit.parsing import parse_datetime
from support_bot_audit.render import render

report = run_audit(
    tickets=["examples/gorgias_tickets.csv"],
    orders=["examples/shopify_orders.csv"],
    refunds=["examples/refunds.csv"],
    options=AuditOptions(
        window_days=14,
        as_of=parse_datetime("2026-12-30", end_of_day=True),
        cost_per_chat=Decimal("0.99"),
    ),
)

print(report["summary"]["reported_resolved"], report["summary"]["true_resolved"])
flags = [t for t in report["tickets"] if t["flagged"]]
for ticket in flags:
    print(ticket["ticket_id"], ", ".join(ticket["reasons"]))

html = render(report, "html")
```

`run_audit` returns a JSON-serializable dictionary with `summary`, `breakdowns`, `tickets`, `matching`, `settings`, and `warnings`. Money values are decimal strings.

## Privacy

Reports can contain customer email addresses and ticket subjects. Use `--redact` to mask email addresses and remove subjects, product names, and free-text details before sharing. Agent names, ticket IDs, order numbers, and tags remain in redacted reports. Do not commit real customer exports to a public repository.

## Limitations

A flag indicates a sequence of events worth reviewing; it does not prove that the support agent caused the refund or that every repeat contact concerns the same issue. Intent matching uses offline heuristics and built-in English topics; add custom rules for other terminology or languages. Pre-sale chats with no matching order appear as unmatched. Include follow-up tickets and refunds covering the full window after the tickets you want to audit.

## Contributing

Issues and pull requests are welcome. Use only synthetic or fully anonymized data in bug reports and tests.

```bash
PYTHONPATH=src python3 -W error -m unittest discover -s tests
python3 examples/generate.py
```

## License

[MIT](LICENSE) © 2026 Camden Bentley.
