"""Compare support tickets by explicit intent, tags, and customer-facing topics."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from .parsing import InputError


TOPICS = {
    "shipping": [
        "shipping", "ship", "shipped", "ships", "shipment", "delivery", "deliver", "delivered",
        "tracking", "track", "parcel", "package", "carrier", "courier", "wismo",
        "where is my", "where s my", "not arrived", "hasn t arrived", "haven t received",
        "not received", "delayed", "late order", "lost package", "lost order",
    ],
    "cancellation": ["cancel", "canceled", "cancelled", "canceling", "cancelling", "cancellation"],
    "returns-refunds": [
        "refund", "refunds", "refunded", "return", "returns", "returned", "returning",
        "exchange", "exchanges", "money back", "reimbursement",
    ],
    "damaged-missing": [
        "damaged", "damage", "broken", "defective", "chipped", "faulty", "missing",
        "missing item", "wrong item", "wrong product", "incorrect item",
    ],
    "sizing": ["size", "sizes", "sizing", "fit", "fitting", "too small", "too large", "too big"],
    "payment": [
        "payment", "payments", "paid", "charge", "charged", "charges", "billing",
        "invoice", "credit card", "double charge", "transaction",
    ],
    "product-care": ["product care", "clean", "cleaning", "wash", "washing", "launder", "care instructions"],
    "address-change": ["change address", "address change", "wrong address", "update address",
                       "shipping address", "delivery address", "change my address"],
    "account": ["password", "login", "log in", "sign in", "account", "reset password"],
    "discounts": ["discount", "discount code", "coupon", "promo", "promotion", "voucher", "gift card"],
    "subscription": ["subscription", "subscriptions", "unsubscribe", "renewal", "recurring"],
}

GENERIC_TAGS = {
    "vip", "urgent", "priority", "high priority", "low priority", "bot", "human", "ai",
    "ai resolved", "bot resolved", "ai agent", "chat", "email", "support", "customer",
    "english", "en", "general", "escalated", "follow up", "followup", "whatsapp",
    "instagram", "new", "open", "closed", "resolved", "question", "help", "other",
    "auto resolved", "automated",
}
STOP = set("""
a an and are as at be been but by can could do does for from get had has have help hello hi
how i i'm in is it me my of on or our please question re re regarding so still thank thanks
the their there this to was we what when where why will with would you your
order orders ticket request issue problem need want fw fwd no yes
""".split())


def normalize(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", text.casefold(), flags=re.UNICODE))


def validate_rules(rules) -> dict[str, list[str]]:
    if not isinstance(rules, dict):
        raise InputError("intent rules must be a JSON object mapping topic names to lists of phrases")
    result = {}
    for name, phrases in rules.items():
        if not isinstance(name, str) or not normalize(name):
            raise InputError("intent topic names must be nonempty strings")
        key = normalize(name).replace(" ", "-")
        if key in result:
            raise InputError(f"duplicate intent topic: {name}")
        if not isinstance(phrases, list) or not phrases or any(
            not isinstance(p, str) or not normalize(p) for p in phrases
        ):
            raise InputError(f"intent topic {name!r} must contain a nonempty list of phrases")
        result[key] = list(phrases)
    return result


def load_rules(path: str) -> dict[str, list[str]]:
    def pairs(items):
        obj = {}
        for k, v in items:
            if k in obj:
                raise InputError(f"{path}: duplicate JSON key {k!r}")
            obj[k] = v
        return obj

    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle, object_pairs_hook=pairs)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise InputError(f"{path}: cannot read intent rules: {exc}") from exc
    return validate_rules(data)


@dataclass
class Profile:
    explicit: set[str]
    tags: set[str]
    topics: set[str]
    subject: set[str]


@dataclass
class Match:
    status: str  # match, different, unknown
    reason: str = ""


class IntentMatcher:
    def __init__(self, rules=None):
        custom = validate_rules(rules or {})
        combined = {k: list(v) for k, v in TOPICS.items()}
        for k, phrases in custom.items():
            combined.setdefault(k, []).extend(phrases)
        self.patterns = {}
        for key, phrases in combined.items():
            alternatives = sorted({normalize(p) for p in [key, *phrases]}, key=lambda p: (-len(p), p))
            self.patterns[key] = re.compile(
                r"(?<!\w)(?:" + "|".join(re.escape(p) for p in alternatives) + r")(?!\w)"
            )
        self.cache: dict[str, Profile] = {}

    def detect(self, text: str) -> set[str]:
        normalized = normalize(text)
        found = set()
        for key, pattern in self.patterns.items():
            value = normalized
            if key == "shipping":
                value = re.sub(r"\b(?:shipping|delivery) address\b", "address", value)
            if pattern.search(value):
                found.add(key)
        return found

    def label(self, text: str) -> set[str]:
        n = normalize(text)
        return self.detect(n) or ({"label:" + n} if n else set())

    def profile(self, t) -> Profile:
        if t.id in self.cache:
            return self.cache[t.id]
        explicit = set()
        for intent in t.intents:
            explicit.update(self.label(intent))
        tags = {normalize(tag) for tag in t.tags if normalize(tag) and normalize(tag) not in GENERIC_TAGS}

        # Detect each field separately so phrases do not span unrelated fields.
        topics = set()
        for text in [*t.intents, *sorted(tags), t.subject]:
            topics.update(self.detect(text))
        if not topics and not explicit:
            topics.update(self.detect(t.transcript))
        words = {
            w for w in normalize(t.subject).split()
            if len(w) > 1 and w not in STOP and not any(ch.isdigit() for ch in w)
        }
        p = Profile(explicit, tags, topics, words)
        self.cache[t.id] = p
        return p

    def compare(self, first, second) -> Match:
        a, b = self.profile(first), self.profile(second)
        if a.explicit and b.explicit:
            common = sorted(a.explicit & b.explicit)
            if common:
                return Match("match", ", ".join(k.removeprefix("label:") for k in common))
            return Match("different")

        common_tags = sorted(a.tags & b.tags)
        common_topics = sorted(a.topics & b.topics)
        if common_topics:
            return Match("match", ", ".join(common_topics))
        if common_tags:
            return Match("match", "shared tag " + ", ".join(common_tags))

        common_words = a.subject & b.subject
        if a.subject and b.subject and common_words:
            overlap = len(common_words) / min(len(a.subject), len(b.subject))
            if len(common_words) >= 2 and overlap >= 0.5:
                return Match("match", "similar subjects")

        if not a.topics and not a.tags and not a.explicit:
            return Match("unknown")
        if not b.topics and not b.tags and not b.explicit:
            return Match("unknown")
        return Match("unknown") if not a.topics or not b.topics else Match("different")
