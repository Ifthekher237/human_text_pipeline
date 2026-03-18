"""
collectors/stackexchange_collector.py

Collects pre-2020 answers from multiple Stack Exchange sites using
the official API (api.stackexchange.com/2.3). No key required;
optional key for higher quota.
"""

import time
import re
import requests

import config
from utils.logger import get_logger
from utils.cleaner import clean, count_words, count_chars, count_sentences, is_quality
from utils.deduplicator import Deduplicator
from utils.csv_writer import make_record, CSVWriter

log = get_logger("stackexchange")

API_BASE   = config.SE_API_BASE
CUTOFF_TS  = config.CUTOFF_TS


def _strip_code_blocks(html: str) -> str:
    """Remove <pre> and <code> blocks before cleaning HTML."""
    html = re.sub(r"<pre[^>]*>.*?</pre>", " ", html, flags=re.DOTALL)
    html = re.sub(r"<code[^>]*>.*?</code>", " ", html, flags=re.DOTALL)
    return html


def _fetch_answers(site: str, page: int) -> tuple[list[dict], bool]:
    """
    Fetch one page of highly-voted answers from a SE site, all before CUTOFF.
    Returns (items, has_more).
    """
    params = {
        "order":    "desc",
        "sort":     "votes",
        "site":     site,
        "page":     page,
        "pagesize": config.SE_PAGE_SIZE,
        "todate":   CUTOFF_TS,
        "filter":   "withbody",
    }
    if config.SE_API_KEY:
        params["key"] = config.SE_API_KEY

    try:
        r = requests.get(f"{API_BASE}/answers", params=params, timeout=20)
        r.raise_for_status()
        data = r.json()
        return data.get("items", []), data.get("has_more", False)
    except Exception as exc:
        log.warning(f"SE fetch error site={site} page={page}: {exc}")
        return [], False


def _parse_answer(item: dict, site: str) -> dict | None:
    """Convert a SE answer item to a pipeline record."""
    body = item.get("body", "")
    if config.SE_REMOVE_CODE_BLOCKS:
        body = _strip_code_blocks(body)

    text = clean(body, remove_code=True, remove_links=True)
    if not is_quality(text, config.MIN_WORDS, config.MAX_WORDS):
        return None

    created   = item.get("creation_date", 0)
    date_str  = _ts_to_iso(created)
    year      = date_str[:4] if date_str else ""
    author    = item.get("owner", {}).get("display_name", "")
    link      = item.get("link", "")
    score     = item.get("score", 0)

    wc = count_words(text)
    return make_record(
        text=text,
        source="stackexchange",
        subsource=site,
        date=date_str,
        year=year,
        word_count=wc,
        text_type="technical",
        collection_method="api",
        notes=f"score={score}",
        url=link,
        title="",
        char_count=count_chars(text),
        sentence_count=count_sentences(text),
    )


def _ts_to_iso(ts: int) -> str:
    from datetime import datetime, timezone
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def collect(quota: int, dedup: Deduplicator, writer: CSVWriter) -> int:
    """Collect up to `quota` SE answers across all configured sites."""
    log.info(f"[StackExchange] Starting — target: {quota}")
    collected = 0

    for site, site_limit in config.SE_SITES:
        if collected >= quota:
            break

        site_collected = 0
        page = 1
        while site_collected < site_limit and collected < quota:
            items, has_more = _fetch_answers(site, page)
            if not items:
                break

            batch = []
            for item in items:
                if site_collected >= site_limit or collected >= quota:
                    break
                rec = _parse_answer(item, site)
                if rec is None:
                    continue
                if dedup.is_duplicate(rec["text"]):
                    continue
                rec["text_hash"] = dedup.register(rec["text"])
                batch.append(rec)
                collected += 1
                site_collected += 1

            if batch:
                writer.write_batch(batch)
                if config.PER_SOURCE_CSV:
                    writer.write_source_csv(batch, "stackexchange")
                log.info(
                    f"[StackExchange] site={site} page={page} "
                    f"+{len(batch)} (site_total={site_collected}, overall={collected})"
                )

            if not has_more:
                break
            page += 1
            time.sleep(1.0)   # API recommends ≥1s between requests

    log.info(f"[StackExchange] Finished — collected {collected}")
    return collected
