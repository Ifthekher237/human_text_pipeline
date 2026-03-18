"""
config.py — Central configuration. Edit this to adjust quotas, paths, thresholds.
"""

import os
from datetime import datetime

# ─────────────────────────────────────────────────────────────────
#  OUTPUT
# ─────────────────────────────────────────────────────────────────

OUTPUT_DIR   = "output"
MAIN_CSV     = os.path.join(OUTPUT_DIR, "human_texts_dataset.csv")
PER_SOURCE_CSV = True    # Always write individual source CSVs

# ─────────────────────────────────────────────────────────────────
#  TEXT QUALITY THRESHOLDS
# ─────────────────────────────────────────────────────────────────

MIN_WORDS  = 50
MAX_WORDS  = 300

# ─────────────────────────────────────────────────────────────────
#  DATE FILTERING
# ─────────────────────────────────────────────────────────────────

CUTOFF_DATE = datetime(2020, 1, 1)
CUTOFF_TS   = int(CUTOFF_DATE.timestamp())   # 1577836800
STRICT_DATE_MODE = False

# ─────────────────────────────────────────────────────────────────
#  PER-SOURCE QUOTAS  (matches your original targets)
# ─────────────────────────────────────────────────────────────────

SOURCES = {
    "hackernews":   {"enabled": True, "quota": 180},
    "gutenberg":    {"enabled": True, "quota": 100},
    "wikipedia":    {"enabled": True, "quota": 180},
    "devto":        {"enabled": True, "quota": 220},   # replaces stackexchange
    "medium":       {"enabled": True, "quota": 250},   # replaces wayback
    "googlemaps":  {"enabled": True, "quota": 250},   # replaces huggingface
    "yelp":         {"enabled": True, "quota": 220},   # replaces amazon
}

# ── Google Maps Reviews (UCSD Google Local Dataset) ───────────────
# Pre-2020 dataset from McAuley Labs — no API key, no scraping.
# Direct gzipped JSON download from UCSD servers.
GOOGLEMAPS_SAMPLE_STRIDE = 150    # Every Nth row from state files
GOOGLEMAPS_HF_CANDIDATES = [
    ("McAuley-Lab/Google-Local-Reviews-2021", None,  "train"),
    ("google_local_reviews",                  None,  "train"),
    ("jhan21/google-local-reviews",           None,  "train"),
]
GOOGLEMAPS_SAMPLE_STRIDE = 200   # Take every Nth review for variety
GOOGLEMAPS_MIN_RATING    = 1
GOOGLEMAPS_MAX_RATING    = 5

# ─────────────────────────────────────────────────────────────────
#  HACKER NEWS  (Algolia API, no key)
# ─────────────────────────────────────────────────────────────────

HN_ALGOLIA_BASE  = "https://hn.algolia.com/api/v1/search_by_date"
HN_HITS_PER_PAGE = 50

# Sample across 3 time bands to prevent single-day clustering
# Format: (band_label, ts_start, ts_end, quota_share)
HN_TIME_BANDS = [
    ("2012-2015", 1325376000, 1420070400, 60),   # Jan 2012 – Jan 2015
    ("2015-2017", 1420070400, 1483228800, 60),   # Jan 2015 – Jan 2017
    ("2017-2020", 1483228800, 1577836800, 60),   # Jan 2017 – Jan 2020
]

# ── Dev.to ────────────────────────────────────────────────────────
DEVTO_API_BASE = "https://dev.to/api/articles"
DEVTO_TAGS = [
    "python", "javascript", "webdev", "programming", "beginners",
    "career", "productivity", "linux", "tutorial", "discuss",
    "devops", "opensource", "database", "security", "career",
]

# ─────────────────────────────────────────────────────────────────
#  WIKIPEDIA  (MediaWiki plain-text extracts API)
# ─────────────────────────────────────────────────────────────────

WIKI_API_BASE = "https://en.wikipedia.org/w/api.php"
WIKI_PARAGRAPHS_PER_ARTICLE = 5

WIKI_TOPICS = [
    "Climate change", "World War II", "Machine learning", "Solar system",
    "Renaissance", "Ancient Rome", "Psychology", "Jazz music", "Evolution",
    "Quantum mechanics", "French Revolution", "Buddhism", "Apollo program",
    "Roman Empire", "History of the Internet", "Great Depression", "Cold War",
    "Human migration", "Plate tectonics", "DNA", "Black hole",
    "William Shakespeare", "Leonardo da Vinci", "Albert Einstein",
    "Industrial Revolution", "Ottoman Empire", "Silk Road", "Democracy",
    "Olympic Games", "Periodic table", "Magna Carta", "Enlightenment",
    "Baroque music", "Human anatomy", "Artificial intelligence",
    "History of medicine", "Impressionism", "Stoicism", "Colonialism",
    "Byzantine Empire", "Ancient Egypt", "Roman Catholic Church",
    "Romanticism", "Nuclear physics", "Photography history",
    "Cryptocurrency", "Amazon River", "Philosophy of mind", "Photosynthesis",
]

# ── Medium ────────────────────────────────────────────────────────
MEDIUM_FEEDS = [
    "https://medium.com/feed/towards-data-science",
    "https://medium.com/feed/the-startup",
    "https://medium.com/feed/better-programming",
    "https://medium.com/feed/hackernoon",
    "https://medium.com/feed/personal-growth",
    "https://medium.com/feed/ux-design",
    "https://medium.com/feed/swlh",
    "https://medium.com/feed/the-writing-cooperative",
    "https://medium.com/feed/illumination",
    "https://medium.com/feed/mind-cafe",
    "https://medium.com/feed/age-of-awareness",
    "https://medium.com/feed/better-humans",
    "https://medium.com/feed/the-post-grad-survival-guide",
    "https://medium.com/feed/free-code-camp",
    "https://medium.com/feed/javascript-in-plain-english",
]
# ─────────────────────────────────────────────────────────────────
#  PROJECT GUTENBERG  (Direct download, no external API)
# ─────────────────────────────────────────────────────────────────

GUTENBERG_MAX_BOOKS = 25

# ── Yelp ──────────────────────────────────────────────────────────
# yelp_review_full from HuggingFace (Yelp Academic Dataset, pre-2020)
YELP_MIN_STARS = 1    # Include all ratings for diversity
YELP_MAX_STARS = 5
YELP_SAMPLE_STRIDE = 500   # Take every Nth review to get variety

# ─────────────────────────────────────────────────────────────────
#  LOGGING
# ─────────────────────────────────────────────────────────────────

LOG_LEVEL = "INFO"
LOG_FILE  = "pipeline.log"
