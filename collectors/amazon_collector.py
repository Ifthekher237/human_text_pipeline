"""
collectors/amazon_collector.py

PRIMARY METHOD:  HTML file importer — you save Amazon review pages
                 from your browser and this module parses them.
SECONDARY METHOD: Direct HTTP scraping (fragile, likely blocked
                  without rotating proxies).

HOW TO USE THE IMPORTER (recommended):
  1. Open Amazon in your browser (logged in)
  2. Navigate to: https://www.amazon.com/product-reviews/{ASIN}?sortBy=recent
  3. Save the page as HTML (Ctrl+S → "Webpage, Complete")
  4. Place the saved .html files into: amazon_html_exports/
  5. Run the pipeline — this module will parse all files found there.
"""

import os
import re
import time
import random
import requests
from bs4 import BeautifulSoup
from datetime import datetime

import config
from utils.logger import get_logger
from utils.cleaner import (
    normalize_whitespace, count_words, count_chars,
    count_sentences, is_quality,
)
from utils.deduplicator import Deduplicator
from utils.csv_writer import make_record, CSVWriter

log = get_logger("amazon")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/109.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

# Amazon date formats to try (most common first)
_DATE_FORMATS = [
    ("%B %d, %Y", r"on ([A-Za-z]+ \d{1,2}, \d{4})"),   # "on January 5, 2019"
    ("%d %B %Y",  r"on (\d{1,2} [A-Za-z]+ \d{4})"),    # "on 5 January 2019"
]


def _parse_review_date(raw_date_str: str) -> tuple[str, str]:
    """
    Parse Amazon review date string. Returns (iso_date, year) or ("", "").
    Handles strings like "Reviewed in the United States on January 5, 2019".
    """
    for date_fmt, pattern in _DATE_FORMATS:
        m = re.search(pattern, raw_date_str)
        if m:
            try:
                dt = datetime.strptime(m.group(1), date_fmt)
                if dt < config.CUTOFF_DATE:
                    return dt.strftime("%Y-%m-%d"), str(dt.year)
                else:
                    return "POST_2020", str(dt.year)
            except ValueError:
                continue
    return "", ""


def _extract_reviews_from_soup(
    soup: BeautifulSoup, source_label: str
) -> list[dict]:
    """Parse review elements from a BeautifulSoup page object."""
    records = []

    review_elements = soup.select("div[data-hook='review']")
    if not review_elements:
        # Fallback selector for slightly different page layouts
        review_elements = soup.select("div.review")

    for rev in review_elements:
        # Review body text
        body_el = (
            rev.select_one("span[data-hook='review-body'] span")
            or rev.select_one("div.reviewText span")
        )
        if not body_el:
            continue
        text = normalize_whitespace(body_el.get_text(separator=" "))

        if not is_quality(text, config.MIN_WORDS, config.MAX_WORDS):
            continue

        # Date
        date_el = rev.select_one("span[data-hook='review-date']")
        raw_date = date_el.get_text(strip=True) if date_el else ""
        iso_date, year = _parse_review_date(raw_date)

        if iso_date == "POST_2020":
            continue    # Skip post-2020 reviews
        if not iso_date and config.STRICT_DATE_MODE:
            continue

        # Title and rating
        title_el  = rev.select_one("a[data-hook='review-title'] span:not([class])")
        rating_el = rev.select_one("i[data-hook='review-star-rating'] span")
        title  = title_el.get_text(strip=True)  if title_el  else ""
        rating = rating_el.get_text(strip=True) if rating_el else ""

        wc = count_words(text)
        records.append(make_record(
            text=text,
            source="amazon",
            subsource=source_label,
            date=iso_date,
            year=year,
            word_count=wc,
            text_type="review",
            collection_method="browser_export",
            notes=f"rating={rating}",
            url="",
            title=title,
            char_count=count_chars(text),
            sentence_count=count_sentences(text),
        ))

    return records


# ── PRIMARY: Browser HTML Import ─────────────────────────────────

