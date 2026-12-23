"""Normalize publisher headlines and verify the language of original article text."""
import html
import re
from functools import lru_cache

from langdetect import DetectorFactory, LangDetectException
from langdetect.detector_factory import PROFILES_DIRECTORY

DETECTOR = DetectorFactory()
DETECTOR.seed = 0
DETECTOR.load_profile(PROFILES_DIRECTORY)
ALLOWED = {"en", "ar"}
ENTITY = re.compile(r"&(?:#(?:x[0-9a-f]+|[0-9]+);?|[a-z][a-z0-9]+;)", re.I)


def headline(text):
    for _ in range(12):
        decoded = ENTITY.sub(lambda m: html.unescape(m[0]), text)
        if decoded == text:
            break
        text = decoded
    if "\ufffd" in text or re.search(r"&#(?:\d|x[0-9a-f])", text, re.I) or ENTITY.sub(lambda m: html.unescape(m[0]), text) != text:
        return ""
    text = " ".join(text.split())
    # Pair quotation marks at word boundaries, preserving apostrophes inside words.
    return re.sub(r"(?<!\w)'(\S(?:.*?\S)?)'(?!\w)", r"‘\1’", text)


def language_tag(value):
    if isinstance(value, dict):
        value = value.get("alternateName") or value.get("name")
    if not isinstance(value, str):
        return ""
    tag = value.strip().lower().replace("_", "-").split("-")[0]
    return {"english": "en", "eng": "en", "arabic": "ar", "ara": "ar", "french": "fr", "und": ""}.get(tag, tag)


@lru_cache(maxsize=18000)
def original_language(text, declared=""):
    if declared and declared not in ALLOWED:
        return None
    try:
        detector = DETECTOR.create()
        detector.append(text)
        best = detector.get_probabilities()[0]
    except (LangDetectException, IndexError):
        return None
    if best.prob >= 0.75:
        return best.lang if best.lang in ALLOWED else None
    # Short titles can be ambiguous. Only an explicit item-level tag breaks the tie.
    return declared if declared in ALLOWED else None
