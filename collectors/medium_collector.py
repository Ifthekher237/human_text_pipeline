"""
collectors/medium_collector.py

Medium publications expose RSS feeds that include full article content
for older (pre-2020) articles before the paywall era.
Uses feedparser to parse feeds — no scraping, no auth.
"""

import re
import time
import feedparser
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from bs4 import BeautifulSoup

import config
from utils.logger import get_logger
from utils.cleaner import (
    normalize_whitespace, count_words, count_chars,
    count_sentences, is_quality, split_into_paragraphs, detect_text_type,
)
from utils.deduplicator import Deduplicator
from utils.csv_writer import make_record, CSVWriter

log = get_logger("medium")

CUTOFF = datetime(2020, 1, 1, tzinfo=timezone.utc)

_BOILERPLATE = [
    "become a member", "sign in", "subscribe", "follow me",
    "claps", "responses", "published in", "written by",
    "read more", "medium member", "get unlimited access",
]


def _is_boilerplate(text: str) -> bool:
    tl = text.lower()
    return any(b in tl for b in _BOILERPLATE)


def _parse_entry_date(entry) -> datetime | None:
    """Extract datetime from RSS entry."""
    for attr in ("published_parsed", "updated_parsed"):
        val = getattr(entry, attr, None)
        if val:
            try:
                import calendar
                ts = calendar.timegm(val)
                return datetime.fromtimestamp(ts, tz=timezone.utc)
            except Exception:
                pass
    # Try string parsing
    for attr in ("published", "updated"):
        val = getattr(entry, attr, "")
        if val:
            try:
                return parsedate_to_datetime(val).astimezone(timezone.utc)
            except Exception:
                pass
    return None


def _extract_text_from_html(html_content: str) -> str:
    """Extract clean text from Medium article HTML in RSS feed."""
    soup = BeautifulSoup(html_content, "lxml")

    # Remove figures, images, iframes
    for tag in soup.find_all(["figure", "img", "iframe", "script", "style"]):
        tag.decompose()

    paragraphs = []
    for tag in soup.find_all(["p", "h2", "h3", "blockquote", "li"]):
        t = normalize_whitespace(tag.get_text(separator=" "))
        if len(t) > 40 and not _is_boilerplate(t):
            paragraphs.append(t)

    return "\n\n".join(paragraphs)


def _parse_entry(entry, feed_url: str) -> list[dict] | None:
    """
    Parse a single RSS entry into one or more text records.
    Returns list of records (split into paragraphs if too long).
    """
    # Check date
    pub_dt = _parse_entry_date(entry)
    if pub_dt is None or pub_dt >= CUTOFF:
        return None

    date_str = pub_dt.strftime("%Y-%m-%d")
    year     = str(pub_dt.year)

    # Extract HTML content — Medium puts full article in content:encoded
    html_content = ""
    if hasattr(entry, "content") and entry.content:
        html_content = entry.content[0].get("value", "")
    if not html_content and hasattr(entry, "summary"):
        html_content = entry.summary

    if not html_content:
        return None

    raw_text = _extract_text_from_html(html_content)
    if not raw_text:
        return None

    cleaned = normalize_whitespace(raw_text)

    # Split into paragraph chunks if article is too long
    chunks = split_into_paragraphs(cleaned, config.MIN_WORDS, config.MAX_WORDS)
    if not chunks:
        if is_quality(cleaned, config.MIN_WORDS, config.MAX_WORDS):
            chunks = [cleaned]
        else:
            return None

    # Extract domain/publication from feed URL
    pub_match = re.search(r"medium\.com/feed/(.+)", feed_url)
    subsource = pub_match.group(1) if pub_match else "medium"

    title = getattr(entry, "title", "")
    url   = getattr(entry, "link",  "")

    records = []
    for chunk in chunks[:5]:   # Max 5 chunks per article
        if _is_boilerplate(chunk):
            continue
        wc = count_words(chunk)
        records.append(make_record(
            text=chunk,
            source="medium",
            subsource=f"medium/{subsource}",
            date=date_str,
            year=year,
            word_count=wc,
            text_type=detect_text_type(chunk),
            collection_method="rss",
            notes=f"publication={subsource}",
            url=url,
            title=title,
            char_count=count_chars(chunk),
            sentence_count=count_sentences(chunk),
        ))

    return records if records else None


def collect(quota: int, dedup: Deduplicator, writer: CSVWriter) -> int:
    """Collect pre-2020 Medium articles via RSS feeds."""
    log.info(f"[Medium] Starting — target: {quota}")
    collected         = 0
    consecutive_fails = 0
    MAX_FAILS         = 8

    for feed_url in config.MEDIUM_FEEDS:
        if collected >= quota:
            break
        if consecutive_fails >= MAX_FAILS:
            log.error(f"[Medium] {MAX_FAILS} consecutive feed failures — stopping.")
            break

        log.info(f"[Medium] Parsing feed: {feed_url}")
        try:
            feed = feedparser.parse(feed_url)
        except Exception as exc:
            log.warning(f"[Medium] Feed parse error: {exc}")
            consecutive_fails += 1
            continue

        entries = feed.get("entries", [])
        if not entries:
            log.warning(f"[Medium] Empty feed: {feed_url}")
            consecutive_fails += 1
            continue

        consecutive_fails = 0
        pre2020_count = 0

        for entry in entries:
            if collected >= quota:
                break

            records = _parse_entry(entry, feed_url)
            if not records:
                continue

            pre2020_count += 1
            batch = []
            for rec in records:
                if collected >= quota:
                    break
                if dedup.is_duplicate(rec["text"]):
                    continue
                rec["text_hash"] = dedup.register(rec["text"])
                batch.append(rec)
                collected += 1

            if batch:
                writer.write_batch(batch)
                if config.PER_SOURCE_CSV:
                    writer.write_source_csv(batch, "medium")

        log.info(
            f"[Medium] {feed_url.split('feed/')[-1]} — "
            f"{pre2020_count} pre-2020 articles, total={collected}"
        )
        time.sleep(2)

    log.info(f"[Medium] Finished — collected {collected}")
    return collected
