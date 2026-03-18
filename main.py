"""
main.py — Human Text Dataset Pipeline
Orchestrates all collectors, tracks progress, and writes the final CSV.

Sources:
  hackernews   → HN Algolia API (no key)
  gutenberg    → Direct .txt download
  wikipedia    → MediaWiki extracts API
  devto        → Dev.to public API (no key)
  medium       → RSS feeds via feedparser
  huggingface  → HuggingFace datasets library
  yelp         → HuggingFace yelp_review_full dataset
"""

import os
import sys
import csv
import time
import logging
from collections import defaultdict
from datetime import datetime

import config
from utils.logger   import get_logger, setup_logging
from utils.deduplicator import Deduplicator
from utils.csv_writer   import CSVWriter

# ── Collector imports ─────────────────────────────────────────────
from collectors.hackernews_collector   import collect as collect_hackernews
from collectors.gutenberg_collector    import collect as collect_gutenberg
from collectors.wikipedia_collector    import collect as collect_wikipedia
from collectors.devto_collector        import collect as collect_devto
from collectors.medium_collector       import collect as collect_medium
from collectors.googlemaps_collector   import collect as collect_googlemaps
from collectors.yelp_collector         import collect as collect_yelp

log = get_logger("main")

# ── Collector map — order determines run sequence ─────────────────
# Update COLLECTOR_MAP:
COLLECTOR_MAP = {
    "hackernews":  collect_hackernews,
    "gutenberg":   collect_gutenberg,
    "wikipedia":   collect_wikipedia,
    "devto":       collect_devto,
    "medium":      collect_medium,
    "googlemaps":  collect_googlemaps,
    "yelp":        collect_yelp,
}


# ── Helpers ───────────────────────────────────────────────────────

