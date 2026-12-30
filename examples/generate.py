"""Regenerate the synthetic example exports. All customer data is fictional."""

import csv
from pathlib import Path

HERE = Path(__file__).resolve().parent


def write(name, headers, rows):
    with (HERE / name).open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=headers, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def shop(day, time="10:00:00"):
    return f"2026-12-{day:02d} {time} -0600"


orders = []


def order(number, email, total, item, financial="paid", refunded="0.00", cancelled="", second=None):
    orders.append({
        "Name": f"#{number}", "Email": email, "Financial Status": financial,
        "Paid at": shop(1, "10:22:33"), "Currency": "USD", "Total": total,
        "Created at": shop(1, "10:20:00"), "Lineitem quantity": "1",
        "Lineitem name": item, "Cancelled at": cancelled, "Refunded Amount": refunded,
    })
    if second:
        orders.append({"Name": f"#{number}", "Lineitem quantity": "1", "Lineitem name": second})


order(1001, "maya@example.com", "68.00", "Linen Cap - Black", "refunded", "68.00", second="Canvas Tote")
order(1002, "liam@example.com", "84.00", "Merino Scarf", "partially_refunded", "20.00")
order(1003, "sofia@example.com", "45.00", "Cotton Beanie", "voided", cancelled=shop(5, "09:15:00"))
order(1004, "noah@example.com", "120.00", "Wool Jacket")
order(1005, "emma@example.com", "52.00", "Linen Cap - Natural")
order(1006, "oliver@example.com", "39.00", "Leather Cardholder", "refunded", "39.00")
order(1007, "ava@example.com", "95.00", "Silk Bandana")
order(1008, "ethan@example.com", "74.00", "Canvas Backpack", "refunded", "74.00")
order(1009, "chloe@example.com", "31.00", "Ceramic Mug", "refunded", "31.00")
order(1010, "lucas@example.com", "56.00", "Waxed Cap")
order(1011, "grace@example.com", "110.00", "Travel Duffel")
order(1012, "henry@example.com", "42.00", "Cotton Socks")
order(1013, "zoe@example.com", "63.00", "Bucket Hat", "partially_refunded", "15.00")

write("shopify_orders.csv", [
    "Name", "Email", "Financial Status", "Paid at", "Currency", "Total",
    "Created at", "Lineitem quantity", "Lineitem name", "Cancelled at", "Refunded Amount",
], orders)

refund_headers = ["Refund ID", "Order", "Type", "Created at", "Amount", "Currency", "Status", "Reason"]
write("refunds.csv", refund_headers, [dict(zip(refund_headers, r)) for r in [
    ["R-001", "#1001", "refund", shop(4, "14:10:00"), "68.00", "USD", "success", "Package never arrived"],
    ["R-002", "#1002", "refund", shop(6, "11:30:00"), "20.00", "USD", "success", "Damaged stitching"],
    ["R-003", "#1006", "refund", shop(3, "08:05:00"), "39.00", "USD", "success", "Refund issued before closing ticket"],
    ["R-004", "#1008", "refund", shop(27, "16:00:00"), "74.00", "USD", "success", "Refund outside the default window"],
    ["D-001", "#1011", "chargeback", shop(9, "12:00:00"), "110.00", "USD", "open", "Product not received"],
    ["R-005", "#1007", "refund", shop(7, "12:00:00"), "95.00", "USD", "failed", "Gateway rejected refund"],
]])

g_headers = [
    "Ticket ID", "Tags", "Initial channel", "Created by an agent", "Subject",
    "Creation date", "Closed date", "Assignee name", "Customer email", "Order number", "Message text",
]
gorgias = [
    ("G101", "damaged", "email", "Linen cap arrived damaged", 2, "AI Agent", "maya@example.com", "#1001", "The cap is damaged. Can you help?"),
    ("G102", "shipping", "chat", "Where is my scarf?", 3, "AI Agent", "liam@example.com", "", "My order #1002 has not arrived."),
    ("G103", "cancel", "chat", "Please cancel my order", 4, "AI Agent", "sofia@example.com", "", "I ordered yesterday."),
    ("G104", "shipping", "instagram", "Tracking question about #1004", 4, "Jordan Lee", "noah@example.com", "", "Could you check the delivery date?"),
    ("G105", "sizing", "chat", "What size should I buy?", 4, "AI Agent", "emma@example.com", "", "I usually wear a medium."),
    ("G106", "refund", "email", "Return my cardholder", 3, "Jordan Lee", "oliver@example.com", "#1006", "Thanks for processing the return."),
    ("G107", "shipping", "chat", "Delivery estimate", 5, "AI Agent", "ava@example.com", "#1007", "When will this ship?"),
    ("G108", "product-care", "email", "Cleaning my backpack", 5, "AI Agent", "ethan@example.com", "#1008", "How do I clean it?"),
    ("G109", "missing-item", "chat", "Mug arrived chipped", 6, "Priya Shah", "chloe@example.com", "#1009", "There is a chip on the rim."),
    ("G110", "shipping", "chat", "Change shipping address", 28, "AI Agent", "lucas@example.com", "#1010", "Can I still change the address?"),
    ("G111", "payment", "email", "Question about my charge", 6, "AI Agent", "grace@example.com", "#1011", "I was charged but have no confirmation."),
    ("G112", "sizing", "chat", "Do you sell kids sizes?", 7, "AI Agent", "visitor@example.com", "", "Looking for a gift."),
    ("G113", "shipping", "chat", "Still no scarf", 7, "Jordan Lee", "LIAM@example.com", "#1002", "Following up on my earlier chat."),
]
rows = []
for tid, tags, channel, subject, day, agent, email, num, message in gorgias:
    rows.append(dict(zip(g_headers, [
        tid, tags, channel, "false", subject, shop(day, "11:00:00"),
        "" if tid == "G110" else shop(day, "12:00:00"),
        agent, email, num, message,
    ])))
# Message-level exports can contain several rows for the same ticket.
rows.append(dict(zip(g_headers, [
    "G103", "cancel", "chat", "false", "Please cancel my order", shop(4, "11:00:00"),
    shop(4, "12:00:00"), "AI Agent", "sofia@example.com", "", "Please check order number 1003.",
])))
write("gorgias_tickets.csv", g_headers, rows)

z_headers = [
    "Id", "Subject", "Status", "Requester", "Assignee name", "Ticket channel",
    "Ticket created - Timestamp", "Solved - Timestamp", "Ticket tags", "Description", "Reopens",
]
write("zendesk_tickets.csv", z_headers, [dict(zip(z_headers, r)) for r in [
    ["Z201", "Help with bucket hat", "solved", "Zoe <zoe@example.com>", "Zendesk AI agent", "chat",
     "2026-12-08T15:00:00Z", "2026-12-08T15:20:00Z", "sizing", "My hat is too small.", "0"],
    ["Z202", "Sock exchange question", "solved", "henry@example.com", "Priya Shah", "web",
     "2026-12-08T16:00:00Z", "2026-12-08T17:00:00Z", "returns sizing", "Can I exchange order 1012?", "1"],
    ["Z203", "Gift wrapping", "closed", "buyer@example.com", "Zendesk AI agent", "chat",
     "2026-12-09T16:00:00Z", "2026-12-09T16:10:00Z", "pre-sale", "Do you offer gift wrapping?", "0"],
    ["Z204", "Care instructions", "solved", "emma@example.com", "Priya Shah", "email",
     "2026-12-25T16:00:00Z", "2026-12-25T16:10:00Z", "product-care", "Is the linen cap washable?", "0"],
]])
