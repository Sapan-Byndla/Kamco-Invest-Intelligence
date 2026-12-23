"""Read Arab Times' newspaper layout in an isolated PDFium process.

A page may contain many unrelated items. The headline defines horizontal
bounds and the next headline in those columns ends the article. Within that
area the publisher's Times text objects follow the original column flow.
"""
import base64
from contextlib import closing
from dataclasses import dataclass
import io
import json
import re
import sys
import unicodedata

import pypdfium2 as pdfium

# Cheap page filter only. The Group desk applies its exact entity aliases again
# to each individual headline, byline and article, never to the entire page.
MENTION = re.compile(r"\b(?:kamco|kipco|kuwait projects company|burgan (?:bank|capital))\b", re.I)
COMPOUND = re.compile(
    r"\b(?:(?:short|long|medium)-term|(?:one|two|three|four|five|ten)-year|net-worth|"
    r"market-leading|shariah?-compliant|[a-z]+-(?:based|driven|backed|owned|related|focused))\b", re.I)


@dataclass
class Line:
    left: float
    bottom: float
    right: float
    top: float
    size: float
    baseline: float
    font: str
    text: str

    @property
    def center(self):
        return (self.left + self.right) / 2


def page_objects(page, textpage):
    lines, images = [], []
    for obj in page.get_objects(textpage=textpage):
        if obj.type == pdfium.raw.FPDF_PAGEOBJ_IMAGE:
            images.append(obj)
            continue
        if obj.type != pdfium.raw.FPDF_PAGEOBJ_TEXT:
            continue
        matrix = obj.get_matrix()
        text = unicodedata.normalize("NFKC", obj.extract())
        if not text.strip() or matrix.d <= 0:
            continue
        line = Line(*obj.get_bounds(), matrix.d, matrix.f, obj.get_font().get_base_name(), text)
        prev = lines[-1] if lines else None
        # The printer splits punctuation and fi/fl glyphs into separate runs.
        if (prev and abs(prev.baseline - line.baseline) < 0.8 and prev.font == line.font
                and -line.size < line.left - prev.right < line.size * .6):
            if prev.text.rstrip().endswith(("fi", "fl")) and line.left < prev.right:
                prev.text = prev.text.rstrip() + text.lstrip()
            else:
                prev.text += text
            prev.right = max(prev.right, line.right)
            prev.top, prev.bottom = max(prev.top, line.top), min(prev.bottom, line.bottom)
        else:
            lines.append(line)
    return lines, images


def headlines(lines):
    titles = []
    for line in sorted(lines, key=lambda l: -l.top):
        if not (18 <= line.size < 70 and line.font.startswith("Helvetica") and line.right - line.left > 104):
            continue
        above = next((h for h in reversed(titles) if h.font == line.font and abs(h.size - line.size) < 1
                      and abs(h.center - line.center) < 42 and 0 < h.baseline - line.baseline < 1.7 * h.size), None)
        if above:
            above.text += " " + line.text
            above.left, above.right = min(above.left, line.left), max(above.right, line.right)
            above.bottom, above.baseline = line.bottom, line.baseline
        else:
            titles.append(line)
    return titles


def paragraphs(lines):
    parts, prev = [], None
    for line in lines:
        text = " ".join(line.text.split())
        if not text:
            continue
        if not parts:
            parts.append(text)
        elif parts[-1].endswith("\x02"):
            # In this typesetting a soft line break sometimes replaces an
            # actual compound-word hyphen. Preserve those financial terms.
            joined = parts[-1][:-1] + "-" + text
            parts[-1] = joined if any(m.start() < len(parts[-1]) <= m.end()
                                      for m in COMPOUND.finditer(joined)) else parts[-1][:-1] + text
        elif parts[-1].endswith("-") or (prev.size > 17 and len(prev.text) == 1):
            # Drop caps and line-end hyphens are printed as separate runs.
            if parts[-1].endswith(("fi-", "fl-")):
                parts[-1] = parts[-1][:-1]
            parts[-1] += text
        elif (re.search(r'[.!?][”’"]?$', parts[-1])
              and (line.left - prev.left > 4 or len(parts[-1]) > 550)):
            parts.append(text)
        else:
            parts[-1] += " " + text
        prev = line
    return parts