def load_existing(csv_path: str) -> tuple[list[dict], dict[str, int]]:
    """
    Read the existing combined CSV (if any) and return:
      - rows: list of all row dicts
      - counts: {source_name: record_count}
    Returns ([], {}) if file does not exist.
    """
    if not os.path.exists(csv_path):
        return [], {}

    rows   = []
    counts = defaultdict(int)
    try:
        with open(csv_path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                rows.append(row)
                counts[row.get("source", "unknown")] += 1
    except Exception as exc:
        log.warning(f"Could not read existing CSV: {exc}")
        return [], {}

    return rows, dict(counts)


def ensure_output_dir() -> None:
    """Create the output directory if it does not exist."""
    os.makedirs(config.OUTPUT_DIR, exist_ok=True)


# ── Summary printer ───────────────────────────────────────────────

def _print_summary(
    existing_counts: dict[str, int],
    this_run_counts: dict[str, int],
    skipped:         list[str],
    elapsed:         float,
) -> None:
    """Print a formatted run summary to the log."""
    _, all_counts = load_existing(config.MAIN_CSV)
    grand_total   = sum(all_counts.values())

    log.info("\n" + "=" * 65)
    log.info("  PIPELINE COMPLETE — SUMMARY")
    log.info("=" * 65)
    log.info(f"  Total records in dataset : {grand_total}")
    log.info(f"  Collected this run       : {sum(this_run_counts.values())}")
    log.info(f"  Run duration             : {elapsed:.1f}s  "
             f"({elapsed/60:.1f} min)")
    log.info("")
    log.info(f"  {'Source':<16} {'Target':>8} {'Total':>8} {'This Run':>10}  Status")
    log.info(f"  {'─' * 58}")

    for src, src_cfg in config.SOURCES.items():
        if not src_cfg.get("enabled", True):
            continue
        target  = src_cfg["quota"]
        total_n = all_counts.get(src, 0)
        run_n   = this_run_counts.get(src, 0)
        if total_n >= target:
            status = "✓"
        else:
            remaining = target - total_n
            status    = f"({remaining} remaining)"
        log.info(
            f"  {src:<16} {target:>8} {total_n:>8} {run_n:>10}  {status}"
        )

    if skipped:
        log.info(f"\n  Skipped (disabled) : {', '.join(skipped)}")

    # Word count stats
    rows, _ = load_existing(config.MAIN_CSV)
    if rows:
        wcs = [
            int(r["word_count"])
            for r in rows
            if r.get("word_count", "").lstrip("-").isdigit()
        ]
        if wcs:
            log.info(f"\n  Avg word count : {sum(wcs) // len(wcs)}")
            log.info(f"  Min word count : {min(wcs)}")
            log.info(f"  Max word count : {max(wcs)}")

    # text_type breakdown
    type_counts: dict[str, int] = defaultdict(int)
    for r in rows:
        type_counts[r.get("text_type", "unknown")] += 1
    if type_counts:
        log.info(f"\n  Text type distribution:")
        for tt, cnt in sorted(type_counts.items(), key=lambda x: -x[1]):
            pct = cnt / grand_total * 100 if grand_total else 0
            log.info(f"    {tt:<18} {cnt:>6}  ({pct:.1f}%)")

    # Per-source CSV file listing
    if config.PER_SOURCE_CSV:
        log.info("\n  📁 Per-source CSV files:")
        for src in config.SOURCES:
            path = os.path.join(config.OUTPUT_DIR, f"{src}.csv")
            if os.path.exists(path):
                with open(path, newline="", encoding="utf-8") as f:
                    count = sum(1 for _ in f) - 1   # subtract header row
                log.info(f"     ✓  {path:<45} ({count} records)")
            else:
                log.info(f"     ✗  {path:<45} (empty — source failed or disabled)")

    log.info(f"\n  📄 Combined output : {config.MAIN_CSV}")
    log.info("=" * 65)


# ── Main pipeline ─────────────────────────────────────────────────

def main() -> None:
    setup_logging(config.LOG_LEVEL, config.LOG_FILE)
    ensure_output_dir()

    start_time = time.time()
    log.info("=" * 65)
    log.info("  HUMAN TEXT DATASET PIPELINE — STARTING")
    log.info(f"  Started at : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    log.info(f"  Output     : {config.MAIN_CSV}")
    log.info("=" * 65)

    # Load what we already have
    _, existing_counts = load_existing(config.MAIN_CSV)
    log.info(f"  Existing records: {sum(existing_counts.values())}")
    for src, cnt in existing_counts.items():
        log.info(f"    {src:<20} {cnt:>6} records already collected")

    # Initialise shared deduplicator and writer
    dedup  = Deduplicator()
    writer = CSVWriter(config.MAIN_CSV)


    this_run_counts: dict[str, int] = {}
    skipped: list[str] = []

    for source_name, src_cfg in config.SOURCES.items():

        # Skip disabled sources
        if not src_cfg.get("enabled", True):
            log.info(f"  Skipping {source_name.upper()} (disabled in config)")
            skipped.append(source_name)
            continue

        quota     = src_cfg["quota"]
        collected = existing_counts.get(source_name, 0)
        need      = quota - collected

        if need <= 0:
            log.info(
                f"  {source_name.upper()} already complete "
                f"({collected}/{quota}) — skipping"
            )
            this_run_counts[source_name] = 0
            continue

        if source_name not in COLLECTOR_MAP:
            log.warning(f"  No collector found for '{source_name}' — skipping")
            skipped.append(source_name)
            continue

        log.info("")
        log.info(f"  Running: {source_name.upper()} | Need: {need} more records")
        log.info("  " + "─" * 63)

        collector_fn = COLLECTOR_MAP[source_name]
        src_start    = time.time()

        try:
            n_collected = collector_fn(need, dedup, writer)
        except KeyboardInterrupt:
            log.warning(f"\n  ⚠ Interrupted during {source_name}!")
            this_run_counts[source_name] = 0
            break
        except Exception as exc:
            log.error(
                f"  ✗ {source_name} collector raised an exception: {exc}",
                exc_info=True,
            )
            n_collected = 0

        src_elapsed = time.time() - src_start
        this_run_counts[source_name] = n_collected

        total_now = existing_counts.get(source_name, 0) + n_collected
        log.info(
            f"  {source_name.upper()} done: "
            f"+{n_collected} this run | "
            f"{total_now}/{quota} total | "
            f"{src_elapsed:.1f}s"
        )

    # Final summary
    elapsed = time.time() - start_time
    _print_summary(existing_counts, this_run_counts, skipped, elapsed)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\nPipeline interrupted by user. Partial results saved.")
        sys.exit(0)
