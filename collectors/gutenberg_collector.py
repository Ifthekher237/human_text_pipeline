"""
collectors/gutenberg_collector.py  (Direct Gutenberg version)

Downloads books directly from gutenberg.org using known book IDs.
No dependency on Gutendex API — fully self-contained.
"""

import re
import time
import requests

import config
from utils.logger import get_logger
from utils.cleaner import (
    normalize_whitespace, count_words, count_chars,
    count_sentences, is_quality,
)
from utils.deduplicator import Deduplicator
from utils.csv_writer import make_record, CSVWriter

log = get_logger("gutenberg")

# ── Hardcoded book catalogue ──────────────────────────────────────
# Format: (book_id, title, author, genre, text_type)
# All public domain. IDs verified on gutenberg.org.

BOOK_CATALOGUE = [
    # Fiction / Literary
    (1342,  "Pride and Prejudice",              "Jane Austen",           "fiction",     "literary"),
    (84,    "Frankenstein",                     "Mary Shelley",          "fiction",     "literary"),
    (1661,  "The Adventures of Sherlock Holmes","Arthur Conan Doyle",    "fiction",     "literary"),
    (11,    "Alice's Adventures in Wonderland", "Lewis Carroll",         "fiction",     "literary"),
    (98,    "A Tale of Two Cities",             "Charles Dickens",       "fiction",     "literary"),
    (1080,  "A Modest Proposal",                "Jonathan Swift",        "essay",       "formal"),
    (74,    "The Adventures of Tom Sawyer",     "Mark Twain",            "fiction",     "literary"),
    (76,    "Adventures of Huckleberry Finn",   "Mark Twain",            "fiction",     "literary"),
    (2701,  "Moby Dick",                        "Herman Melville",       "fiction",     "literary"),
    (1260,  "Jane Eyre",                        "Charlotte Brontë",      "fiction",     "literary"),
    (174,   "The Picture of Dorian Gray",       "Oscar Wilde",           "fiction",     "literary"),
    (345,   "Dracula",                          "Bram Stoker",           "fiction",     "literary"),
    (2542,  "A Doll's House",                   "Henrik Ibsen",          "drama",       "formal"),
    (16,    "Peter Pan",                        "J.M. Barrie",           "fiction",     "literary"),
    (1952,  "The Yellow Wallpaper",             "Charlotte Perkins",     "fiction",     "literary"),

    # Non-fiction / Essays / Philosophy
    (1,     "The Declaration of Independence",  "US Founders",           "history",     "formal"),
    (5,     "The United States Bill of Rights", "US Congress",           "history",     "formal"),
    (2600,  "War and Peace (excerpt)",          "Leo Tolstoy",           "fiction",     "literary"),
    (4300,  "Ulysses",                          "James Joyce",           "fiction",     "literary"),
    (768,   "Wuthering Heights",                "Emily Brontë",          "fiction",     "literary"),
    (2814,  "Dubliners",                        "James Joyce",           "fiction",     "literary"),
    (1184,  "The Count of Monte Cristo",        "Alexandre Dumas",       "fiction",     "literary"),
    (3207,  "Leviathan",                        "Thomas Hobbes",         "philosophy",  "formal"),
    (7370,  "On Liberty",                       "John Stuart Mill",      "philosophy",  "formal"),
    (244,   "A Study in Scarlet",               "Arthur Conan Doyle",    "fiction",     "literary"),
    (1400,  "Great Expectations",               "Charles Dickens",       "fiction",     "literary"),
    (36,    "The War of the Worlds",            "H.G. Wells",            "fiction",     "literary"),
    (35,    "The Time Machine",                 "H.G. Wells",            "fiction",     "literary"),
    (1232,  "The Prince",                       "Niccolò Machiavelli",   "philosophy",  "formal"),
    (2554,  "Crime and Punishment",             "Fyodor Dostoevsky",     "fiction",     "literary"),
]

# Direct download URL patterns (tried in order)
_URL_PATTERNS = [
    "https://www.gutenberg.org/cache/epub/{id}/pg{id}.txt",
    "https://www.gutenberg.org/files/{id}/{id}-0.txt",
    "https://www.gutenberg.org/files/{id}/{id}.txt",
]

# Gutenberg mirror (use as fallback if main site is slow)
_MIRROR_URL = "https://gutenberg.pglaf.org/cache/epub/{id}/pg{id}.txt"

