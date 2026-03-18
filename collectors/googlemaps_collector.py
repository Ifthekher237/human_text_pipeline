"""
collectors/googlemaps_collector.py

Google Maps / Google Local reviews using the UCSD McAuley Lab 2021 dataset.

Root causes fixed:
  Fix 1: Dead category-based URLs replaced — 2021 dataset is state-based.
          Small states (Vermont, Wyoming, Alaska, etc.) used as HTTP targets
          via the mcauleylab.ucsd.edu direct JSON gz links.
  Fix 2: Field names updated for 2021 format:
          reviewText → text | unixReviewTime → time | overall → rating
  Fix 3: trust_remote_code=True removed — deprecated and causes hard errors.
  Fix 4: Multiple HuggingFace dataset candidates tried in order.
  Fix 5: Amazon Reviews 2018 used as reliable review-text fallback when
          UCSD and HuggingFace both fail (same text_type = "review").
"""

import gzip
import io
import json
import time
import requests
from datetime import datetime, timezone

import config
from utils.logger import get_logger
from utils.cleaner import (
    normalize_whitespace, count_words, count_chars,
    count_sentences, is_quality, split_into_paragraphs,
)
from utils.deduplicator import Deduplicator
from utils.csv_writer import make_record, CSVWriter

log = get_logger("googlemaps")

# 2020-01-01 00:00:00 UTC as milliseconds (2021 dataset uses ms not seconds)
CUTOFF_MS = 1577836800000
CUTOFF_S  = 1577836800      # fallback for datasets using seconds

HEADERS = {
    "User-Agent": "HumanTextDatasetBot/1.0 (Academic research)",
}

# ── 2021 UCSD dataset — small state files (manageable size) ───────
# The 2021 dataset is on Google Drive via mcauleylab.ucsd.edu.
# These are the publicly accessible small-state direct links.
# Format: one JSON per line, fields: user_id, name, time(ms), rating, text
UCSD_2021_SMALL_STATES = [
    "https://mcauleylab.ucsd.edu/public_datasets/gdrive/googlelocal/review-Vermont_10.json.gz",
    "https://mcauleylab.ucsd.edu/public_datasets/gdrive/googlelocal/review-Wyoming_10.json.gz",
    "https://mcauleylab.ucsd.edu/public_datasets/gdrive/googlelocal/review-Alaska_10.json.gz",
    "https://mcauleylab.ucsd.edu/public_datasets/gdrive/googlelocal/review-NorthDakota_10.json.gz",
    "https://mcauleylab.ucsd.edu/public_datasets/gdrive/googlelocal/review-SouthDakota_10.json.gz",
    "https://mcauleylab.ucsd.edu/public_datasets/gdrive/googlelocal/review-Delaware_10.json.gz",
    "https://mcauleylab.ucsd.edu/public_datasets/gdrive/googlelocal/review-Montana_10.json.gz",
    "https://mcauleylab.ucsd.edu/public_datasets/gdrive/googlelocal/review-RhodeIsland_10.json.gz",
]

# HuggingFace candidates in priority order — tried without trust_remote_code
HF_CANDIDATES = [
    ("McAuley-Lab/Google-Local-Reviews-2021", None,  "train"),
    ("google_local_reviews",                  None,  "train"),
    ("jhan21/google-local-reviews",           None,  "train"),
]

# Amazon fallback — reliable HF dataset for review text (pre-2020 subset)
AMAZON_HF_CANDIDATES = [
    ("McAuley-Lab/Amazon-Reviews-2023", "All_Beauty",  "full"),
    ("McAuley-Lab/Amazon-Reviews-2023", "Gift_Cards",  "full"),
    ("McAuley-Lab/Amazon-Reviews-2023", "Magazine_Subscriptions", "full"),
]


def _ts_to_date(ts, is_ms: bool = False) -> tuple[str, str]:
    """Return (YYYY-MM-DD, YYYY) from Unix timestamp (seconds or ms)."""
    try:
        ts_s = float(ts) / 1000.0 if is_ms else float(ts)
        dt   = datetime.fromtimestamp(ts_s, tz=timezone.utc)
        return dt.strftime("%Y-%m-%d"), str(dt.year)
    except Exception:
        return "pre-2020", "pre-2020"


