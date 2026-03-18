"""
collectors/hackernews_collector.py

Uses Algolia HN Search API with 3 TIME BANDS to prevent temporal clustering.
Band 1: 2012–2015  |  Band 2: 2015–2017  |  Band 3: 2017–2020
Each band contributes ~60 records, ensuring diverse years in the dataset.
Also fixes: > quote markers, empty title field, text_type mislabeling.
"""

import time
import requests

import config
from utils.logger import get_logger
from utils.cleaner import (
    clean, count_words, count_chars, count_sentences,
    is_quality, detect_text_type,
)
from utils.deduplicator import Deduplicator
from utils.csv_writer import make_record, CSVWriter

log = get_logger("hackernews")

ALGOLIA_BASE = config.HN_ALGOLIA_BASE
CUTOFF_TS    = config.CUTOFF_TS


def _fetch_page(tag: str, page: int, ts_start: int, ts_end: int) -> list[dict]:
    """Fetch one Algolia page within a specific Unix timestamp range."""
    params = {
        "tags":           tag,
        "numericFilters": f"created_at_i>={ts_start},created_at_i<{ts_end}",
        "hitsPerPage":    config.HN_HITS_PER_PAGE,
        "page":           page,
    }
    try:
        r = requests.get(ALGOLIA_BASE, params=params, timeout=15)
        r.raise_for_status()
        return r.json().get("hits", [])
    except Exception as exc:
        log.warning(f"[HN] Fetch error page={page}: {exc}")
        return []


def _parse_hit(hit: dict) -> dict | None:
    raw_text = (
        hit.get("comment_text") or
        hit.get("story_text") or
        hit.get("title") or ""
    )

    # Fix 1: remove > quote markers + URLs + HTML in one clean pass
    text = clean(raw_text, remove_code=False, remove_links=True, remove_quotes=True)

    if not is_quality(text, config.MIN_WORDS, config.MAX_WORDS):
        return None

    date_str  = hit.get("created_at", "")
    year      = date_str[:4] if date_str else ""
    hit_type  = hit.get("_tags", ["comment"])[0]

    # Fix 2: populate title from story_title or default
    title = hit.get("story_title") or hit.get("title") or ""

    # Fix 3: auto-detect text_type instead of blindly labeling all "casual"
    text_type = detect_text_type(text)

    story_url = hit.get("url", "")
    hn_url    = f"https://news.ycombinator.com/item?id={hit.get('objectID', '')}"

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
        notes=f"type={hit_type}",
        url=story_url or hn_url,
        title=title,
        char_count=count_chars(text),
        sentence_count=count_sentences(text),
    )


def collect(quota: int, dedup: Deduplicator, writer: CSVWriter) -> int:
    """
    Collect up to `quota` HN records spread across 3 time bands.
    Prevents all records landing on a single day.
    """
    log.info(f"[HackerNews] Starting — target: {quota}")
    collected = 0

    for band_label, ts_start, ts_end, band_quota in config.HN_TIME_BANDS:
        if collected >= quota:
            break

        band_remaining = min(band_quota, quota - collected)
        log.info(f"[HN] Band {band_label}: collecting up to {band_remaining} records")

        for tag in ("comment", "story"):
            if band_remaining <= 0:
                break
            page = 0
            while band_remaining > 0:
                hits = _fetch_page(tag, page, ts_start, ts_end)
                if not hits:
                    break

                batch = []
                for hit in hits:
                    if band_remaining <= 0:
                        break
                    rec = _parse_hit(hit)
                    if rec is None:
                        continue
                    if dedup.is_duplicate(rec["text"]):
                        continue
                    rec["text_hash"] = dedup.register(rec["text"])
                    batch.append(rec)
                    collected += 1
                    band_remaining -= 1

                if batch:
                    writer.write_batch(batch)
                    if config.PER_SOURCE_CSV:
                        writer.write_source_csv(batch, "hackernews")
                    log.info(
                        f"[HN] Band={band_label} tag={tag} page={page} "
                        f"+{len(batch)} (total={collected})"
                    )

                page += 1
                if page > 8:
                    break
                time.sleep(0.6)

    log.info(f"[HackerNews] Finished — collected {collected}")
    return collected
