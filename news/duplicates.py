"""Consolidate separately published versions of the same event before publication."""
from collections import Counter
from datetime import datetime
from math import log
import re
import unicodedata

from translations import fingerprint
from placement import top_five
from listings import norm

STOP = set(
    "a an and are as at be by for from in into its of on or s the to with news says said".split()
)
SYNONYMS = {
    "finances": "finance",
    "financing": "finance",
    "financed": "finance",
    "funds": "finance",
    "funding": "finance",
    "funded": "finance",
    "fund": "finance",
    "photovoltaic": "solar",
    "energy": "power",
    "dirham": "aed",
    "dirhams": "aed",
    "emirates": "uae",
    "emirati": "uae",
    "usa": "us",
    "american": "us",
    "britain": "uk",
    "british": "uk",
    "chinese": "china",
    "million": "mn",
    "mln": "mn",
    "billion": "bn",
    "assistance": "aid",
}
PROTECTED = {"boursa-disclosures", "federal-reserve", "aamal"}


def signature(title):
    title = unicodedata.normalize("NFKC", title).casefold()
    title = re.sub(r"united arab emirates|u\.a\.e\.", "uae", title)
    title = re.sub(r"\bunited states(?: of america)?\b|\bu\.s\.(?:a\.)?", "us", title)
    title = re.sub(r"\bunited kingdom\b|\bu\.k\.", "uk", title)
    return {
        SYNONYMS.get(t, t)
        for t in re.findall(r"[a-z]+|\d+(?:\.\d+)?", title)
        if t not in STOP
    }


def consolidate(edition, items, translations, readers):
    rows = [items[k] for k in edition["archive"]]
    original_titles = {r["id"]: norm(r["title"]) for r in rows}
    titles = {
        r["id"]: signature(translations[fingerprint(r["title"])].get("en", r["title"]))
        for r in rows
    }
    frequency = Counter(t for terms in titles.values() for t in terms)
    weights = {
        t: 1 + log((1 + len(rows)) / (1 + count)) for t, count in frequency.items()
    }
    country_terms = {
        "uae",
        "saudi",
        "qatar",
        "qatari",
        "kuwait",
        "kuwaiti",
        "bahrain",
        "bahraini",
        "oman",
        "omani",
        "egypt",
        "egyptian",
        "jordan",
        "morocco",
        "us",
        "uk",
        "china",
    }

    def issuer(row):
        text = translations[fingerprint(row["title"])].get("en", row["title"]).lower()
        parts = re.split(
            r"\b(?:strongly )?(?:condemns?|rejects?|welcomes?|denounces?|approves?|announces?)\b",
            text,
            maxsplit=1,
        )
        return (signature(parts[0]) & country_terms) if len(parts) > 1 else set()

    def matches(a, b):
        if not set(a["markets"]).intersection(b["markets"]):
            return False
        actor_a, actor_b = issuer(a), issuer(b)
        if actor_a and actor_b and actor_a.isdisjoint(actor_b):
            return False
        left, right = titles[a["id"]], titles[b["id"]]
        common = left & right
        if len(common) < 4 or len(common) < min(len(left), len(right)) * 0.58:
            return False
        numbers = lambda words: {
            t for t in words if t[0].isdigit() or t in ("bn", "mn")
        }
        if numbers(left) != numbers(right):
            return False
        # Opposite moves and distinct quarters should survive similar boilerplate.
        for group in (
            {"rise", "rises", "up", "increase", "increases", "gain", "gains"},
            {"fall", "falls", "down", "cut", "cuts", "drop", "drops"},
            {"denies", "deny", "rejects", "reject", "not"},
        ):
            if bool(left & group) != bool(right & group):
                return False
        shared = sum(weights[t] for t in common)
        total = lambda words: sum(weights[t] for t in words)
        return shared / total(left | right) >= 0.65 or (
            shared / min(total(left), total(right)) >= 0.87
            and shared / max(total(left), total(right)) >= 0.60
        )

    kept = []
    removed = {}
    today = set(edition["today"])
    # Prefer a current, well-evidenced original with readable copy.
    rows.sort(
        key=lambda r: (
            r["id"] not in today,
            -r["evidence"],
            not bool(readers.get(r["id"], {}).get("paragraphs")),
            -r["score"],
            r["issued"],
            r["id"],
        )
    )
    for r in rows:
        when = datetime.fromisoformat(r["issued"])
        def same_event(other):
            if r["source"] in PROTECTED or other["source"] in PROTECTED:
                return False
            hours = abs((when - datetime.fromisoformat(other["issued"])).total_seconds()) / 3600
            title = original_titles[r["id"]]
            exact = title == original_titles[other["id"]]
            if exact and r["source"] != other["source"] and len(set(title.split())) >= 9:
                return hours <= 72 and bool(set(r["markets"]).intersection(other["markets"]))
            if hours > 36:
                return False
            return exact if r["source"] == other["source"] else matches(r, other)

        match = next(
            (other for other in kept if same_event(other)),
            None,
        )
        if match:
            removed[r["id"]] = match["id"]
            if r["id"] in today:
                check = edition["checks"][r["source"]]
                check["duplicate"] += 1
                check["published"] -= 1
        else:
            kept.append(r)
    for field in ("archive", "today"):
        edition[field] = [k for k in edition[field] if k not in removed]
    edition["lead"] = top_five(items[k] for k in edition["today"])
    # An exact-title alias from placement may point to a wire copy merged here.
    previous = edition.get("duplicateOf", {})
    edition["duplicateOf"] = {key: removed.get(target, target) for key, target in previous.items()}
    edition["duplicateOf"].update(removed)
    return removed
