"""Export per-publisher outcomes and the published links from the current frozen edition."""
import json
from collections import Counter
from datetime import datetime
from placement import fits
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def write_report(state):
    edition = state["editions"][-1]
    register = json.loads((ROOT / "rebuild/sources.json").read_text())
    sources = []
    for source in register["sources"]:
        check = edition["checks"].get(source["id"])
        if check is None:
            continue
        status = (
            "access_or_fetch_error"
            if not check["ok"]
            else "published"
            if check["published"]
            else "in_window_filtered"
            if check["in_window"]
            else "no_precise_window_match"
            if check["dated"]
            else "no_dated_candidates"
        )
        sources.append(
            dict(
                id=source["id"],
                publisher=source["publisher"],
                registered_route=source["morning_reader"]["route"],
                outcome=status,
                **check
            )
        )
    published = [state["items"][k] for k in edition["today"]]
    candidates = [
        r
        for r in state["items"].values()
        if fits(
            r,
            datetime.fromisoformat(edition["windowStart"]),
            datetime.fromisoformat(edition["cutoff"]),
        )
    ]
    result = {
        "window_start_inclusive": edition["windowStart"],
        "window_end_exclusive": edition["cutoff"],
        "window_candidates": len(candidates),
        "published_at": edition["availableAt"],
        "publishers_attempted": len(sources),
        "routes_completed": sum(c["ok"] for c in sources),
        "publishers_in_edition": len({r["source"] for r in published}),
        "published_headlines": len(published),
        "lead_count": len(edition["lead"]),
        "feed_count": len(published) - len(edition["lead"]),
        "route_outcomes": dict(Counter(c["outcome"] for c in sources)),
        "coverage_note": "Counts describe accessible publisher listings, not complete historical archives. In-window counts precede the editorial gates. A date without a time is excluded when the window cuts through that local date. During recovery, retained records can contribute even if the latest request failed.",
        "publishers": sources,
        "candidate_links": [
            {k: r[k] for k in ("source", "title", "url", "issued")} for r in candidates
        ],
        "articles": [
            {k: r[k] for k in ("source", "title", "url", "issued", "score")} for r in published
        ],
    }
    directory = ROOT / "outputs" / edition["date"]
    directory.mkdir(exist_ok=True, parents=True)
    dest = directory / "market-source-run.json"
    dest.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    return dest


if __name__ == "__main__":
    print(write_report(json.loads((ROOT / "web/data/news.json").read_text())))
