import csv
import tempfile
import unittest
from pathlib import Path

from support_bot_audit.audit import AuditOptions, run_audit
from support_bot_audit.parsing import parse_datetime

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


def ticket(**kw):
    row = {
        "ticket_id": "T1",
        "customer_email": "buyer@example.com",
        "created_at": "2026-12-02 10:00:00 -0600",
        "closed_at": "2026-12-02 11:00:00 -0600",
        "status": "closed",
        "channel": "chat",
        "assignee": "AI Agent",
        "tags": "shipping",
        "subject": "Where is my parcel?",
        "order_number": "#1001",
        "transcript": "",
    }
    row.update(kw)
    return row


def order(**kw):
    row = {
        "Name": "#1001",
        "Email": "buyer@example.com",
        "Financial Status": "paid",
        "Paid at": "2026-12-01 10:22:33 -0600",
        "Refunded Amount": "0.00",
        "Total": "100.00",
        "Cancelled at": "",
        "Lineitem name": "Linen Cap",
        "Created at": "2026-12-01 10:20:00 -0600",
        "Currency": "USD",
    }
    row.update(kw)
    return row


def refund(**kw):
    row = {
        "Refund ID": "R1",
        "Order": "#1001",
        "Type": "refund",
        "Created at": "2026-12-03 10:00:00 -0600",
        "Amount": "100.00",
        "Status": "success",
    }
    row.update(kw)
    return row


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.counter = 0

    def csv(self, rows, headers=None, name=None, delimiter=","):
        self.counter += 1
        path = self.dir / (name or f"data-{self.counter}.csv")
        if headers is None:
            headers = list(dict.fromkeys(k for row in rows for k in row))
        with path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=headers, delimiter=delimiter)
            writer.writeheader()
            writer.writerows(rows)
        return str(path)

    def audit(self, tickets=None, orders=None, refunds=None, returns=None, mapping=None, source="auto", **opts):
        opts.setdefault("as_of", parse_datetime("2026-12-30 23:59:59"))
        return run_audit(
            [self.csv([ticket()] if tickets is None else tickets)],
            [self.csv([order()] if orders is None else orders)],
            refunds=[self.csv(refunds)] if refunds is not None else None,
            returns=[self.csv(returns)] if returns is not None else None,
            options=AuditOptions(**opts),
            mapping=mapping,
            source=source,
        )

    def first(self, **kw):
        return self.audit(**kw)["tickets"][0]
