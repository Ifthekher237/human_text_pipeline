"""
collectors/wayback_collector.py

Collects archived human-written blog/article content from the
Wayback Machine (web.archive.org) using the CDX API.
newspaper3k extracts clean article text from archived pages.
"""

import random
import time
import requests
from newspaper import Article, ArticleException

import config
from utils.logger import get_logger
from utils.cleaner import (
    count_words, count_chars, count_sentences,
    is_quality, split_into_paragraphs, normalize_whitespace,
)
from utils.deduplicator import Deduplicator
from utils.csv_writer import make_record, CSVWriter

log = get_logger("wayback")

CDX_API   = config.WAYBACK_CDX_BASE
FETCH_BASE = config.WAYBACK_FETCH_BASE

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/110.0.0.0 Safari/537.36"
    )
}


def _query_cdx(domain: str, limit: int = 20) -> list[tuple[str, str]]:
    """
    Query CDX API for archived URLs from a domain before 2020.
    Returns a list of (timestamp, original_url) tuples.
    """
    params = {
        "url":        f"*.{domain}/*",
        "output":     "json",
        "fl":         "timestamp,original",
        "filter":     "statuscode:200",
        "to":         config.WAYBACK_BEFORE_TS,
        "limit":      limit,
        "collapse":   "urlkey",
        "matchType":  "domain",
    }
    try:
        r = requests.get(CDX_API, params=params, timeout=20)
        r.raise_for_status()
        rows = r.json()
        if len(rows) < 2:
            return []
        # rows[0] is the header row
        return [(row[0], row[1]) for row in rows[1:]]
    except Exception as exc:
        log.warning(f"[Wayback] CDX error domain={domain}: {exc}")
        return []


def _build_wayback_url(timestamp: str, original_url: str) -> str:
    return f"{FETCH_BASE}/{timestamp}/{original_url}"


def _extract_article(wayback_url: str) -> tuple[str, str, str] | None:
    """
    Use newspaper3k to extract text from a Wayback Machine URL.
    Returns (text, title, original_url) or None on failure.
    """
    try:
        article = Article(wayback_url, request_timeout=20)
        article.download()
        article.parse()
        return article.text, article.title or "", wayback_url
    except (ArticleException, Exception) as exc:
        log.debug(f"[Wayback] Extract failed {wayback_url}: {exc}")
        return None


def collect(quota: int, dedup: Deduplicator, writer: CSVWriter) -> int:
    """Collect up to `quota` archived web text records."""
    log.info(f"[Wayback] Starting — target: {quota}")
    collected = 0
    domains   = config.WAYBACK_DOMAINS[:]
    random.shuffle(domains)

    for domain in domains:
        if collected >= quota:
            break

        log.info(f"[Wayback] Querying CDX for domain: {domain}")
        snapshots = _query_cdx(domain, limit=config.WAYBACK_PAGES_PER_DOMAIN)
        if not snapshots:
            continue

        random.shuffle(snapshots)

        for ts, orig_url in snapshots:
            if collected >= quota:
                break

            wayback_url = _build_wayback_url(ts, orig_url)
            result = _extract_article(wayback_url)
            if result is None:
                continue

            raw_text, title, url = result
            raw_text = normalize_whitespace(raw_text)

            # Try to get paragraph-quality chunks from longer articles
            chunks = split_into_paragraphs(raw_text, config.MIN_WORDS, config.MAX_WORDS)
            if not chunks:
                if is_quality(raw_text, config.MIN_WORDS, config.MAX_WORDS):
                    chunks = [raw_text]
                else:
                    continue

            # Parse date from CDX timestamp (format: YYYYMMDDHHmmSS)
            year     = ts[:4] if len(ts) >= 4 else ""
            date_str = f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}" if len(ts) >= 8 else ""

            batch = []
            for chunk in chunks[:3]:    # Max 3 chunks per page
                if collected >= quota:
                    break
                if dedup.is_duplicate(chunk):
                    continue

                wc = count_words(chunk)
                rec = make_record(
                    text=chunk,
                    source="wayback",
                    subsource=domain,
                    date=date_str,
                    year=year,
                    word_count=wc,
                    text_type="mixed",
                    collection_method="archive",
                    notes=f"archived_from={domain}",
                    url=url,
                    title=title,
                    char_count=count_chars(chunk),
                    sentence_count=count_sentences(chunk),
                )
                rec["text_hash"] = dedup.register(chunk)
                batch.append(rec)
                collected += 1

            if batch:
                writer.write_batch(batch)
                if config.PER_SOURCE_CSV:
                    writer.write_source_csv(batch, "wayback")
                log.info(f"[Wayback] {domain} +{len(batch)} (total {collected})")

            time.sleep(random.uniform(3, 6))

    log.info(f"[Wayback] Finished — collected {collected}")
    return collected
