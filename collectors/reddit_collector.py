"""
collectors/reddit_collector.py  (NO-API version)

Uses Reddit's public .json endpoints — no API key, no OAuth, no PRAW.
Simply appends .json to subreddit URLs to get structured post/comment data.

Rate limit: ~1 request per 2 seconds with a proper User-Agent.
Reddit does not block this for read-only research use.
"""

import time
import random
import requests
from datetime import datetime, timezone

import config
from utils.logger import get_logger
from utils.cleaner import (
    normalize_whitespace, count_words, count_chars,
    count_sentences, is_quality,
)
from utils.deduplicator import Deduplicator
from utils.csv_writer import make_record, CSVWriter

log = get_logger("reddit")

CUTOFF_TS = config.CUTOFF_TS

# Reddit requires a descriptive User-Agent — use your username here
HEADERS = {
    "User-Agent": "HumanTextDataset/1.0 (academic research; by Proud_Commission_732)"
}

BASE_URL = "https://www.reddit.com"


# ── Helpers ───────────────────────────────────────────────────────

def _ts_to_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def _get(url: str, params: dict = None, retries: int = 3) -> dict | None:
    """GET with retry and rate-limit backoff."""
    for attempt in range(retries):
        try:
            resp = requests.get(url, headers=HEADERS, params=params, timeout=20)
            if resp.status_code == 429:
                wait = 30 + attempt * 30
                log.warning(f"[Reddit] Rate limited — waiting {wait}s...")
                time.sleep(wait)
                continue
            if resp.status_code == 200:
                return resp.json()
            log.warning(f"[Reddit] HTTP {resp.status_code} for {url}")
            return None
        except Exception as exc:
            log.warning(f"[Reddit] Request error (attempt {attempt+1}): {exc}")
            time.sleep(5 * (attempt + 1))
    return None


# ── Post + Comment Parsers ────────────────────────────────────────

def _parse_post(post_data: dict, sub_name: str) -> dict | None:
    """Extract a self-post record if it passes quality and date filters."""
    if not post_data.get("is_self"):
        return None

    raw_text = post_data.get("selftext", "")
    if raw_text in ("", "[deleted]", "[removed]") or not raw_text:
        return None

    created_utc = post_data.get("created_utc", 0)
    if created_utc >= CUTOFF_TS:
        return None     # Post-2020 — skip

    text = normalize_whitespace(raw_text)
    if not is_quality(text, config.MIN_WORDS, config.MAX_WORDS):
        return None

    date_str = _ts_to_iso(created_utc)
    year     = date_str[:4]
    wc       = count_words(text)

    return make_record(
        text=text,
        source="reddit",
        subsource=f"r/{sub_name}",
        date=date_str,
        year=year,
        word_count=wc,
        text_type="casual",
        collection_method="scraping",
        notes=f"type=post score={post_data.get('score', 0)}",
        url=f"{BASE_URL}{post_data.get('permalink', '')}",
        title=post_data.get("title", ""),
        char_count=count_chars(text),
        sentence_count=count_sentences(text),
    )


def _parse_comment(comment_data: dict, sub_name: str, post_title: str) -> dict | None:
    """Extract a comment record if it passes quality and date filters."""
    body = comment_data.get("body", "")
    if body in ("", "[deleted]", "[removed]") or not body:
        return None

    created_utc = comment_data.get("created_utc", 0)
    if created_utc >= CUTOFF_TS:
        return None

    text = normalize_whitespace(body)
    if not is_quality(text, config.MIN_WORDS, config.MAX_WORDS):
        return None

    date_str = _ts_to_iso(created_utc)
    year     = date_str[:4]
    wc       = count_words(text)

    return make_record(
        text=text,
        source="reddit",
        subsource=f"r/{sub_name}",
        date=date_str,
        year=year,
        word_count=wc,
        text_type="casual",
        collection_method="scraping",
        notes=f"type=comment score={comment_data.get('score', 0)}",
        url=f"{BASE_URL}/r/{sub_name}/comments/{comment_data.get('link_id','')[3:]}/",
        title=post_title,
        char_count=count_chars(text),
        sentence_count=count_sentences(text),
    )