def lead_image(page, images, heading, floor):
    candidates = []
    for image in images:
        left, bottom, right, top = image.get_bounds()
        if (left >= heading.left - 15 and right <= heading.right + 15
                and bottom >= floor and top <= heading.bottom + 2
                and min(right-left, top-bottom) >= 90 and min(image.get_px_size()) >= 160):
            candidates.append((round(top / 8), -left, (left, bottom, right, top)))
    if not candidates:
        return None
    left, bottom, right, top = max(candidates)[2]
    # Render exactly the image rectangle, respecting the page's clipping mask.
    crop = left, bottom, page.get_width()-right, page.get_height()-top
    if min(crop) < 0 or max(right-left, top-bottom) > 1200:
        return None
    with closing(page.render(scale=1.5, crop=crop)) as bitmap:
        raster = bitmap.to_pil().convert("RGB")
    out = io.BytesIO()
    raster.save(out, "JPEG", quality=86)
    return dict(jpeg=base64.b64encode(out.getvalue()).decode(), width=raster.width, height=raster.height)


def stories(page, textpage):
    lines, images = page_objects(page, textpage)
    titles = headlines(lines)
    for heading in titles:
        title = " ".join(heading.text.split())
        # Include the smaller headings of adjacent briefs and section dividers.
        floor = max((other.top for other in lines if other.top < heading.bottom
                     and other.size >= 14 and other.font.startswith("Helvetica")
                     and min(heading.right, other.right) - max(heading.left, other.left) > 45), default=0)
        area = [line for line in lines if floor < line.baseline < heading.bottom
                and line.left >= heading.left - 17 and line.right <= heading.right + 17]
        author = next((line.text.strip()[3:] for line in area if line.text.strip().lower().startswith("by ")
                       and line.font.startswith("Helvetica") and heading.bottom - line.top < 45), "")
        body = paragraphs([line for line in area if line.font.startswith("Times")
                           and (7.5 <= line.size <= 15 or (line.size > 17 and len(line.text.strip()) == 1))])
        text = " ".join(body)
        if not MENTION.search(f"{title} {author} {text}"):
            continue
        # Decline partial, ambiguous and multi-story extracts. A headline or
        # byline can still link to the publisher page when the copy is unsafe.
        complete = (len(text) >= 200 and "\x02" not in text and re.search(r'[.!?][”’"]?$', text)
                    and len(re.findall(r'KUWAIT CITY, [A-Z][a-z]{2} \d+', text)) <= 1
                    and (author or re.match(r"[A-Z][A-Z .'-]+, [A-Z][a-z]{2} \d+", text)))
        if not complete and not MENTION.search(f"{title} {author}"):
            continue
        item = dict(title=title, author=author, paragraphs=body if complete else [])
        # Byline research pieces commonly contain charts rather than news photos.
        if complete and not author:
            item["image"] = lead_image(page, images, heading, floor)
        yield item


def extract(raw):
    if not raw.startswith(b"%PDF-"):
        raise ValueError("Missing newspaper PDF")
    result, searchable = [], 0
    with closing(pdfium.PdfDocument(raw)) as pdf:
        if not 1 <= len(pdf) <= 80:
            raise ValueError("Unexpected newspaper length")
        for index in range(len(pdf)):
            with closing(pdf[index]) as page, closing(page.get_textpage()) as tp:
                text = " ".join(re.sub(r"\x02\s*", "", tp.get_text_bounded()).split())
                searchable += len(text)
                if not MENTION.search(text):
                    continue
                for item in stories(page, tp):
                    result.append(dict(item, page=index+1))
    if searchable < 250:
        raise ValueError("No searchable newspaper text")
    return result


if __name__ == "__main__":
    json.dump(extract(sys.stdin.buffer.read()), sys.stdout)
