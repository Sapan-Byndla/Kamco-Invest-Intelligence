"""Prepare bilingual reader text locally. Keys identify the exact original field."""
import hashlib
import html
import json
import os
import re
import tempfile
from functools import lru_cache
from pathlib import Path

from langdetect import DetectorFactory, detect, LangDetectException

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "web/data"
CACHE = DATA / "translations.json"
MODELS = ROOT / "reference/models/translation"
DetectorFactory.seed = 0


def fingerprint(text):
    return hashlib.sha256(text.encode()).hexdigest()


def language(text, hint):
    if (
        re.search(r"[\u0621-\u064a]", text)
        and sum("\u0621" <= c <= "\u064a" for c in text)
        > sum(c.isascii() and c.isalpha() for c in text) / 2
    ):
        return "ar"
    if len(text.split()) >= 4:
        try:
            candidate = detect(text)
            if candidate == "en":
                return "en"
            if candidate == "fr" and (
                hint == "fr"
                or re.search(
                    r"\b(?:le|la|les|des|du|une|aux|pour|dans|sur|est|avec)\b|[àâçéèêëîïôùûüœ]",
                    text,
                    re.I,
                )
            ):
                return "fr"
        except LangDetectException:
            pass
    return "fr" if hint == "fr" else "en"


@lru_cache(maxsize=1)
def engine(src, dst):
    import ctranslate2
    import sentencepiece

    path = MODELS / f"{src}_{dst}"
    tokenizer = sentencepiece.SentencePieceProcessor(
        model_file=str(path / "sentencepiece.model")
    )
    return tokenizer, ctranslate2.Translator(
        str(path / "model"), device="cpu", compute_type="int8", intra_threads=4
    )


TERMS = {
    "UAE": "United Arab Emirates",
    "GCC": "Gulf Cooperation Council",
    "KSA": "Saudi Arabia",
    "CBUAE": "Central Bank of the United Arab Emirates",
    "FINTECH": "financial technology",
    "AI": "artificial intelligence",
    "FDI": "foreign direct investment",
    "GDP": "gross domestic product",
    "IPO": "initial public offering",
    "ECB": "European Central Bank",
}
CURRENCIES = {
    "AED": "dirhams",
    "KWD": "Kuwaiti dinars",
    "SAR": "Saudi riyals",
    "USD": "US dollars",
}
NUMBER = re.compile(r"\d+(?:[,.٫٬]\d+)*")


def model_input(text, src, dst):
    if (src, dst) != ("en", "ar"):
        return text
    text = re.sub(
        r"\b(AED|KWD|SAR|USD)\s*([\d,.]+(?:\s+(?:million|billion|trillion))?)\b",
        lambda m: m[2] + " " + CURRENCIES[m[1]],
        text,
    )
    return re.sub(
        r"\b(" + "|".join(TERMS) + r")\b",
        lambda m: TERMS[m[1].upper()],
        text,
        flags=re.I,
    )


def translate_batch(texts, src, dst, *, protect_numbers=True):
    tokenizer, translator = engine(src, dst)
    pieces, owners = [], []
    for i, text in enumerate(texts):
        text = model_input(text, src, dst)
        for sentence in re.split(r"(?<=[.!?؟؛])\s+|\n+", text):
            tokens = tokenizer.encode(sentence, out_type=str)
            for offset in range(0, len(tokens), 160):
                pieces.append(tokens[offset : offset + 160])
                owners.append(i)
    result = [[] for _ in texts]
    for i, response in zip(
        owners,
        translator.translate_batch(
            pieces,
            beam_size=1,
            max_batch_size=1100,
            batch_type="tokens",
            max_decoding_length=320,
            repetition_penalty=1.05,
            no_repeat_ngram_size=4,
        ),
        strict=True,
    ):
        result[i].append(
            html.unescape("".join(response.hypotheses[0]).replace("▁", " ")).strip()
        )
    outputs = [" ".join(parts).strip() for parts in result]
    if not all(outputs):
        raise ValueError(f"Empty {src}-{dst} translation")
    if protect_numbers:
        # Keep reported rates, amounts and dates even if the model spells out or drops digits.
        for i, original in enumerate(texts):
            source = model_input(original, src, dst)
            numbers = NUMBER.findall(source)
            if not numbers or all(n in outputs[i] for n in numbers):
                continue
            parts = re.split("(" + NUMBER.pattern + ")", source)
            indices = [
                j for j in range(0, len(parts), 2) if any(c.isalpha() for c in parts[j])
            ]
            if indices:
                prose = translate_batch(
                    [parts[j] for j in indices], src, dst, protect_numbers=False
                )
                for j, text in zip(indices, prose, strict=True):
                    parts[j] = text
            outputs[i] = " ".join(p.strip() for p in parts if p.strip())
    return outputs


def save(cache):
    with tempfile.NamedTemporaryFile("w", dir=DATA, delete=False) as f:
        json.dump(cache, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(f.name, CACHE)


def prepare(state, *, headlines_only=False):
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    readers = (
        json.loads((DATA / "reader.json").read_text())
        if (DATA / "reader.json").exists()
        else {}
    )
    requests = {}
    headline_languages = {}
    seen = set()
    for ed in reversed(state["editions"]):
        for key in ed["lead"] + ed["today"] + ed["archive"]:
            if key in seen:
                continue
            seen.add(key)
            row = state["items"].get(key)
            if not row:
                continue
            fields = [row["title"]]
            if row["language"] in ("en", "ar"):
                headline_languages[fingerprint(row["title"])] = row["language"]
            if not headlines_only:
                copy = readers.get(key, {})
                fields.extend(copy.get("paragraphs", []))
                photo = copy.get("image") or row.get("image") or {}
                # Captions may occur in the credit field. Keep short photographer names verbatim.
                fields.extend(
                    t
                    for t in (photo.get("alt"), photo.get("credit"))
                    if t and len(t.split()) >= 5
                )
            for text in fields:
                requests.setdefault(fingerprint(text), (text, row["language"]))
    if not headlines_only:
        cache = {k: v for k, v in cache.items() if k in requests}
    for k, (text, hint) in requests.items():
        title_language = headline_languages.get(k)
        current = cache.get(k, {})
        if current.get("languageRevision") != 2 or (title_language and current.get("source") != title_language):
            source = title_language or language(text, hint)
            if k not in cache or cache[k]["source"] != source:
                cache[k] = {"source": source}
            cache[k]["languageRevision"] = 2
    for src, dst in (("fr", "en"), ("ar", "en"), ("en", "ar")):
        pending = []
        for key, (text, _) in requests.items():
            entry = cache[key]
            original = entry["source"]
            if dst == original or dst in entry:
                continue
            if src == original:
                pending.append((key, text))
            elif src == "en" and original == "fr":
                pending.append((key, entry["en"]))
        if pending:
            print(f"Translating {len(pending)} fields {src} → {dst}", flush=True)
        for pos in range(0, len(pending), 32):
            batch = pending[pos : pos + 32]
            translated = translate_batch([text for _, text in batch], src, dst)
            for (key, _), value in zip(batch, translated, strict=True):
                cache[key][dst] = value
            save(cache)
    save(cache)
    engine.cache_clear()
    return cache
