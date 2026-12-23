from collections import defaultdict
import re
from datetime import datetime, timedelta

from listings import norm
from zoneinfo import ZoneInfo


def fits(row, start, end):
    date = datetime.fromisoformat(row["issued"])
    if not row["dateOnly"]:
        return start <= date < end
    midnight = date.replace(hour=0, minute=0, second=0, microsecond=0)
    return start <= midnight and midnight + timedelta(days=1) <= end


def event_key(row):
    text = norm(row["title"])
    day = datetime.fromisoformat(row["issued"]).astimezone(ZoneInfo("Asia/Kuwait")).date()
    fed = re.search(r"\bfed\b|federal reserve|الفيدرالي|الفدرالي|الاحتياطي الاتحادي", text)
    local_bank = re.search(
        r"خليجية|خليجي|قطر المركزي|الكويت المركزي|البنك المركزي السعودي|central bank of (?:kuwait|qatar|saudi)",
        text,
    )
    action = re.search(r"raises?|increases?|hikes?|يرفع|رفع|cuts?|decreases?|يخفض|خفض|holds?|يثبت", text)
    rate = re.search(r"rates?|basis points|الفائدة|نقطة أساس", text)
    if action and rate:
        direction = (
            "up"
            if re.search(r"raise|increase|hike|يرفع|رفع", action[0])
            else "down"
            if re.search(r"cut|decrease|يخفض|خفض", action[0])
            else "hold"
        )
        # An English or Chinese decision can cite the Fed in the same
        # headline. Group it by the bank acting, not the one cited later.
        subject = text[:action.start()]
        if not fed or fed.start() >= action.start():
            if re.search(r"\bboe\b|bank of england|بنك (?:إنجلترا|انجلترا|إنكلترا)", subject):
                return ("central-bank-policy", "GB", direction, day)
            if re.search(r"\bpboc\b|people s bank of china|بنك الشعب الصيني", subject):
                return ("central-bank-policy", "CN", direction, day)
        if fed and not local_bank:
            return ("fed-policy", direction, day)
        if re.search(r"central banks|بنوك مركزية خليجية|البنوك المركزية الخليجية",text):
            return ("gulf-policy-roundup",direction,day)
        market=row.get("markets",[])
        if len(market)==1 and market!=["GL"] and re.search(r"central bank|البنك المركزي|المركزي|المصرف المركزي",text):
            return ("central-bank-policy",market[0],direction,day)
    if row["source"] in ("boursa-disclosures", "federal-reserve", "aamal"):
        return row["id"]
    return (text, day)


def top_five(rows):
    ranked = sorted(rows, key=lambda r: (
        -r["score"], -r["materiality"], -datetime.fromisoformat(r["issued"]).timestamp(), r["id"]
    ))
    return [r["id"] for r in ranked[:5]]


def place(items, start, cutoff, checks):
    groups = defaultdict(list)
    oldest = cutoff - timedelta(days=7)
    for row in items.values():
        if not fits(row, oldest, cutoff):
            continue
        # Exact normalized headline copies form one card. Generic filing labels can recur.
        groups[event_key(row)].append(row)
    ranked = []
    aliases = {}
    for rows in groups.values():
        # Prefer a primary release over press copies of the same identified decision.
        rows.sort(key=lambda r: (-r["evidence"], datetime.fromisoformat(r["issued"]), r["id"]))
        row = rows[0]
        issued = datetime.fromisoformat(row["issued"])
        freshness = 15 if (cutoff - issued).total_seconds() % 86400 <= 43200 else 10
        row["score"] = row["materiality"] + row["relevance"] + row["evidence"] + freshness
        in_window = fits(row, start, cutoff)
        for other in rows[1:]:
            if fits(other, start, cutoff):
                checks[other["source"]]["duplicate"] += 1
        # A single wire picked up by several sites is not independent global corroboration.
        if (
            row["materiality"] <= 0
            or (row["markets"] == ["GL"] and row["evidence"] < 10)
            or row["score"] < 55
        ):
            if in_window:
                checks[row["source"]]["below_gate"] += 1
            continue
        ranked.append(row)
        aliases.update((other["id"], row["id"]) for other in rows[1:])
    ranked.sort(
        key=lambda r: (-r["score"], -datetime.fromisoformat(r["issued"]).timestamp(), r["id"])
    )
    today = [r for r in ranked if fits(r, start, cutoff)]
    for row in today:
        checks[row["source"]]["published"] += 1
    return {
        "lead": top_five(today),
        "today": [r["id"] for r in today],
        "archive": [r["id"] for r in ranked],
        "duplicateOf": aliases,
    }