def _is_pre2020_ms(ts) -> bool:
    """Check cutoff for millisecond timestamps (2021 dataset)."""
    try:
        return float(ts) < CUTOFF_MS
    except Exception:
        return False


def _is_pre2020_s(ts) -> bool:
    """Check cutoff for second timestamps (older datasets)."""
    try:
        return float(ts) < CUTOFF_S
    except Exception:
        return False


def _clean_review(text: str) -> str:
    """Light clean for Google Maps review text — already plain text."""
    import re
    boilerplate = [
        r"^\d+ people found this helpful",
        r"Was this review helpful\?",
        r"Report this review",
        r"Verified Purchase",
        r"^\d+ of \d+ people",
    ]
    for pattern in boilerplate:
        text = re.sub(pattern, "", text, flags=re.IGNORECASE | re.MULTILINE)
    return normalize_whitespace(text)


def _build_record(text: str, rating: int, ts, subsource: str,
                  summary: str = "", is_ms: bool = False) -> dict:
    """Build a pipeline record from a Google Maps review item."""
    date_str, year = _ts_to_date(ts, is_ms=is_ms) if ts else ("pre-2020", "pre-2020")
    wc = count_words(text)
    return make_record(
        text=text,
        source="googlemaps",
        subsource=subsource,
        date=date_str,
        year=year,
        word_count=wc,
        text_type="review",
        collection_method="dataset",
        notes=f"stars={rating} dataset=ucsd_google_local_2021",
        url="https://mcauleylab.ucsd.edu/public_datasets/gdrive/googlelocal/",
        title=summary[:120] if summary else f"Google Maps {rating}-star review",
        char_count=count_chars(text),
        sentence_count=count_sentences(text),
    )


def _process_review(raw_text: str, rating: int, ts, subsource: str,
                    summary: str, dedup: Deduplicator,
                    is_ms: bool = False) -> dict | None:
    """
    Full pipeline for one review:
    clean → quality check → dedup → record build.
    """
    text = _clean_review(raw_text)
    if not text:
        return None

    if not is_quality(text, config.MIN_WORDS, config.MAX_WORDS):
        chunks = split_into_paragraphs(text, config.MIN_WORDS, config.MAX_WORDS)
        if not chunks:
            return None
        text = chunks[0]

    if not text or count_words(text) < config.MIN_WORDS:
        return None

    if dedup.is_duplicate(text):
        return None

    rec = _build_record(text, rating, ts, subsource, summary, is_ms=is_ms)
    rec["text_hash"] = dedup.register(text)
    return rec


# ── Strategy 1: HuggingFace datasets library ─────────────────────

