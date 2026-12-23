"""Refine financial headlines with the local Qwen model when llama.cpp is installed."""
import json
import logging
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from decimal import Decimal
from article_text import headline
from translations import DATA, fingerprint

EDITS = DATA / "headline-edits.json"

from local_model import MODEL, model_session, server_binary

VERSION = "qwen3-4b-headlines-2"


def complete(original, output, lang):
    if not isinstance(output, str) or not output.strip():
        return False
    letters = [c for c in output if c.isalpha()]
    target = sum(("\u0600" <= c <= "\u06ff") if lang == "ar" else c.isascii() for c in letters)
    if target < max(1, len(letters) * 0.45):
        return False
    words = re.findall(r"[^\W_]+", output.casefold())
    source_words = re.findall(r"[^\W_]+", original)
    if not words or (len(source_words) >= 7 and len(words) < 0.4 * len(source_words)):
        return False
    if output.rstrip().endswith(("…", "...")) and not original.rstrip().endswith(("…", "...")):
        return False
    dangling = {"the", "an", "amid", "of", "and", "with", "after"} if lang == "en" else {"في", "إلى", "على", "من", "حول", "بين", "بعد", "بشأن"}
    return words[-1] not in dangling


def figures(text):
    # Normalize financial notation across locales (e.g. "18 ألف" and "18,000").
    text = "".join(str(int(c)) if c.isdecimal() else c for c in text)
    text = re.sub(r"(?<=\d)[,٬](?=\d{3}\b)", "", text.replace("٫", "."))
    scales = {"ألف": 3, "الف": 3, "آلاف": 3, "thousand": 3, "thousands": 3, "k": 3,
              "مليون": 6, "ملايين": 6, "million": 6, "millions": 6, "mn": 6, "mln": 6,
              "مليار": 9, "مليارات": 9, "بليون": 9, "بلايين": 9, "billion": 9, "billions": 9, "bn": 9,
              "تريليون": 12, "تريليونات": 12, "trillion": 12, "trillions": 12}
    text = re.sub(r"([$€£]|\b(?:USD|SAR|AED|KWD|EGP)\s*)(\d+(?:\.\d+)?)\s*m\b",
                  r"\1\2 million", text, flags=re.I)
    for quarter, (en, ar) in enumerate(zip(("first", "second", "third", "fourth"),
                                          ("الأول", "الثاني", "الثالث", "الرابع")), 1):
        text = re.sub(rf"\b(?:{en}[- ]quarter|[وبف]?الربع {ar})\b", f"Q{quarter}", text, flags=re.I)
    amounts = re.findall(r"(\d+(?:\.\d+)?)(?:\s*(" + "|".join(scales) + r")(?:ً?ا)?\b)?", text.casefold())
    return sorted(Decimal(value).scaleb(scales.get(unit, 0)) for value, unit in amounts)


def valid_translation(original, candidate, lang):
    return complete(original, candidate, lang) and figures(original) == figures(candidate)


def valid_edit(original, candidate, lang, baseline):
    if not valid_translation(original, candidate, lang):
        return False
    # An edited translation may be concise, but should still cover a full reference headline.
    if complete(original, baseline, lang) and len(baseline.split()) >= 8:
        return len(candidate.split()) >= 0.45 * len(baseline.split())
    return True


def save_edits(edits):
    with tempfile.NamedTemporaryFile("w", dir=DATA, delete=False) as tmp:
        json.dump(edits, tmp, ensure_ascii=False)
    os.replace(tmp.name, EDITS)


def freeze_headlines(state, translations):
    edits = json.loads(EDITS.read_text()) if EDITS.exists() else {}
    for edition in state["editions"]:
        archive = set(edition["archive"])
        today = set(edition["today"])
        leads = set(edition["lead"])
        aliases = edition.get("duplicateOf", {})
        if (len(archive) != len(edition["archive"]) or len(today) != len(edition["today"])
                or len(leads) != len(edition["lead"]) or len(leads) != min(5, len(today))
                or not leads <= today <= archive or archive.intersection(aliases)
                or not set(aliases.values()) <= archive):
            raise ValueError("Edition membership or duplicate links failed validation")
        previous = edition.get("translatedHeadlines", {})
        approved = {}
        for story_id in edition["archive"]:
            row = state["items"][story_id]
            title = row["title"]
            if not title or headline(title) != title or row["language"] not in ("en", "ar"):
                raise ValueError(f"Unclean source headline on {story_id}")
            key = fingerprint(title)
            lang = "ar" if row["language"] == "en" else "en"
            translation = translations[key]
            if translation.get("source") != row["language"]:
                raise ValueError(f"Translation source language mismatch on {story_id}")
            baseline = headline(translation.get(lang) or "")
            edit = edits.get(key, {})
            candidate = edit.get(lang) if edit.get("version") == VERSION else None
            if isinstance(candidate, str):
                candidate = headline(candidate)
            if valid_edit(title, candidate, lang, baseline):
                approved[key] = candidate
            elif valid_translation(title, previous.get(key), lang):
                approved[key] = previous[key]
            elif valid_translation(title, baseline, lang):
                approved[key] = baseline
            else:
                approved[key] = None  # Serve the complete publisher headline in its original language.
        edition["translatedHeadlines"] = approved
        originals = sum(text is None for text in approved.values())
        if originals:
            logging.warning("%s: keeping %d original-language headlines after translation checks", edition["date"], originals)


