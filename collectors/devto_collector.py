"""
collectors/devto_collector.py

Dev.to public API — no auth needed.
Dev.to returns articles newest-first, so pre-2020 articles sit on
very high page numbers (page 100–300 for popular tags).

Fix 1: _clean_devto_text() strips YAML frontmatter, Liquid tags (including
        those with colons/dots like {% spotify spotify:episode:xxx %}),
        broken markdown links, encoding mojibake — all missed by generic clean().
Fix 2: Author-based fetch — known pre-2020 Dev.to authors (fast path).
Fix 3: Deep tag pagination uses WHILE loop so page-jumping actually works.
        (for loop ignores page += N in Python — while loop does not)
Fix 4: text_type override — discussion/meta/news → "casual", never "review".
Fix 5: Bullet-list-only texts rejected — not natural prose.
"""

import re
import time
import requests
from datetime import datetime, timezone

import config
from utils.logger import get_logger
from utils.cleaner import (
    clean, count_words, count_chars, count_sentences,
    is_quality, split_into_paragraphs, detect_text_type, normalize_whitespace,
)
from utils.deduplicator import Deduplicator
from utils.csv_writer import make_record, CSVWriter

log = get_logger("devto")

API_BASE = "https://dev.to/api"
CUTOFF   = datetime(2020, 1, 1, tzinfo=timezone.utc)
TOO_OLD  = datetime(2016, 1, 1, tzinfo=timezone.utc)   # Dev.to launched 2016

HEADERS = {
    "User-Agent": "HumanTextDatasetBot/1.0 (Academic research)",
    "Accept":     "application/json",
}

# Tags that indicate discussion/opinion posts — classify as casual
DISCUSSION_TAGS = {
    "discuss", "meta", "news", "oss", "gratitude", "devtips",
    "career", "watercooler", "productivity", "beginners", "life",
    "writing", "community", "leadership", "culture", "motivation",
}

# Keywords that confirm technical classification despite casual tags
TECHNICAL_KEYWORDS = {
    "algorithm", "function", "database", "server", "python",
    "javascript", "api", "docker", "kubernetes", "linux",
    "compiler", "runtime", "framework", "deployment", "repository",
    "recursion", "architecture", "microservice", "authentication",
    "regex", "async", "callback", "prototype", "inheritance",
}

# ── Known Dev.to authors active before 2020 ───────────────────────
PRE2020_AUTHORS = [
    "ben", "jess", "aspittel", "emma", "vaidehijoshi",
    "nickytonline", "molly_struve", "kayis", "rhymes",
    "leighhalliday", "baweaver", "codemouse92", "mortoray",
    "stereobooster", "chrisachard", "lauragift21", "theodesp",
    "bholmesdev", "antjanus", "citizen428", "jmfayard",
    "progressivecoder", "easyaspython", "tra", "florianrappl",
    "letsbsocial", "maxwell_dev", "milkstarz", "gsto",
    "walker", "andy", "maestromac", "peter", "joshcheek",
    "tonymet", "kaydacode", "tiffany", "danielltw",
    "desi", "juanfrank90", "nombrekeff", "mdhesari",
    "cathodion", "jerodsanto", "hamzarana1", "paurakhungrung",
    "allanmacgregor", "david_j_eddy",
]


# ── Date helpers ──────────────────────────────────────────────────

def _parse_date(s: str) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


def _is_pre2020(date_str: str) -> bool:
    dt = _parse_date(date_str)
    return dt is not None and dt < CUTOFF


def _is_too_old(date_str: str) -> bool:
    """Before Dev.to existed — we have gone past all usable content."""
    dt = _parse_date(date_str)
    return dt is not None and dt < TOO_OLD


# ── Dev.to-specific text cleaner ──────────────────────────────────