# ── Subreddit Fetchers ────────────────────────────────────────────

def _fetch_top_posts(sub_name: str) -> list[dict]:
    """
    Fetch top-all-time posts from a subreddit using the public .json API.
    Paginates using Reddit's 'after' token.
    Returns a flat list of post data dicts.
    """
    posts = []
    after = None
    pages = 0
    max_pages = 10  # 10 × 100 = up to 1000 posts per subreddit

    while pages < max_pages:
        url    = f"{BASE_URL}/r/{sub_name}/top.json"
        params = {"limit": 100, "t": "all"}
        if after:
            params["after"] = after

        data = _get(url, params=params)
        if not data:
            break

        children = data.get("data", {}).get("children", [])
        if not children:
            break

        for child in children:
            posts.append(child.get("data", {}))

        after = data.get("data", {}).get("after")
        if not after:
            break

        pages += 1
        time.sleep(2)   # Polite rate limiting — 1 req / 2s

    return posts


def _fetch_post_comments(permalink: str, sub_name: str) -> list[dict]:
    """
    Fetch top-level comments for a single post using the .json API.
    Returns a list of comment data dicts.
    """
    url  = f"{BASE_URL}{permalink}.json"
    data = _get(url)
    if not data or not isinstance(data, list) or len(data) < 2:
        return []

    comments = []
    comment_listing = data[1].get("data", {}).get("children", [])
    for child in comment_listing:
        if child.get("kind") != "t1":
            continue
        comments.append(child.get("data", {}))

    return comments


# ── Main Collector ────────────────────────────────────────────────

def collect(quota: int, dedup: Deduplicator, writer: CSVWriter) -> int:
    """
    Collect up to `quota` pre-2020 Reddit entries.
    No API key required — uses public .json endpoints only.
    """
    log.info(f"[Reddit] Starting (no-API mode) — target: {quota}")
    collected = 0

    for sub_name, sub_limit in config.REDDIT_SUBREDDITS:
        if collected >= quota:
            break

        sub_collected = 0
        log.info(f"[Reddit] Fetching r/{sub_name} top posts...")

        posts = _fetch_top_posts(sub_name)
        log.info(f"[Reddit] r/{sub_name} → {len(posts)} posts fetched")

        for post_data in posts:
            if sub_collected >= sub_limit or collected >= quota:
                break

            batch = []

            # 1. Try the post body itself
            post_rec = _parse_post(post_data, sub_name)
            if post_rec and not dedup.is_duplicate(post_rec["text"]):
                post_rec["text_hash"] = dedup.register(post_rec["text"])
                batch.append(post_rec)
                sub_collected += 1
                collected += 1

            # 2. Fetch and try top comments from this post
            if sub_collected < sub_limit and collected < quota:
                permalink = post_data.get("permalink", "")
                if permalink:
                    comments = _fetch_post_comments(permalink, sub_name)
                    post_title = post_data.get("title", "")

                    for comment_data in comments[:6]:   # Max 6 comments per post
                        if sub_collected >= sub_limit or collected >= quota:
                            break
                        c_rec = _parse_comment(comment_data, sub_name, post_title)
                        if c_rec and not dedup.is_duplicate(c_rec["text"]):
                            c_rec["text_hash"] = dedup.register(c_rec["text"])
                            batch.append(c_rec)
                            sub_collected += 1
                            collected += 1

                    time.sleep(2)   # Extra pause after fetching comments

            if batch:
                writer.write_batch(batch)
                if config.PER_SOURCE_CSV:
                    writer.write_source_csv(batch, "reddit")

        log.info(f"[Reddit] r/{sub_name} collected {sub_collected} (overall {collected})")

    log.info(f"[Reddit] Finished — collected {collected}")
    return collected
