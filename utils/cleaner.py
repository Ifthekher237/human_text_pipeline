"""
utils/cleaner.py — Text cleaning and quality filtering utilities.
All functions are pure (no side effects) and safe to call in parallel.
"""

import re
from bs4 import BeautifulSoup


# ── Regexes compiled once ────────────────────────────────────────
_RE_URL       = re.compile(r"https?://\S+|www\.\S+")
_RE_MULTISPACE = re.compile(r"[ \t]{2,}")
_RE_MULTILINE  = re.compile(r"\n{3,}")
_RE_CODE_BLOCK = re.compile(r"```.*?```", re.DOTALL)
_RE_INLINE_CODE = re.compile(r"`[^`]+`")
_RE_HTML_TAG   = re.compile(r"<[^>]+>")
# Sentence boundary — crude but fast
_RE_SENTENCE   = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")


def strip_html(text: str) -> str:
    """Remove all HTML tags, decode entities."""
    if not text:
        return ""
    return BeautifulSoup(text, "lxml").get_text(separator=" ")


def remove_code_blocks(text: str) -> str:
    """Remove fenced code blocks and inline code snippets."""
    text = _RE_CODE_BLOCK.sub(" ", text)
    text = _RE_INLINE_CODE.sub(" ", text)
    return text


def remove_urls(text: str) -> str:
    """Strip URLs from text."""
    return _RE_URL.sub(" ", text)


def normalize_whitespace(text: str) -> str:
    """Collapse excessive spaces/newlines into single spaces."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _RE_MULTISPACE.sub(" ", text)
    text = _RE_MULTILINE.sub("\n\n", text)
    return text.strip()


def clean(text: str, remove_code: bool = False, remove_links: bool = True) -> str:
    """
    Full cleaning pipeline:
      1. Strip HTML
      2. Optionally strip code blocks
      3. Optionally strip URLs
      4. Normalize whitespace
    Returns cleaned string (may be empty if input is junk).
    """
    if not text or not isinstance(text, str):
        return ""
    text = strip_html(text)
    if remove_code:
        text = remove_code_blocks(text)
    if remove_links:
        text = remove_urls(text)
    text = normalize_whitespace(text)
    return text


def count_words(text: str) -> int:
    """Word count via whitespace split."""
    return len(text.split()) if text else 0


def count_sentences(text: str) -> int:
    """Rough sentence count using punctuation heuristic."""
    if not text:
        return 0
    parts = _RE_SENTENCE.split(text)
    return max(1, len(parts))


def count_chars(text: str) -> int:
    return len(text) if text else 0


def is_quality(text: str, min_words: int, max_words: int) -> bool:
    """
    Return True if text passes basic quality checks:
      - Not empty
      - Within word count range
      - Not mostly numbers/special chars (>60% alpha)
      - Not all-caps shouting
    """
    if not text:
        return False
    words = text.split()
    wc = len(words)
    if wc < min_words or wc > max_words:
        return False

    alpha_chars = sum(c.isalpha() for c in text)
    if len(text) > 0 and alpha_chars / len(text) < 0.55:
        return False  # Too noisy (mostly symbols/numbers)

    if text == text.upper() and len(text) > 40:
        return False  # All-caps

    return True


def split_into_paragraphs(text: str, min_words: int, max_words: int) -> list[str]:
    """
    Split a long text into paragraph-sized chunks.
    Returns a list of strings each passing quality criteria.
    """
    # Split on double newline first
    raw_paras = re.split(r"\n\n+", text)
    chunks = []

    for para in raw_paras:
        para = normalize_whitespace(para)
        wc = count_words(para)
        if wc < min_words:
            continue
        if wc <= max_words:
            if is_quality(para, min_words, max_words):
                chunks.append(para)
        else:
            # Paragraph is too long — split by sentence into windows
            sentences = _RE_SENTENCE.split(para)
            window, w_count = [], 0
            for sent in sentences:
                sw = count_words(sent)
                if w_count + sw > max_words and window:
                    joined = " ".join(window)
                    if is_quality(joined, min_words, max_words):
                        chunks.append(joined)
                    window, w_count = [sent], sw
                else:
                    window.append(sent)
                    w_count += sw
            if window:
                joined = " ".join(window)
                if is_quality(joined, min_words, max_words):
                    chunks.append(joined)

    return chunks
