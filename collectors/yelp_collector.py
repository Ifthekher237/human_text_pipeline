"""
collectors/yelp_collector.py

Uses the yelp_review_full dataset from HuggingFace (Yelp Academic Dataset).
No scraping, no API key, no blocking.
The Yelp Academic Dataset predates 2020 — all reviews are pre-2020.

Dataset fields: text (review), label (0-4 stars)
"""

import config
from utils.logger import get_logger
from utils.cleaner import (
    normalize_whitespace, count_words, count_chars,
    count_sentences, is_quality, split_into_paragraphs,
)
from utils.deduplicator import Deduplicator
from utils.csv_writer import make_record, CSVWriter

log = get_logger("yelp")

# Map HuggingFace label (0-4) to star rating (1-5)
LABEL_TO_STARS = {0: 1, 1: 2, 2: 3, 3: 4, 4: 5}


def collect(quota: int, dedup: Deduplicator, writer: CSVWriter) -> int:
    """Collect up to `quota` Yelp reviews from HuggingFace dataset."""
    log.info(f"[Yelp] Starting — target: {quota}")

    try:
        from datasets import load_dataset
        # Load the full training split — ~650K reviews
        ds = load_dataset("Yelp/yelp_review_full")
    except Exception as exc:
        log.error(f"[Yelp] Failed to load yelp_review_full: {exc}")
        return 0

    log.info(f"[Yelp] Dataset loaded — {len(ds)} total reviews")

    collected   = 0
    stride      = config.YELP_SAMPLE_STRIDE   # Sample every Nth review for variety
    star_counts = {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}   # Track rating balance

    for idx in range(0, len(ds), stride):
        if collected >= quota:
            break

        row   = ds[idx]
        stars = LABEL_TO_STARS.get(row.get("label", 2), 3)

        # Balance ratings — cap each star rating at quota/5
        per_rating_cap = max(1, quota // 5)
        if star_counts.get(stars, 0) >= per_rating_cap:
            continue

        text = normalize_whitespace(row.get("text", ""))
        if not text:
            continue

        if not is_quality(text, config.MIN_WORDS, config.MAX_WORDS):
            chunks = split_into_paragraphs(text, config.MIN_WORDS, config.MAX_WORDS)
            if not chunks:
                continue
            text = chunks[0]

        if dedup.is_duplicate(text):
            continue

        wc = count_words(text)
        rec = make_record(
            text=text,
            source="yelp",
            subsource="yelp_reviews",
            date="pre-2020",
            year="pre-2020",
            word_count=wc,
            text_type="review",
            collection_method="dataset",
            notes=f"stars={stars} label={row.get('label')} dataset=yelp_review_full",
            url="https://huggingface.co/datasets/yelp_review_full",
            title=f"Yelp {stars}-star review",
            char_count=count_chars(text),
            sentence_count=count_sentences(text),
        )
        rec["text_hash"] = dedup.register(text)

        writer.write_batch([rec])
        if config.PER_SOURCE_CSV:
            writer.write_source_csv([rec], "yelp")

        star_counts[stars] = star_counts.get(stars, 0) + 1
        collected += 1

        if collected % 50 == 0:
            log.info(f"[Yelp] {collected} collected — rating dist: {star_counts}")

    log.info(f"[Yelp] Finished — {collected} collected | ratings: {star_counts}")
    return collected