def _clean_devto_text(raw: str) -> str:
    """
    Strip Dev.to-specific artifacts that the generic clean() misses.
    Must be called BEFORE clean() so generic cleaning works on
    already-sanitised text.

    Fix 1a: YAML frontmatter (--- ... ---)
    Fix 1b: Liquid tags — broad regex catches {% spotify:xxx %} etc.
    Fix 1c: Broken markdown links [text](  ) with empty URL
    Fix 1d: Image syntax
    Fix 1e: Mojibake encoding repair (latin-1 mis-decoded as utf-8)
    Fix 1f: Markdown headings, bold, italic, blockquotes
    """

    # ── Fix 1e: Encoding repair — must come FIRST ─────────────────
    # Catches â€Š, Ã¶ style mojibake from latin-1/utf-8 confusion
    try:
        raw = raw.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        pass   # Already correct encoding — leave as is

    # ── Fix 1a: Strip YAML frontmatter ───────────────────────────
    raw = re.sub(
        r"^---\s*\n.*?\n---\s*\n",
        "",
        raw,
        flags=re.DOTALL,
    )

    # ── Fix 1b: Strip ALL Liquid/shortcode tags ───────────────────
    # Old narrow regex missed tags with colons and dots:
    #   {% spotify spotify:episode:6tLgCcSMR... %}
    #   {% link https://dev.to/... %}
    # New broad regex matches ANY content between {% and %}:
    raw = re.sub(r"\{%[-\s]*.*?%\}", " ", raw, flags=re.DOTALL)

    # ── Fix 1c: Strip broken markdown links [text]( ) ────────────
    raw = re.sub(r"\[([^\]]+)\]\(\s*\)", r"\1", raw)

    # ── Fix 1d: Strip image syntax ────────────────────────────────
    raw = re.sub(r"!\[[^\]]*\]\(\s*\)", " ", raw)    # broken image
    raw = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", raw)  # normal image

    # Strip remaining markdown link syntax [text](url) → text
    raw = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", raw)

    # ── Fix 1f: Strip markdown formatting ────────────────────────
    raw = re.sub(r"^#{1,6}\s+", "", raw, flags=re.MULTILINE)      # headings
    raw = re.sub(r"^---+\s*$",  "", raw, flags=re.MULTILINE)      # hr
    raw = re.sub(r"^\*\*\*+\s*$", "", raw, flags=re.MULTILINE)    # hr variant
    raw = re.sub(r"\*{1,2}([^*\n]+)\*{1,2}", r"\1", raw)         # bold/italic
    raw = re.sub(r"_{1,2}([^_\n]+)_{1,2}", r"\1", raw)           # underscore bold/italic
    raw = re.sub(r"^>\s*", "", raw, flags=re.MULTILINE)            # blockquotes

    # ── Normalise whitespace ──────────────────────────────────────
    raw = re.sub(r"[ \t]{2,}", " ", raw)
    raw = re.sub(r"\n{3,}", "\n\n", raw)

    return raw.strip()


# ── text_type detection ───────────────────────────────────────────

def _detect_text_type(text: str, tags: list[str]) -> str:
    """
    Improved text_type detection using article tags as a signal.

    Fix 4: Dev.to articles are never "review" type.
           Discussion/meta/news tags → "casual" unless technical keywords present.
    """
    tags_set   = set(t.lower() for t in tags)
    text_lower = text.lower()
    tech_hits  = sum(1 for kw in TECHNICAL_KEYWORDS if kw in text_lower)

    if tags_set & DISCUSSION_TAGS and tech_hits < 3:
        return "casual"

    tt = detect_text_type(text)

    # Fix 4: Dev.to never has review-style text — override misclassification
    if tt == "review":
        tt = "casual"

    return tt


# ── API helpers ───────────────────────────────────────────────────

def _fetch_page(params: dict, retries: int = 3) -> list[dict]:
    """GET /api/articles with retry and rate-limit handling."""
    for attempt in range(retries):
        try:
            r = requests.get(
                f"{API_BASE}/articles",
                params=params,
                headers=HEADERS,
                timeout=15,
            )
            if r.status_code == 429:
                wait = 30 + attempt * 15
                log.warning(f"[Dev.to] Rate limited — waiting {wait}s")
                time.sleep(wait)
                continue
            r.raise_for_status()
            return r.json()
        except requests.exceptions.Timeout:
            log.warning(f"[Dev.to] Timeout (attempt {attempt + 1})")
            time.sleep(4)
        except Exception as exc:
            log.warning(f"[Dev.to] Fetch error (attempt {attempt + 1}): {exc}")
            time.sleep(4)
    return []


