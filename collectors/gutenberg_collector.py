"""
collectors/gutenberg_collector.py  (Fixed chunk extraction)

Root cause of "No usable chunks": Gutenberg .txt files use single \n line
breaks, not double \n\n paragraph breaks. The old splitter produced one
giant block > MAX_WORDS that nothing could handle.

Fix: Multi-strategy extraction —
  1. Try double-newline paragraph split (works for some books)
  2. Fall back to single-newline split + sentence windowing
  3. Fall back to pure sentence windowing on the whole text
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

HEADERS = {"User-Agent": "HumanTextDatasetBot/1.0 (Academic research)"}

_URL_PATTERNS = [
    "https://www.gutenberg.org/cache/epub/{id}/pg{id}.txt",
    "https://www.gutenberg.org/files/{id}/{id}-0.txt",
    "https://www.gutenberg.org/files/{id}/{id}.txt",
    "https://gutenberg.pglaf.org/cache/epub/{id}/pg{id}.txt",
]

# Boilerplate lines to skip
_BOILERPLATE_RE = re.compile(
    r"project gutenberg|this ebook|end of (the )?project|"
    r"produced by|transcribed by|distributed proofreading|"
    r"^start of|^\*\*\*|^chapter [ivxlcdm\d]+\.?\s*$|"
    r"table of contents|^\s*\*\s*\*\s*\*\s*$",
    re.IGNORECASE | re.MULTILINE,
)

# Chapter/section headings — short lines, all caps or Roman numerals
_HEADING_RE = re.compile(
    r"^(chapter|part|book|section|volume|act|scene)?\s*"
    r"[IVXLCDM\d]+\.?\s*$",
    re.IGNORECASE,
)

# Sentence boundary
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"])")


def _download_book(book_id: int) -> str | None:
    """Try all URL patterns; return raw text or None."""
    for pattern in _URL_PATTERNS:
        url = pattern.format(id=book_id)
        try:
            resp = requests.get(url, headers=HEADERS, timeout=40)
            if resp.status_code == 200 and len(resp.text) > 500:
                log.debug(f"[Gutenberg] Downloaded from {url}")
                return resp.text
        except requests.exceptions.Timeout:
            log.debug(f"[Gutenberg] Timeout: {url}")
        except Exception as exc:
            log.debug(f"[Gutenberg] Error {url}: {exc}")
    return None


def _strip_boilerplate(raw: str) -> str:
    """Remove Gutenberg header and footer."""
    # Find START marker
    start = re.search(r"\*\*\*\s*START OF", raw, re.IGNORECASE)
    end   = re.search(r"\*\*\*\s*END OF",   raw, re.IGNORECASE)
    if start:
        raw = raw[start.end():]
    if end:
        raw = raw[:end.start()]
    return raw


def _is_bad_line(line: str) -> bool:
    """Return True if this line is boilerplate or a heading."""
    stripped = line.strip()
    if not stripped:
        return True
    if _BOILERPLATE_RE.search(stripped):
        return True
    # Skip very short lines that look like headings
    if len(stripped.split()) <= 4 and (
        stripped.isupper() or _HEADING_RE.match(stripped)
    ):
        return True
    return False


def _sentence_windows(text: str, min_w: int, max_w: int) -> list[str]:
    """
    Split text into sentences, then build sliding windows of sentences
    that fall within [min_w, max_w] word count.
    This is the most reliable extraction strategy.
    """
    sentences = [s.strip() for s in _SENT_SPLIT.split(text) if s.strip()]
    chunks    = []
    window    = []
    w_count   = 0

    for sent in sentences:
        sw = count_words(sent)
        if sw == 0:
            continue

        # If adding this sentence keeps us under max, add it
        if w_count + sw <= max_w:
            window.append(sent)
            w_count += sw
        else:
            # Flush current window if it meets minimum
            if w_count >= min_w:
                candidate = " ".join(window)
                if _is_valid_chunk(candidate):
                    chunks.append(candidate)
            # Start new window with this sentence
            window  = [sent]
            w_count = sw

    # Flush remaining
    if w_count >= min_w:
        candidate = " ".join(window)
        if _is_valid_chunk(candidate):
            chunks.append(candidate)

    return chunks


def _is_valid_chunk(text: str) -> bool:
    """Quality check without the strict alpha-ratio (literary text has quotes)."""
    if not text or len(text.split()) < 1:
        return False
    # Must have at least 40% alphabetic characters
    alpha = sum(c.isalpha() for c in text)
    if len(text) > 0 and alpha / len(text) < 0.40:
        return False
    # Must not be all uppercase
    if text == text.upper() and len(text) > 40:
        return False
    # Skip obvious boilerplate
    if _BOILERPLATE_RE.search(text[:200]):
        return False
    return True


def _extract_chunks(raw_text: str, min_w: int, max_w: int) -> list[str]:
    """
    Multi-strategy chunk extractor.

    Strategy 1: Double-newline paragraph split
    Strategy 2: Single-newline split → sentence windowing per line-group
    Strategy 3: Full-text sentence windowing (always works)
    """
    body = _strip_boilerplate(raw_text)

    # ── Strategy 1: Double-newline paragraphs ────────────────────
    double_paras = re.split(r"\n{2,}", body)
    s1_chunks = []
    for para in double_paras:
        para = normalize_whitespace(para.replace("\n", " "))
        if _is_bad_line(para):
            continue
        wc = count_words(para)
        if min_w <= wc <= max_w and _is_valid_chunk(para):
            s1_chunks.append(para)
        elif wc > max_w:
            # Too long — split into sentence windows
            s1_chunks.extend(_sentence_windows(para, min_w, max_w))

    if len(s1_chunks) >= 5:
        log.debug(f"[Gutenberg] Strategy 1 (double-newline) → {len(s1_chunks)} chunks")
        return s1_chunks

    # ── Strategy 2: Single-newline split + sentence windowing ────
    lines = [l.strip() for l in body.split("\n") if l.strip()]
    good_lines = [l for l in lines if not _is_bad_line(l)]
    joined = " ".join(good_lines)

    s2_chunks = _sentence_windows(joined, min_w, max_w)
    if len(s2_chunks) >= 3:
        log.debug(f"[Gutenberg] Strategy 2 (sentence windowing) → {len(s2_chunks)} chunks")
        return s2_chunks

    # ── Strategy 3: Fallback — whole text as sentence windows ────
    all_text = normalize_whitespace(body.replace("\n", " "))
    s3_chunks = _sentence_windows(all_text, min_w, max_w)
    log.debug(f"[Gutenberg] Strategy 3 (full-text windowing) → {len(s3_chunks)} chunks")
    return s3_chunks


# ── Book catalogue ────────────────────────────────────────────────
BOOK_CATALOGUE = [
    (1342, "Pride and Prejudice",               "Jane Austen",         "fiction",     "literary"),
    (84,   "Frankenstein",                      "Mary Shelley",        "fiction",     "literary"),
    (1661, "The Adventures of Sherlock Holmes", "Arthur Conan Doyle",  "fiction",     "literary"),
    (11,   "Alice's Adventures in Wonderland",  "Lewis Carroll",       "fiction",     "literary"),
    (98,   "A Tale of Two Cities",              "Charles Dickens",     "fiction",     "literary"),
    (74,   "The Adventures of Tom Sawyer",      "Mark Twain",          "fiction",     "literary"),
    (76,   "Adventures of Huckleberry Finn",    "Mark Twain",          "fiction",     "literary"),
    (2701, "Moby Dick",                         "Herman Melville",     "fiction",     "literary"),
    (1260, "Jane Eyre",                         "Charlotte Brontë",    "fiction",     "literary"),
    (174,  "The Picture of Dorian Gray",        "Oscar Wilde",         "fiction",     "literary"),
    (345,  "Dracula",                           "Bram Stoker",         "fiction",     "literary"),
    (16,   "Peter Pan",                         "J.M. Barrie",         "fiction",     "literary"),
    (1952, "The Yellow Wallpaper",              "Charlotte Perkins",   "fiction",     "literary"),
    (768,  "Wuthering Heights",                 "Emily Brontë",        "fiction",     "literary"),
    (2814, "Dubliners",                         "James Joyce",         "fiction",     "literary"),
    (244,  "A Study in Scarlet",                "Arthur Conan Doyle",  "fiction",     "literary"),
    (1400, "Great Expectations",                "Charles Dickens",     "fiction",     "literary"),
    (36,   "The War of the Worlds",             "H.G. Wells",          "fiction",     "literary"),
    (35,   "The Time Machine",                  "H.G. Wells",          "fiction",     "literary"),
    (2554, "Crime and Punishment",              "Fyodor Dostoevsky",   "fiction",     "literary"),
    (1184, "The Count of Monte Cristo",         "Alexandre Dumas",     "fiction",     "literary"),
    (2600, "War and Peace",                     "Leo Tolstoy",         "fiction",     "literary"),
    (7370, "On Liberty",                        "John Stuart Mill",    "philosophy",  "formal"),
    (1232, "The Prince",                        "Niccolò Machiavelli", "philosophy",  "formal"),
    (3207, "Leviathan",                         "Thomas Hobbes",       "philosophy",  "formal"),
]


def collect(quota: int, dedup: Deduplicator, writer: CSVWriter) -> int:
    """Download books and extract paragraph chunks."""
    log.info(f"[Gutenberg] Starting — target: {quota}")
    collected   = 0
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
            log.warning(f"[Gutenberg] Could not download book ID {book_id}")
            continue

        log.debug(f"[Gutenberg] Downloaded {len(raw_text):,} chars for '{title}'")

        chunks = _extract_chunks(raw_text, config.MIN_WORDS, config.MAX_WORDS)

        if not chunks:
            log.warning(f"[Gutenberg] No usable chunks from '{title}'")
            continue

        log.info(f"[Gutenberg] '{title}' — {len(chunks)} chunks available")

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
            log.info(f"[Gutenberg] '{title}' → +{len(batch)} (total {collected})")

        time.sleep(3)

    log.info(f"[Gutenberg] Finished — collected {collected}")
    return collected
