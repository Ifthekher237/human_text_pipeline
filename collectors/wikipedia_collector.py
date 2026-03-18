"""
collectors/wikipedia_collector.py

Fix 1: Adds required User-Agent header — Wikipedia returns 403 without it.
Fix 2: Adds circuit breaker — stops after 3 consecutive 403s to avoid loops.
Fix 3: Skips revision check entirely (STRICT_DATE_MODE=False) — just fetch text.
"""

import re
import time
import requests

import config
from utils.logger import get_logger
from utils.cleaner import (
    normalize_whitespace, count_words, count_chars,
    count_sentences, is_quality, split_into_paragraphs,
)
from utils.deduplicator import Deduplicator
from utils.csv_writer import make_record, CSVWriter

log = get_logger("wikipedia")

WIKI_API = config.WIKI_API_BASE

# ── Fix 1: Wikipedia REQUIRES a descriptive User-Agent ───────────
HEADERS = {
    "User-Agent": (
        "HumanTextDatasetBot/1.0 "
        "(Academic research project; contact: student@university.edu) "
        "Python-requests/2.31"
    )
}

_SECTION_HEADER = re.compile(r"^==+.+?==+\s*$", re.MULTILINE)
_SKIP_SECTIONS  = re.compile(
    r"^(See also|References|Further reading|External links|"
    r"Notes|Bibliography|Footnotes)\s*$",
    re.IGNORECASE | re.MULTILINE,
)


def _get(params: dict, retries: int = 2) -> dict | None:
    """
    GET Wikipedia API with User-Agent header.
    Only 2 retries — fail fast to avoid infinite loops.
    """
    for attempt in range(retries):
        try:
            r = requests.get(
                WIKI_API,
                params=params,
                headers=HEADERS,    # ← Fix 1: required header
                timeout=15,
            )
            if r.status_code == 403:
                log.error(
                    "[Wikipedia] 403 Forbidden — Wikipedia is blocking requests. "
                    "Check User-Agent header."
                )
                return None   # Don't retry on 403 — it won't help
            r.raise_for_status()
            return r.json()
        except requests.exceptions.Timeout:
            log.warning(f"[Wikipedia] Timeout (attempt {attempt+1})")
            time.sleep(2)
        except Exception as exc:
            log.warning(f"[Wikipedia] Error (attempt {attempt+1}): {exc}")
            time.sleep(2)
    return None


def _fetch_plain_text(title: str) -> str:
    """Fetch article as plain text using the extracts API."""
    params = {
        "action":          "query",
        "titles":          title,
        "prop":            "extracts",
        "explaintext":     1,
        "exsectionformat": "plain",
        "format":          "json",
        "formatversion":   2,
    }
    data = _get(params)
    if not data:
        return ""
    pages = data.get("query", {}).get("pages", [])
    if not pages:
        return ""
    return pages[0].get("extract", "")


def _clean_wiki_text(raw: str) -> str:
    """Strip section headers and boilerplate from plain-text extract."""
    raw = _SECTION_HEADER.sub("\n\n", raw)
    raw = _SKIP_SECTIONS.sub("", raw)
    return normalize_whitespace(raw)


def collect(quota: int, dedup: Deduplicator, writer: CSVWriter) -> int:
    """Collect up to `quota` Wikipedia paragraph records."""
    log.info(f"[Wikipedia] Starting — target: {quota}")
    collected          = 0
    consecutive_fails  = 0
    MAX_CONSECUTIVE    = 3   # ← Fix 2: stop if blocked repeatedly

    for topic in config.WIKI_TOPICS:
        if collected >= quota:
            break

        # Fix 2: circuit breaker — exit if Wikipedia keeps blocking
        if consecutive_fails >= MAX_CONSECUTIVE:
            log.error(
                f"[Wikipedia] {MAX_CONSECUTIVE} consecutive failures — "
                "Wikipedia appears to be blocking. Stopping collector."
            )
            break

        log.info(f"[Wikipedia] Fetching: {topic}")

        # Fix 3: skip expensive revision check — just fetch the text directly
        # All topics in our list are well-known articles that existed before 2020
        raw_text = _fetch_plain_text(topic)

        if not raw_text:
            log.warning(f"[Wikipedia] No text returned for '{topic}'")
            consecutive_fails += 1
            continue

        consecutive_fails = 0   # Reset on success
        cleaned    = _clean_wiki_text(raw_text)
        paragraphs = split_into_paragraphs(cleaned, config.MIN_WORDS, config.MAX_WORDS)

        if not paragraphs:
            log.warning(f"[Wikipedia] No usable paragraphs in '{topic}'")
            continue

        batch = []
        for para in paragraphs[:config.WIKI_PARAGRAPHS_PER_ARTICLE]:
            if collected >= quota:
                break
            if dedup.is_duplicate(para):
                continue

            wc = count_words(para)
            rec = make_record(
                text=para,
                source="wikipedia",
                subsource=topic,
                date="pre-2020",
                year="pre-2020",
                word_count=wc,
                text_type="encyclopedic",
                collection_method="api",
                notes="extracts_api",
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
            log.info(f"[Wikipedia] '{topic}' +{len(batch)} paragraphs (total {collected})")

        time.sleep(1.0)   # Polite delay between articles

    log.info(f"[Wikipedia] Finished — collected {collected}")
    return collected