def _collect_from_html_files(quota: int, dedup: Deduplicator) -> list[dict]:
    """
    Parse all .html files placed in AMAZON_HTML_IMPORT_DIR.
    This is the reliable, recommended method.
    """
    import_dir = config.AMAZON_HTML_IMPORT_DIR
    if not os.path.exists(import_dir):
        os.makedirs(import_dir, exist_ok=True)
        log.warning(
            f"[Amazon] Import dir '{import_dir}' is empty. "
            "Save Amazon review pages from your browser and place them here."
        )
        return []

    html_files = [f for f in os.listdir(import_dir) if f.endswith(".html")]
    if not html_files:
        log.warning(f"[Amazon] No .html files found in '{import_dir}'.")
        return []

    log.info(f"[Amazon] Found {len(html_files)} HTML file(s) to import.")
    all_records = []

    for filename in html_files:
        path  = os.path.join(import_dir, filename)
        label = os.path.splitext(filename)[0]   # Use filename as subsource

        with open(path, encoding="utf-8", errors="replace") as f:
            soup = BeautifulSoup(f.read(), "lxml")

        recs = _extract_reviews_from_soup(soup, source_label=label)
        for rec in recs:
            if len(all_records) >= quota:
                break
            if dedup.is_duplicate(rec["text"]):
                continue
            rec["text_hash"] = dedup.register(rec["text"])
            all_records.append(rec)

        log.info(f"[Amazon] '{filename}' → {len(recs)} reviews parsed")
        if len(all_records) >= quota:
            break

    return all_records


# ── SECONDARY: Direct HTTP Scraping (Fragile) ─────────────────────

def _collect_via_scraping(quota: int, dedup: Deduplicator) -> list[dict]:
    """
    Attempt direct HTTP scraping of Amazon review pages.
    WARNING: This will likely be blocked without proxy rotation.
    Use only as a fallback when HTML import files are unavailable.
    """
    all_records = []
    for asin in config.AMAZON_ASINS:
        if len(all_records) >= quota:
            break

        for page_num in range(1, 6):
            url = (
                f"https://www.amazon.com/product-reviews/{asin}"
                f"?pageNumber={page_num}&sortBy=recent"
            )
            try:
                resp = requests.get(url, headers=HEADERS, timeout=20)
                if resp.status_code != 200:
                    log.warning(f"[Amazon] Scrape blocked: {resp.status_code} for ASIN {asin}")
                    break

                soup = BeautifulSoup(resp.text, "lxml")
                recs = _extract_reviews_from_soup(soup, source_label=f"amazon_asin_{asin}")

                for rec in recs:
                    if len(all_records) >= quota:
                        break
                    rec["collection_method"] = "scraping"
                    if dedup.is_duplicate(rec["text"]):
                        continue
                    rec["text_hash"] = dedup.register(rec["text"])
                    all_records.append(rec)

                log.info(f"[Amazon] ASIN={asin} page={page_num} parsed {len(recs)}")
                time.sleep(random.uniform(5, 10))

            except Exception as exc:
                log.warning(f"[Amazon] Request error ASIN={asin} page={page_num}: {exc}")
                break

    return all_records


# ── Main Collect ──────────────────────────────────────────────────

def collect(quota: int, dedup: Deduplicator, writer: CSVWriter) -> int:
    """
    Collect up to `quota` Amazon review records.
    Tries HTML import first; falls back to direct scraping if enabled.
    """
    log.info(f"[Amazon] Starting — target: {quota}")
    all_records = []

    # Primary: HTML file import
    all_records = _collect_from_html_files(quota, dedup)

    # Secondary: direct scraping (if enabled and still below quota)
    remaining = quota - len(all_records)
    if remaining > 0 and config.AMAZON_SCRAPE_ENABLED:
        log.info(f"[Amazon] HTML import gave {len(all_records)}. Trying direct scraping for {remaining} more.")
        scraped = _collect_via_scraping(remaining, dedup)
        all_records.extend(scraped)

    if all_records:
        writer.write_batch(all_records)
        if config.PER_SOURCE_CSV:
            writer.write_source_csv(all_records, "amazon")

    log.info(f"[Amazon] Finished — collected {len(all_records)}")
    return len(all_records)