def _fetch_full_body(article_id: int) -> str:
    """Fetch full markdown body of a single article by ID."""
    try:
        r = requests.get(
            f"{API_BASE}/articles/{article_id}",
            headers=HEADERS,
            timeout=12,
        )
        r.raise_for_status()
        return r.json().get("body_markdown", "")
    except Exception:
        return ""


# ── Text extraction ───────────────────────────────────────────────

def _article_to_text(item: dict) -> str:
    """
    Extract clean text from a Dev.to article dict.

    Pipeline:
      1. Get raw markdown body
      2. Fetch full body from API if too short
      3. Apply Dev.to-specific cleaning (_clean_devto_text) — Fix 1
      4. Apply generic cleaning (clean())
    """
    body = (
        item.get("body_markdown") or
        item.get("body_html")     or
        item.get("description")   or ""
    )
    if not body or count_words(body) < config.MIN_WORDS:
        body = _fetch_full_body(item.get("id", 0))
        time.sleep(0.4)

    # Fix 1: Dev.to-specific cleaning BEFORE generic clean()
    body = _clean_devto_text(body)

    # Generic cleaning: strips code blocks, URLs, normalises
    return clean(body, remove_code=True, remove_links=True, remove_quotes=False)


# ── Record builder ────────────────────────────────────────────────

def _build_record(item: dict, text: str) -> dict:
    """Build a make_record() call from a Dev.to article dict."""
    published_at = item.get("published_at", "")
    date_str     = published_at[:10] if published_at else ""
    year         = published_at[:4]  if published_at else ""
    tags         = item.get("tag_list", []) or []
    tag_str      = ",".join(tags[:4])
    wc           = count_words(text)

    return make_record(
        text=text,
        source="devto",
        subsource=f"dev.to/{tags[0] if tags else 'general'}",
        date=date_str,
        year=year,
        word_count=wc,
        text_type=_detect_text_type(text, tags),   # Fix 4 applied here
        collection_method="api",
        notes=f"tags={tag_str} reactions={item.get('public_reactions_count', 0)}",
        url=item.get("url", ""),
        title=item.get("title", ""),
        char_count=count_chars(text),
        sentence_count=count_sentences(text),
    )


# ── Full item pipeline ────────────────────────────────────────────

def _process_item(item: dict, dedup: Deduplicator) -> dict | None:
    """
    Full pipeline for a single article item:
    date → text extract → bullet check → quality → dedup → record build.
    Returns a record dict or None if the item should be skipped.
    """
    pub = item.get("published_at", "")
    if not _is_pre2020(pub):
        return None

    text = _article_to_text(item)
    if not text:
        return None

    # Fix 5: Reject bullet-list-only texts — not natural prose
    bullet_lines = len(re.findall(r"^\s*[\*\-\•]\s+", text, re.MULTILINE))
    total_lines  = max(1, len([l for l in text.split("\n") if l.strip()]))
    if bullet_lines / total_lines > 0.5:
        return None

    if not is_quality(text, config.MIN_WORDS, config.MAX_WORDS):
        chunks = split_into_paragraphs(text, config.MIN_WORDS, config.MAX_WORDS)
        if not chunks:
            return None
        text = chunks[0]

    # Re-check after splitting
    if not text or count_words(text) < config.MIN_WORDS:
        return None

    if dedup.is_duplicate(text):
        return None

    rec = _build_record(item, text)
    rec["text_hash"] = dedup.register(text)
    return rec


# ── Strategy 1: Known pre-2020 author usernames ───────────────────

def _collect_by_authors(quota: int, dedup: Deduplicator,
                         writer: CSVWriter) -> int:
    """
    Fetch articles by known pre-2020 Dev.to author usernames.
    Fast path — avoids deep pagination entirely.
    """
    log.info("[Dev.to] Strategy 1: fetching by pre-2020 authors")
    collected = 0

    for username in PRE2020_AUTHORS:
        if collected >= quota:
            break

        for page in range(1, 15):
            if collected >= quota:
                break

            articles = _fetch_page({
                "username": username,
                "page":     page,
                "per_page": 30,
            })
            if not articles:
                break

            batch        = []
            all_post2020 = True

            for item in articles:
                if collected >= quota:
                    break
                if _is_pre2020(item.get("published_at", "")):
                    all_post2020 = False
                rec = _process_item(item, dedup)
                if rec:
                    batch.append(rec)
                    collected += 1

            if batch:
                writer.write_batch(batch)
                if config.PER_SOURCE_CSV:
                    writer.write_source_csv(batch, "devto")
                log.info(
                    f"[Dev.to] @{username} page={page} "
                    f"+{len(batch)} (total={collected})"
                )

            if all_post2020 and page >= 2:
                break

            time.sleep(0.8)

    return collected