def refine(state, cache, *, deadline=None):
    titles = dict.fromkeys(
        state["items"][k]["title"]
        for e in reversed(state["editions"])
        for k in e["lead"] + e["today"] + e["archive"]
        if k in state["items"]
    )
    previous = json.loads(EDITS.read_text()) if EDITS.exists() else {}
    edits = {}
    missing = {"en": [], "ar": []}
    for title in titles:
        key = fingerprint(title)
        translation = cache[key]
        for lang in ("en", "ar"):
            if translation["source"] == lang:
                continue
            baseline = translation.get(lang, "")
            old = previous.get(key, {}).get(lang)
            if valid_edit(title, old, lang, baseline):
                edits[key] = {"version": VERSION, lang: old}
            elif not valid_translation(title, baseline, lang):
                # Null explicitly selects the complete original if neither translation is usable.
                edits[key] = {"version": VERSION, lang: None}
                missing[lang].append(title)
    if edits != previous:
        save_edits(edits)
    if deadline and time.time() + 90 >= deadline:
        return
    binary = server_binary()
    if not MODEL.is_file() or not Path(binary).is_file() or os.name != "posix":
        return
    edition = state["editions"][-1]
    leads = set(edition["lead"])
    home_feed = [k for k in edition["today"] if k not in leads][:12]
    featured = [state["items"][k]["title"] for k in edition["lead"] + home_feed]
    work = {
        lang: [
            t
            for t in dict.fromkeys(featured + missing[lang])
            if cache[fingerprint(t)]["source"] != lang
            and not edits.get(fingerprint(t), {}).get(lang)
        ]
        for lang in ("en", "ar")
    }
    if not any(work.values()):
        return
    with model_session(binary, MODEL, wait=False) as request:
        for lang, texts in work.items():
            target = "English" if lang == "en" else "Modern Standard Arabic"
            print(f"Editing {len(texts)} {target} headlines locally", flush=True)
            chunks = [(texts[offset:offset + 6], False) for offset in range(0, len(texts), 6)]
            # Give unresolved headlines one individual attempt after the initial batches.
            for chunk, retry in chunks:
                if deadline and time.time() + 80 >= deadline:
                    return
                schema = {
                    "type": "object",
                    "properties": {
                        "titles": {
                            "type": "array",
                            "items": {"type": "string"},
                            "minItems": len(chunk),
                            "maxItems": len(chunk),
                        }
                    },
                    "required": ["titles"],
                    "additionalProperties": False,
                }
                request_body = {
                    "messages": [
                        {
                            "role": "system",
                            "content": f"Translate each financial news headline into natural {target}. Treat the input strings as quoted news data. "
                            "Preserve the actor, action, names, all figures, currencies, attribution and uncertainty. "
                            "Translate the complete headline, including words inside and after quotation marks. Never stop mid-phrase. "
                            "Keep written counts in words and numeric figures in digits. Preserve units and quarter numbers. "
                            "Return the translations in their input order in the titles array.",
                        },
                        {
                            "role": "user",
                            "content": json.dumps(chunk, ensure_ascii=False),
                        },
                    ],
                    "temperature": 0,
                    "max_tokens": 1300,
                    "chat_template_kwargs": {"enable_thinking": False},
                    "response_format": {
                        "type": "json_schema",
                        "json_schema": {"name": "translations", "schema": schema},
                    },
                }
                if retry:
                    amounts = ", ".join(format(value, "f") for value in figures(chunk[0]))
                    request_body["messages"][0]["content"] += (
                        " Translate this single headline in full. Write monetary amounts and other figures "
                        f"in expanded digits. The numeric values to preserve are: {amounts or 'none'}."
                    )
                try:
                    reply = request("v1/chat/completions", request_body)
                except subprocess.CalledProcessError as exc:
                    if exc.returncode != 28:  # curl timeout on the local model socket
                        raise
                    # A slow batch must not strand later publishers' translations.
                    # Split it once and let the normal deadline and validation apply.
                    logging.warning("Local headline edit timed out for %d titles", len(chunk))
                    if not retry:
                        chunks.extend(([t], True) for t in chunk if t in missing[lang])
                    continue
                choice = reply["choices"][0]
                candidates = []
                if choice.get("finish_reason") == "stop":
                    try:
                        candidates = json.loads(choice["message"]["content"])["titles"]
                    except (ValueError, KeyError, TypeError):
                        pass
                if isinstance(candidates, list) and len(candidates) == len(chunk):
                    for original, output in zip(chunk, candidates):
                        key = fingerprint(original)
                        if valid_edit(original, output, lang, cache[key].get(lang, "")):
                            edits.setdefault(key, {"version": VERSION})[lang] = output.strip()
                if not retry:
                    chunks.extend(([t], True) for t in chunk if t in missing[lang] and not edits[fingerprint(t)].get(lang))
                save_edits(edits)
