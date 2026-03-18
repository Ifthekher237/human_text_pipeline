"""
utils/csv_writer.py — CSV read/write layer with checkpoint support.

Schema:
  id, text, label, source, subsource, date, year, word_count,
  text_type, prompt_id, collection_method, notes,
  url, title, char_count, sentence_count, language,
  collected_at, text_hash
"""

import csv
import os
from collections import defaultdict
from datetime import datetime, timezone

import config

FIELDNAMES = [
    "id", "text", "label", "source", "subsource",
    "date", "year", "word_count", "text_type",
    "prompt_id", "collection_method", "notes",
    "url", "title", "char_count", "sentence_count",
    "language", "collected_at", "text_hash",
]


def _next_id(existing_ids: list[str]) -> int:
    """Return the next integer ID, continuing from the largest existing one."""
    if not existing_ids:
        return 1
    numbers = []
    for eid in existing_ids:
        try:
            numbers.append(int(eid[1:]))   # Strip leading "H"
        except (ValueError, IndexError):
            pass
    return max(numbers, default=0) + 1


def format_id(n: int) -> str:
    return f"H{n:06d}"


def load_existing(path: str) -> tuple[list[dict], dict[str, int]]:
    """
    Load existing CSV rows.
    Returns (rows, counts_per_source).
    """
    rows = []
    counts: dict[str, int] = defaultdict(int)
    if not os.path.exists(path):
        return rows, counts

    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows.append(row)
            counts[row.get("source", "unknown")] += 1

    return rows, counts


def make_record(
    text: str,
    source: str,
    subsource: str = "",
    date: str = "",
    year: str = "",
    word_count: int = 0,
    text_type: str = "mixed",
    collection_method: str = "api",
    notes: str = "",
    url: str = "",
    title: str = "",
    char_count: int = 0,
    sentence_count: int = 0,
    language: str = "en",
    text_hash: str = "",
) -> dict:
    """Build a record dict with all required schema fields."""
    return {
        "id":                "",           # Assigned by writer
        "text":              text,
        "label":             "human",
        "source":            source,
        "subsource":         subsource,
        "date":              date,
        "year":              year,
        "word_count":        word_count,
        "text_type":         text_type,
        "prompt_id":         "",           # Reserved for AI-text alignment
        "collection_method": collection_method,
        "notes":             notes,
        "url":               url,
        "title":             title,
        "char_count":        char_count,
        "sentence_count":    sentence_count,
        "language":          language,
        "collected_at":      datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "text_hash":         text_hash,
    }


class CSVWriter:
    """
    Handles incremental writing to the main CSV.
    Assigns sequential IDs, writes headers if new file.
    """

    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)

        existing_rows, _ = load_existing(path)
        self._counter = _next_id([r["id"] for r in existing_rows])
        self._file_exists = os.path.exists(path) and existing_rows

    def write_batch(self, records: list[dict]) -> int:
        """
        Append a list of record dicts to the CSV.
        Assigns IDs in order. Returns number of rows written.
        """
        if not records:
            return 0

        write_header = not self._file_exists
        written = 0

        with open(self.path, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=FIELDNAMES,
                extrasaction="ignore",
                quoting=csv.QUOTE_ALL,
            )
            if write_header:
                writer.writeheader()
                self._file_exists = True

            for rec in records:
                rec["id"] = format_id(self._counter)
                self._counter += 1
                writer.writerow(rec)
                written += 1

        return written

    def write_source_csv(self, records: list[dict], source: str) -> None:
        """Optionally write a per-source CSV file."""
        if not records:
            return
        path = os.path.join(config.OUTPUT_DIR, f"{source}.csv")
        write_header = not os.path.exists(path)
        with open(path, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=FIELDNAMES,
                extrasaction="ignore",
                quoting=csv.QUOTE_ALL,
            )
            if write_header:
                writer.writeheader()
            writer.writerows(records)
