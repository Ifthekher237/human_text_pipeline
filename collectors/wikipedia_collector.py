"""
collectors/wikipedia_collector.py

Collects encyclopedic paragraph text from Wikipedia articles.
Uses the MediaWiki API to confirm pre-2020 content and extract clean text.
"""

import re
import time
import requests

import config
from utils.logger import get_logger
from utils.cleaner import (
    strip_html, normalize_whitespace, count_words,
    count_chars, count_sentences, is_quality, split_into_paragraphs,
)
from utils.deduplicator import Deduplicator
from utils.csv_writer import make_record, CSVWriter

log = get_logger("wikipedia")

WIKI_REST  = "https://en.wikipedia.org/api/rest_v1/page/html"
WIKI_API   = config.WIKI_API_BASE

# Patterns to skip in Wikipedia markup
_SKIP_PARAS = re.compile(
    r"^\s*(references|see also|further reading|external links|"
    r"notes|bibliography|contents|navigation menu)\s*$",
    re.IGNORECASE,
)


def _get_pre2020_revision_date(title: str) -> str | None:
    """
    Return the ISO date of the last Wikipedia revision before 2020,
    or None if the article didn't exist pre-2020.
    """
    params = {
        "action":   "query",
        "titles":   title,
        "prop":     "revisions",
        "rvprop":   "timestamp",
        "rvlimit":  1,
        "rvdir":    "older",
        "rvend":    "2020-01-01T00:00:00Z",
        "format":   "json",
        "formatversion": 2,
    }
    try:
        r = requests.get(WIKI_API, params=params, timeout=15)
        r.raise_for_status()
        pages = r.json().get("query", {}).get("pages", [])
        if not pages:
            return None
        revisions = pages[0].get("revisions", [])
        if not revisions:
            return None
        return revisions[0].get("timestamp", "")
    except Exception:
        return None


def _fetch_article_html(title: str) -> str:
    """Fetch rendered HTML of a Wikipedia article."""
    url = f"{WIKI_REST}/{requests.utils.quote(title)}"
    try:
        r = requests.get(url, timeout=20,
                         headers={"Accept": "text/html; charset=utf-8"})
        r.raise_for_status()
        return r.text
    except Exception as exc:
        log.warning(f"[Wikipedia] HTML fetch error '{title}': {exc}")
        return ""


def _extract_paragraphs(html: str) -> list[str]:
    """
    Extract meaningful paragraph text from Wikipedia HTML.
    Strips citations, edit links, tables, infoboxes.
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")

    # Remove unwanted elements
    for tag in soup.find_all(["table", "sup", "span.mw-editsection",
                               "figure", "style", "script"]):
        tag.decompose()

    paras = []
    for p_tag in soup.find_all("p"):
        text = p_tag.get_text(separator=" ")
        text = normalize_whitespace(text)
        # Skip section headers and short fragments
        if _SKIP_PARAS.match(text):
            continue
        if is_quality(text, config.MIN_WORDS, config.MAX_WORDS):
            paras.append(text)

    return paras


def collect(quota: int, dedup: Deduplicator, writer: CSVWriter) -> int:
    """Collect up to `quota` Wikipedia paragraph records."""
    log.info(f"[Wikipedia] Starting — target: {quota}")
    collected = 0
    max_per_article = config.WIKI_PARAGRAPHS_PER_ARTICLE

    for topic in config.WIKI_TOPICS:
        if collected >= quota:
            break

        # Verify the article existed before 2020
        rev_date = _get_pre2020_revision_date(topic)
        if not rev_date:
            if config.STRICT_DATE_MODE:
                log.debug(f"[Wikipedia] Skipping '{topic}' — no pre-2020 revision")
                continue

        year = rev_date[:4] if rev_date else ""

        html = _fetch_article_html(topic)
        if not html:
            continue

        paragraphs = _extract_paragraphs(html)
        if not paragraphs:
            continue

        batch = []
        for para in paragraphs[:max_per_article]:
            if collected >= quota:
                break
            if dedup.is_duplicate(para):
                continue

            wc = count_words(para)
            rec = make_record(
                text=para,
                source="wikipedia",
                subsource=topic,
                date=rev_date or "",
                year=year,
                word_count=wc,
                text_type="encyclopedic",
                collection_method="api",
                notes="extracted_paragraph",
                url=f"https://en.wikipedia.org/wiki/{topic.replace(' ', '_')}",
                title=topic,
                char_count=count_chars(para),
                sentence_count=count_sentences(para),
            )
            rec["text_hash"] = dedup.register(para)
            batch.append(rec)
            collected += 1

        if batch:
            writer.write_batch(batch)
            if config.PER_SOURCE_CSV:
                writer.write_source_csv(batch, "wikipedia")
            log.info(f"[Wikipedia] '{topic}' +{len(batch)} (total {collected})")

        time.sleep(1)

    log.info(f"[Wikipedia] Finished — collected {collected}")
    return collected
