"""
collectors/hackernews_collector.py

Collects pre-2020 HN comments and Ask HN posts using the Algolia
search API (hn.algolia.com/api/v1). No API key required.
"""

import time
import requests

import config
from utils.logger import get_logger
from utils.cleaner import clean, count_words, count_chars, count_sentences, is_quality
from utils.deduplicator import Deduplicator
from utils.csv_writer import make_record, CSVWriter

log = get_logger("hackernews")

ALGOLIA_BASE = config.HN_ALGOLIA_BASE
CUTOFF_TS    = config.CUTOFF_TS


def _fetch_page(tags: str, page: int, hits_per_page: int) -> list[dict]:
    """Fetch one page of results from Algolia HN API."""
    params = {
        "tags":           tags,
        "numericFilters": f"created_at_i<{CUTOFF_TS}",
        "hitsPerPage":    hits_per_page,
        "page":           page,
    }
    try:
        r = requests.get(ALGOLIA_BASE, params=params, timeout=15)
        r.raise_for_status()
        return r.json().get("hits", [])
    except Exception as exc:
        log.warning(f"Page {page} fetch error: {exc}")
        return []


def _parse_hit(hit: dict) -> dict | None:
    """Convert an Algolia hit to a pipeline record, or None if it fails quality."""
    raw_text = hit.get("comment_text") or hit.get("story_text") or hit.get("title") or ""
    text = clean(raw_text, remove_code=False, remove_links=True)

    if not is_quality(text, config.MIN_WORDS, config.MAX_WORDS):
        return None

    ts        = hit.get("created_at_i", 0)
    date_str  = hit.get("created_at", "")
    year      = date_str[:4] if date_str else ""
    hit_type  = hit.get("_tags", ["comment"])[0]  # comment / story
    story_url = hit.get("url", "")
    hn_url    = f"https://news.ycombinator.com/item?id={hit.get('objectID', '')}"

    text_type = "casual" if hit_type == "comment" else "technical"
    notes     = f"type={hit_type}"

    wc = count_words(text)
    return make_record(
        text=text,
        source="hackernews",
        subsource=f"hn_{hit_type}",
        date=date_str,
        year=year,
        word_count=wc,
        text_type=text_type,
        collection_method="api",
        notes=notes,
        url=story_url or hn_url,
        title=hit.get("title", ""),
        char_count=count_chars(text),
        sentence_count=count_sentences(text),
    )


def collect(quota: int, dedup: Deduplicator, writer: CSVWriter) -> int:
    """
    Collect up to `quota` HN records pre-2020.
    Returns actual number collected.
    """
    log.info(f"[HackerNews] Starting — target: {quota}")
    collected = 0

    for tag in ("comment", "story"):
        if collected >= quota:
            break
        page = 0
        while collected < quota:
            hits = _fetch_page(tag, page, config.HN_HITS_PER_PAGE)
            if not hits:
                log.info(f"[HackerNews] No more results for tag={tag} at page {page}")
                break

            batch = []
            for hit in hits:
                if collected >= quota:
                    break
                rec = _parse_hit(hit)
                if rec is None:
                    continue
                if dedup.is_duplicate(rec["text"]):
                    continue
                rec["text_hash"] = dedup.register(rec["text"])
                batch.append(rec)
                collected += 1

            if batch:
                writer.write_batch(batch)
                if config.PER_SOURCE_CSV:
                    writer.write_source_csv(batch, "hackernews")
                log.info(f"[HackerNews] tag={tag} page={page} → +{len(batch)} (total {collected})")

            page += 1
            if page > config.HN_MAX_PAGES:
                break
            time.sleep(0.5)   # Respectful rate limiting

    log.info(f"[HackerNews] Finished — collected {collected}")
    return collected
