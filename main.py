"""
main.py — Pipeline orchestrator.

Workflow:
  1. Load existing CSV → build per-source counts & deduplicator state
  2. For each enabled source: compute remaining quota → run collector
  3. Print final summary

Resume: Running again simply continues where the last run ended.
        Per-source quotas are checked against what is already in the CSV.
"""

import os
import sys
import time
from collections import defaultdict

import config
from utils.logger import get_logger
from utils.deduplicator import Deduplicator
from utils.csv_writer import CSVWriter, load_existing

log = get_logger("main")


def print_banner() -> None:
    log.info("=" * 65)
    log.info("  HUMAN TEXT DATASET COLLECTION PIPELINE")
    log.info(f"  Target: {sum(s['quota'] for s in config.SOURCES.values() if s['enabled'])} records")
    log.info(f"  Output: {config.MAIN_CSV}")
    log.info("=" * 65)


def load_state() -> tuple[Deduplicator, dict[str, int]]:
    """
    Load existing records from CSV.
    Returns (deduplicator pre-loaded with existing texts, per-source counts).
    """
    dedup = Deduplicator()
    existing_rows, existing_counts = load_existing(config.MAIN_CSV)

    if existing_rows:
        dedup.load_existing([r.get("text", "") for r in existing_rows])
        log.info(
            f"Resuming: found {len(existing_rows)} existing records "
            f"({dedup.size} unique texts loaded into deduplicator)"
        )
        for src, cnt in existing_counts.items():
            log.info(f"  Already collected: {src} → {cnt}")
    else:
        log.info("Starting fresh — no existing CSV found.")

    return dedup, dict(existing_counts)


def remaining_quota(source: str, existing_counts: dict[str, int]) -> int:
    """How many more records are needed for this source."""
    target = config.SOURCES[source]["quota"]
    already = existing_counts.get(source, 0)
    return max(0, target - already)


def run_pipeline() -> None:
    print_banner()
    os.makedirs(config.OUTPUT_DIR, exist_ok=True)

    dedup, existing_counts = load_state()
    writer = CSVWriter(config.MAIN_CSV)
    start_time = time.time()

    # Track newly collected per source during this run
    run_counts: dict[str, int] = defaultdict(int)
    skipped_sources = []

    # ── Source execution order ────────────────────────────────────
    source_runners = [
        ("hackernews",    _run_hackernews),
        ("stackexchange", _run_stackexchange),
        ("gutenberg",     _run_gutenberg),
        ("wikipedia",     _run_wikipedia),
        ("wayback",       _run_wayback),
        ("reddit",        _run_reddit),
        ("amazon",        _run_amazon),
    ]

    for source_name, runner_fn in source_runners:
        cfg = config.SOURCES.get(source_name, {})
        if not cfg.get("enabled", False):
            log.info(f"[{source_name}] DISABLED — skipping.")
            skipped_sources.append(source_name)
            continue

        quota = remaining_quota(source_name, existing_counts)
        if quota <= 0:
            log.info(f"[{source_name}] Quota already met ({cfg['quota']} records). Skipping.")
            continue

        log.info(f"\n{'─'*55}")
        log.info(f"Running: {source_name.upper()} | Need: {quota} more records")
        log.info(f"{'─'*55}")

        try:
            n = runner_fn(quota, dedup, writer)
            run_counts[source_name] = n
        except Exception as exc:
            log.error(f"[{source_name}] FATAL ERROR: {exc}", exc_info=True)
            run_counts[source_name] = 0

    # ── Final summary ─────────────────────────────────────────────
    elapsed = time.time() - start_time
    _print_summary(existing_counts, run_counts, skipped_sources, elapsed)


def _print_summary(
    existing: dict[str, int],
    this_run: dict[str, int],
    skipped: list[str],
    elapsed: float,
) -> None:
    _, all_counts = load_existing(config.MAIN_CSV)
    total = sum(all_counts.values())

    log.info("\n" + "=" * 65)
    log.info("  PIPELINE COMPLETE — SUMMARY")
    log.info("=" * 65)
    log.info(f"  Total records in dataset : {total}")
    log.info(f"  Collected this run       : {sum(this_run.values())}")
    log.info(f"  Run duration             : {elapsed:.1f}s")
    log.info("")
    log.info(f"  {'Source':<20} {'Target':>8} {'Total':>8} {'This Run':>10}")
    log.info(f"  {'─'*50}")
    for src, src_cfg in config.SOURCES.items():
        target   = src_cfg["quota"]
        total_n  = all_counts.get(src, 0)
        run_n    = this_run.get(src, 0)
        status   = "✓" if total_n >= target else f"({target - total_n} remaining)"
        log.info(f"  {src:<20} {target:>8} {total_n:>8} {run_n:>10}  {status}")

    if skipped:
        log.info(f"\n  Skipped (disabled): {', '.join(skipped)}")

    # Average word count
    rows, _ = load_existing(config.MAIN_CSV)
    if rows:
        wcs = [int(r.get("word_count", 0)) for r in rows if r.get("word_count", "").isdigit()]
        if wcs:
            log.info(f"\n  Average word count : {sum(wcs) // len(wcs)}")
            log.info(f"  Min word count     : {min(wcs)}")
            log.info(f"  Max word count     : {max(wcs)}")

    log.info(f"\n  Output file: {config.MAIN_CSV}")
    log.info("=" * 65)


# ── Individual runner functions ───────────────────────────────────
# These exist as thin wrappers so the source order table stays clean.

def _run_hackernews(quota, dedup, writer):
    from collectors.hackernews_collector import collect
    return collect(quota, dedup, writer)

def _run_stackexchange(quota, dedup, writer):
    from collectors.stackexchange_collector import collect
    return collect(quota, dedup, writer)

def _run_gutenberg(quota, dedup, writer):
    from collectors.gutenberg_collector import collect
    return collect(quota, dedup, writer)

def _run_wikipedia(quota, dedup, writer):
    from collectors.wikipedia_collector import collect
    return collect(quota, dedup, writer)

def _run_wayback(quota, dedup, writer):
    from collectors.wayback_collector import collect
    return collect(quota, dedup, writer)

def _run_reddit(quota, dedup, writer):
    from collectors.reddit_collector import collect
    return collect(quota, dedup, writer)

def _run_amazon(quota, dedup, writer):
    from collectors.amazon_collector import collect
    return collect(quota, dedup, writer)


if __name__ == "__main__":
    run_pipeline()
