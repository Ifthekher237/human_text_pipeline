"""
utils/cleaner.py — Text cleaning, quality filtering, and text-type detection.
"""

import re
from bs4 import BeautifulSoup

# ── Compiled regexes ─────────────────────────────────────────────
_RE_URL          = re.compile(r"https?://\S+|www\.\S+")
_RE_EMPTY_PARENS = re.compile(r"\(\s*\)")          # Leftover () after URL strip
_RE_MULTISPACE   = re.compile(r"[ \t]{2,}")
_RE_MULTILINE    = re.compile(r"\n{3,}")
_RE_CODE_BLOCK   = re.compile(r"```.*?```", re.DOTALL)
_RE_INLINE_CODE  = re.compile(r"`[^`]+`")
_RE_QUOTE_MARKER = re.compile(r"^>+\s*", re.MULTILINE)   # HN/Reddit "> quote"
_RE_SENTENCE     = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")

# Keywords used to auto-detect text_type
_TECH_KEYWORDS = {
    "compiler","algorithm","function","recursion","bytecode","runtime",
    "assembly","pointer","kernel","mutex","coroutine","parser","regex",
    "tcp","api","git","docker","linux","python","javascript","java",
    "async","malloc","thread","subprocess","repository","binary",
    "database","server","query","latency","protocol","endpoint",
}
_LITERARY_KEYWORDS = {
    "chapter","narrator","protagonist","novel","poem","verse",
    "stanza","metaphor","allegory","epigraph","soliloquy",
}
_REVIEW_KEYWORDS = {
    "product","purchased","bought","arrived","shipping","quality",
    "recommend","stars","rating","review","packaging","delivery",
    "worked","broke","returned","refund","warranty",
}
_ENCYCLOPEDIC_KEYWORDS = {
    "according","refers to","defined as","is a","was a","in the context",
    "historically","predominantly","characterized by","the concept",
}


def detect_text_type(text: str) -> str:
    """
    Auto-detect writing style from content keywords.
    Returns one of: technical, casual, literary, review, encyclopedic.
    """
    text_lower = text.lower()
    words = set(re.findall(r"\b\w+\b", text_lower))

    tech_hits        = len(words & _TECH_KEYWORDS)
    literary_hits    = len(words & _LITERARY_KEYWORDS)
    review_hits      = len(words & _REVIEW_KEYWORDS)
    encyclopedic_hits = sum(1 for kw in _ENCYCLOPEDIC_KEYWORDS if kw in text_lower)

    scores = {
        "technical":    tech_hits * 2,
        "literary":     literary_hits * 3,
        "review":       review_hits * 2,
        "encyclopedic": encyclopedic_hits,
    }
    best = max(scores, key=scores.get)
    if scores[best] >= 2:
        return best
    return "casual"


def strip_html(text: str) -> str:
    if not text:
        return ""
    return BeautifulSoup(text, "lxml").get_text(separator=" ")


def remove_code_blocks(text: str) -> str:
    text = _RE_CODE_BLOCK.sub(" ", text)
    text = _RE_INLINE_CODE.sub(" ", text)
    return text


def remove_quote_markers(text: str) -> str:
    """Remove HN/Reddit '> ' reply-quote markers at line starts."""
    return _RE_QUOTE_MARKER.sub("", text)


def remove_urls(text: str) -> str:
    text = _RE_URL.sub(" ", text)
    text = _RE_EMPTY_PARENS.sub(" ", text)  # Clean up leftover ()
    return text


def normalize_whitespace(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _RE_MULTISPACE.sub(" ", text)
    text = _RE_MULTILINE.sub("\n\n", text)
    return text.strip()


def clean(
    text: str,
    remove_code: bool = False,
    remove_links: bool = True,
    remove_quotes: bool = True,
) -> str:
    """
    Full cleaning pipeline:
      1. Strip HTML tags
      2. Optionally remove code blocks
      3. Optionally remove > quote markers
      4. Optionally strip URLs (also cleans up empty parens)
      5. Normalize whitespace
    """
    if not text or not isinstance(text, str):
        return ""
    text = strip_html(text)
    if remove_code:
        text = remove_code_blocks(text)
    if remove_quotes:
        text = remove_quote_markers(text)
    if remove_links:
        text = remove_urls(text)
    text = normalize_whitespace(text)
    return text


def count_words(text: str) -> int:
    return len(text.split()) if text else 0


def count_sentences(text: str) -> int:
    if not text:
        return 0
    return max(1, len(_RE_SENTENCE.split(text)))


def count_chars(text: str) -> int:
    return len(text) if text else 0


def is_quality(text: str, min_words: int, max_words: int) -> bool:
    if not text:
        return False
    words = text.split()
    wc = len(words)
    if wc < min_words or wc > max_words:
        return False
    alpha_chars = sum(c.isalpha() for c in text)
    if len(text) > 0 and alpha_chars / len(text) < 0.55:
        return False
    if text == text.upper() and len(text) > 40:
        return False
    return True


def split_into_paragraphs(text: str, min_words: int, max_words: int) -> list[str]:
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