# Boilerplate patterns to strip from Gutenberg text
_SKIP_PATTERNS = [
    re.compile(p, re.IGNORECASE) for p in [
        r"project gutenberg",
        r"this ebook",
        r"end of (the )?project",
        r"table of contents",
        r"^chapter [ivxlcdm\d]+\s*$",
        r"\*\s*\*\s*\*",
        r"^produced by",
        r"^transcribed by",
        r"^distributed proofreading",
        r"^start of (the )?project",
    ]
]


def _is_boilerplate(text: str) -> bool:
    for pat in _SKIP_PATTERNS:
        if pat.search(text[:300]):
            return True
    return False


def _download_book(book_id: int) -> str | None:
    """
    Try downloading a book from gutenberg.org using multiple URL patterns.
    Returns raw text or None if all attempts fail.
    """
    urls_to_try = [p.format(id=book_id) for p in _URL_PATTERNS]
    urls_to_try.append(_MIRROR_URL.format(id=book_id))

    for url in urls_to_try:
        try:
            log.debug(f"[Gutenberg] Trying: {url}")
            resp = requests.get(
                url,
                timeout=40,
                headers={"User-Agent": "HumanTextDataset/1.0 (academic research)"},
            )
            if resp.status_code == 200 and len(resp.text) > 1000:
                return resp.text
        except requests.exceptions.Timeout:
            log.debug(f"[Gutenberg] Timeout on {url}")
            continue
        except Exception as exc:
            log.debug(f"[Gutenberg] Error on {url}: {exc}")
            continue

    return None


def _extract_chunks(raw_text: str) -> list[str]:
    """
    Strip Gutenberg header/footer boilerplate and extract
    clean paragraph-sized chunks from book text.
    """
    # Trim everything before START marker
    start_match = re.search(r"\*\*\* ?START OF", raw_text, re.IGNORECASE)
    end_match   = re.search(r"\*\*\* ?END OF",   raw_text, re.IGNORECASE)
    if start_match:
        raw_text = raw_text[start_match.end():]
    if end_match:
        raw_text = raw_text[:end_match.start()]

    # Split into paragraphs on double newlines
    raw_paragraphs = re.split(r"\n{2,}", raw_text)
    chunks = []

    for para in raw_paragraphs:
        para = normalize_whitespace(para)

        if not para or _is_boilerplate(para):
            continue

        # Skip lines that look like chapter headings (short, all-caps or roman numerals)
        if len(para.split()) < 6 and (para.isupper() or re.match(r"^[IVXLCDM\d]+\.?\s*$", para)):
            continue

        if is_quality(para, config.MIN_WORDS, config.MAX_WORDS):
            chunks.append(para)

    return chunks


def collect(quota: int, dedup: Deduplicator, writer: CSVWriter) -> int:
    """
    Download books directly from gutenberg.org and extract paragraph chunks.
    No external API dependency.
    """
    log.info(f"[Gutenberg] Starting (direct mode) — target: {quota}")
    collected = 0
    books_tried = 0

    for book_id, title, author, genre, text_type in BOOK_CATALOGUE:
        if collected >= quota:
            break
        if books_tried >= config.GUTENBERG_MAX_BOOKS:
            break

        log.info(f"[Gutenberg] Downloading: '{title}' by {author} (ID {book_id})")
        raw_text = _download_book(book_id)
        books_tried += 1

        if not raw_text:
            log.warning(f"[Gutenberg] Could not download book ID {book_id} — skipping.")
            continue

        chunks = _extract_chunks(raw_text)
        if not chunks:
            log.warning(f"[Gutenberg] No usable chunks extracted from '{title}'.")
            continue

        log.info(f"[Gutenberg] '{title}' — {len(chunks)} candidate chunks found.")

        batch = []
        for chunk in chunks:
            if collected >= quota:
                break
            if dedup.is_duplicate(chunk):
                continue

            wc = count_words(chunk)
            rec = make_record(
                text=chunk,
                source="gutenberg",
                subsource=f"{genre} / {title}",
                date="pre-1928",
                year="pre-1928",
                word_count=wc,
                text_type=text_type,
                collection_method="scraping",
                notes=f"author={author} book_id={book_id}",
                url=f"https://www.gutenberg.org/ebooks/{book_id}",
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
                writer.write_source_csv(batch, "gutenberg")
            log.info(f"[Gutenberg] '{title}' → +{len(batch)} chunks (total {collected})")

        # Polite delay between books
        time.sleep(3)

    log.info(f"[Gutenberg] Finished — collected {collected} from {books_tried} books.")
    return collected