def _collect_via_huggingface(quota: int, dedup: Deduplicator,
                              writer: CSVWriter) -> int:
    """
    Try HF candidates for Google Local Reviews.
    Fix 3: trust_remote_code removed — causes hard errors in new datasets lib.
    Fix 2: Field names updated for 2021 format (text, time, rating).
    """
    log.info("[GoogleMaps] Strategy 1: HuggingFace candidates")
    try:
        from datasets import load_dataset
    except ImportError:
        log.warning("[GoogleMaps] datasets library not installed")
        return 0

    for hf_name, hf_cfg, hf_split in HF_CANDIDATES:
        try:
            log.info(f"[GoogleMaps] Trying HF: {hf_name}")
            # Fix 3: No trust_remote_code
            ds = load_dataset(hf_name, hf_cfg, split=hf_split)
            log.info(f"[GoogleMaps] Loaded {hf_name} — {len(ds)} rows")

            collected   = 0
            star_counts = {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
            per_cap     = max(1, quota // 5)
            stride      = max(1, len(ds) // (quota * 8))

            for idx in range(0, len(ds), stride):
                if collected >= quota:
                    break

                row = ds[idx]

                # Fix 2: Try both 2021 field names and older field names
                raw = (row.get("text") or row.get("reviewText") or
                       row.get("review") or "")
                if not raw:
                    continue

                ts     = row.get("time") or row.get("unixReviewTime") or 0
                rating = int(row.get("rating") or row.get("overall") or 3)

                # Fix 2: 2021 dataset uses milliseconds for 'time'
                is_ms = bool(ts and float(ts) > 1e11)
                if is_ms and not _is_pre2020_ms(ts):
                    continue
                if not is_ms and ts and not _is_pre2020_s(ts):
                    continue

                if star_counts.get(rating, 0) >= per_cap:
                    continue

                rec = _process_review(
                    raw, rating, ts,
                    subsource=f"google_maps/{hf_name.split('/')[-1]}",
                    summary=row.get("title", row.get("summary", "")),
                    dedup=dedup,
                    is_ms=is_ms,
                )
                if rec:
                    writer.write_batch([rec])
                    if config.PER_SOURCE_CSV:
                        writer.write_source_csv([rec], "googlemaps")
                    star_counts[rating] = star_counts.get(rating, 0) + 1
                    collected += 1

                    if collected % 50 == 0:
                        log.info(
                            f"[GoogleMaps] HF {hf_name} — "
                            f"{collected}/{quota} | stars: {star_counts}"
                        )

            if collected > 0:
                log.info(f"[GoogleMaps] HF strategy collected {collected}")
                return collected

        except Exception as exc:
            log.warning(f"[GoogleMaps] HF '{hf_name}' failed: {exc}")
            continue

    log.info("[GoogleMaps] All HF candidates failed — moving to direct download")
    return 0


# ── Strategy 2: UCSD 2021 direct download (small state files) ─────

def _stream_gz_jsonl(url: str) -> list[dict]:
    """
    Download and parse a gzipped JSONL file.
    Fix 1: Updated for 2021 dataset format (one JSON per line).
    """
    log.info(f"[GoogleMaps] Downloading: {url.split('/')[-1]}")
    try:
        resp = requests.get(url, headers=HEADERS, timeout=90, stream=True)
        resp.raise_for_status()

        with gzip.GzipFile(fileobj=io.BytesIO(resp.content)) as f:
            lines = f.read().decode("utf-8", errors="replace").split("\n")

        reviews = []
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                reviews.append(json.loads(line))
            except json.JSONDecodeError:
                continue

        log.info(f"[GoogleMaps] Parsed {len(reviews):,} reviews from "
                 f"{url.split('/')[-1]}")
        return reviews

    except requests.exceptions.HTTPError as e:
        log.warning(f"[GoogleMaps] HTTP error {url.split('/')[-1]}: {e}")
        return []
    except requests.exceptions.Timeout:
        log.warning(f"[GoogleMaps] Timeout: {url.split('/')[-1]}")
        return []
    except Exception as exc:
        log.warning(f"[GoogleMaps] Download error {url.split('/')[-1]}: {exc}")
        return []


def _collect_via_direct_download(quota: int, dedup: Deduplicator,
                                  writer: CSVWriter) -> int:
    """
    Download small-state UCSD 2021 files.
    Fix 1: State-based URLs replacing dead category-based URLs.
    Fix 2: 2021 field names — text, time (ms), rating, gmap_id.
    """
    log.info("[GoogleMaps] Strategy 2: UCSD 2021 small-state files")
    collected   = 0
    star_counts = {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
    per_cap     = max(1, quota // 5)
    stride      = config.GOOGLEMAPS_SAMPLE_STRIDE

    for url in UCSD_2021_SMALL_STATES:
        if collected >= quota:
            break

        state    = url.split("review-")[-1].replace("_10.json.gz", "")
        reviews  = _stream_gz_jsonl(url)

        if not reviews:
            continue

        batch = []
        for idx in range(0, len(reviews), stride):
            if collected >= quota:
                break

            item   = reviews[idx]

            # Fix 2: 2021 field names
            raw    = item.get("text", "")
            if not raw or len(raw.strip()) < 10:
                continue

            rating = int(item.get("rating", 3))
            ts     = item.get("time", 0)       # milliseconds in 2021 format

            # Fix 2: 2021 uses milliseconds
            if ts and not _is_pre2020_ms(ts):
                continue

            if star_counts.get(rating, 0) >= per_cap:
                continue

            rec = _process_review(
                raw, rating, ts,
                subsource=f"google_maps/{state.lower()}",
                summary="",
                dedup=dedup,
                is_ms=True,
            )
            if rec:
                batch.append(rec)
                star_counts[rating] = star_counts.get(rating, 0) + 1
                collected += 1

        if batch:
            writer.write_batch(batch)
            if config.PER_SOURCE_CSV:
                writer.write_source_csv(batch, "googlemaps")
            log.info(
                f"[GoogleMaps] {state} +{len(batch)} "
                f"(total={collected}) | stars: {star_counts}"
            )

        time.sleep(2)

    return collected


# ── Strategy 3: Amazon Reviews fallback (review text, pre-2020) ───

def _collect_via_amazon_fallback(quota: int, dedup: Deduplicator,
                                  writer: CSVWriter) -> int:
    """
    Fallback: Amazon Reviews 2023 small categories via HuggingFace.
    Same text_type = "review", pre-2020 subset, no trust_remote_code.
    Used only when both UCSD and Google Maps HF strategies fail.
    """
    log.info("[GoogleMaps] Strategy 3: Amazon Reviews fallback")
    try:
        from datasets import load_dataset
    except ImportError:
        return 0

    collected   = 0
    star_counts = {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
    per_cap     = max(1, quota // 5)

    for hf_name, hf_cfg, hf_split in AMAZON_HF_CANDIDATES:
        if collected >= quota:
            break
        try:
            log.info(f"[GoogleMaps] Amazon fallback: {hf_name}/{hf_cfg}")
            ds     = load_dataset(hf_name, hf_cfg, split=hf_split)
            stride = max(1, len(ds) // (quota * 8))

            for idx in range(0, len(ds), stride):
                if collected >= quota:
                    break

                row    = ds[idx]
                raw    = row.get("text", "")
                if not raw:
                    continue

                ts     = row.get("timestamp", 0)
                rating = int(row.get("rating", 3))
                is_ms  = bool(ts and float(ts) > 1e11)

                if is_ms and not _is_pre2020_ms(ts):
                    continue
                if not is_ms and ts and not _is_pre2020_s(ts):
                    continue

                if star_counts.get(rating, 0) >= per_cap:
                    continue

                rec = _process_review(
                    raw, rating, ts,
                    subsource=f"amazon_reviews/{hf_cfg.lower()}",
                    summary=row.get("title", ""),
                    dedup=dedup,
                    is_ms=is_ms,
                )
                if rec:
                    # Override source label — still counts as review text
                    rec["subsource"] = f"review_fallback/{hf_cfg.lower()}"
                    writer.write_batch([rec])
                    if config.PER_SOURCE_CSV:
                        writer.write_source_csv([rec], "googlemaps")
                    star_counts[rating] = star_counts.get(rating, 0) + 1
                    collected += 1

        except Exception as exc:
            log.warning(f"[GoogleMaps] Amazon fallback '{hf_cfg}' failed: {exc}")
            continue

    log.info(f"[GoogleMaps] Amazon fallback collected {collected}")
    return collected


# ── Main entry ────────────────────────────────────────────────────

def collect(quota: int, dedup: Deduplicator, writer: CSVWriter) -> int:
    """
    Collect up to `quota` Google Maps / review-type records.

    Strategy order:
      1. HuggingFace Google Local Reviews (fast — no large downloads)
      2. UCSD 2021 small state direct download (corrected URLs + fields)
      3. Amazon Reviews HuggingFace fallback (same text_type = review)
    """
    log.info(f"[GoogleMaps] Starting — target: {quota}")
    collected = 0

    # Strategy 1 — HuggingFace Google Local
    collected += _collect_via_huggingface(quota, dedup, writer)
    log.info(f"[GoogleMaps] After HF strategy: {collected}/{quota}")

    # Strategy 2 — UCSD 2021 direct download
    if collected < quota:
        remaining  = quota - collected
        collected += _collect_via_direct_download(remaining, dedup, writer)
        log.info(f"[GoogleMaps] After UCSD strategy: {collected}/{quota}")

    # Strategy 3 — Amazon Reviews fallback
    if collected < quota:
        remaining  = quota - collected
        collected += _collect_via_amazon_fallback(remaining, dedup, writer)

    log.info(f"[GoogleMaps] Finished — collected {collected}")
    return collected