# ── Strategy 2: Deep tag pagination (WHILE loop) ──────────────────

def _collect_by_tags(quota: int, dedup: Deduplicator,
                      writer: CSVWriter) -> int:
    """
    Paginate deeply through Dev.to tags to reach pre-2020 articles.

    Fix 3: Uses WHILE loop — Python for loops ignore modifications to the
    loop variable so `page += 25` inside `for page in range(...)` does
    absolutely nothing. The while loop respects page jumps correctly.
    """
    log.info("[Dev.to] Strategy 2: deep tag pagination")
    collected = 0

    tags = [
        "python", "javascript", "webdev", "beginners", "discuss",
        "linux", "tutorial", "programming", "career", "productivity",
        "devops", "opensource", "security", "database",
    ]

    for tag in tags:
        if collected >= quota:
            break

        log.info(f"[Dev.to] Deep pagination: #{tag}")

        page            = 30     # Pages 1–29 are almost always post-2020
        in_pre2020_zone = False
        empty_streak    = 0
        MAX_PAGE        = 500

        while page <= MAX_PAGE and collected < quota:

            articles = _fetch_page({
                "tag":      tag,
                "page":     page,
                "per_page": 30,
                "state":    "all",
            })

            # ── Empty page handling ───────────────────────────────
            if not articles:
                empty_streak += 1
                if empty_streak >= 3:
                    log.info(f"[Dev.to] #{tag} — no more content at page {page}")
                    break
                page += 1
                continue

            empty_streak = 0
            dates       = [a.get("published_at", "") for a in articles
                           if a.get("published_at")]
            has_pre2020 = any(_is_pre2020(d) for d in dates)
            all_too_old = bool(dates) and all(_is_too_old(d) for d in dates)

            # ── Past all Dev.to content ───────────────────────────
            if all_too_old:
                log.info(f"[Dev.to] #{tag} — past all content at page {page}")
                break

            # ── Still in post-2020 zone — jump forward fast ───────
            if not has_pre2020:
                if in_pre2020_zone:
                    log.info(f"[Dev.to] #{tag} — exited pre-2020 zone at page {page}")
                    break
                jump = 25 if page < 150 else 10
                log.debug(f"[Dev.to] #{tag} page={page} post-2020 → jumping +{jump}")
                page += jump    # ← Fix 3: actually works in while loop
                continue

            # ── In the pre-2020 zone — collect ───────────────────
            in_pre2020_zone = True
            batch = []

            for item in articles:
                if collected >= quota:
                    break
                rec = _process_item(item, dedup)
                if rec:
                    batch.append(rec)
                    collected += 1

            if batch:
                writer.write_batch(batch)
                if config.PER_SOURCE_CSV:
                    writer.write_source_csv(batch, "devto")
                log.info(
                    f"[Dev.to] #{tag} page={page} "
                    f"+{len(batch)} (total={collected})"
                )

            page += 1
            time.sleep(0.8)

    return collected


# ── Main entry ────────────────────────────────────────────────────

def collect(quota: int, dedup: Deduplicator, writer: CSVWriter) -> int:
    """
    Collect up to `quota` pre-2020 Dev.to articles.

    Strategy order:
      1. Author-based fetch  — fast, known pre-2020 usernames (~65%)
      2. Deep tag pagination — thorough, while-loop page jumping (~35%)
    """
    log.info(f"[Dev.to] Starting — target: {quota}")
    collected = 0

    author_quota = int(quota * 0.65)
    collected   += _collect_by_authors(author_quota, dedup, writer)
    log.info(f"[Dev.to] After author strategy: {collected}/{quota}")

    if collected < quota:
        remaining  = quota - collected
        collected += _collect_by_tags(remaining, dedup, writer)

    log.info(f"[Dev.to] Finished — collected {collected}")
    return collected
