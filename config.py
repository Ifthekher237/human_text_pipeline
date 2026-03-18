"""
config.py — Central configuration for all pipeline settings.
Edit this file to adjust quotas, thresholds, sources, and output paths.
"""

import os
from datetime import datetime

# ─────────────────────────────────────────────────────────────────
#  OUTPUT
# ─────────────────────────────────────────────────────────────────

OUTPUT_DIR = "output"
MAIN_CSV = os.path.join(OUTPUT_DIR, "human_texts_dataset.csv")
PER_SOURCE_CSV = True       # Also save individual source CSVs per run

# ─────────────────────────────────────────────────────────────────
#  TEXT QUALITY THRESHOLDS
# ─────────────────────────────────────────────────────────────────

MIN_WORDS = 50              # Hard minimum — skip anything shorter
MAX_WORDS = 300             # Hard maximum — truncate or skip beyond this
PREFERRED_MIN_WORDS = 80    # Soft lower bound (used for scoring, not hard skip)
PREFERRED_MAX_WORDS = 250   # Soft upper bound

# ─────────────────────────────────────────────────────────────────
#  DATE FILTERING
# ─────────────────────────────────────────────────────────────────

CUTOFF_DATE = datetime(2020, 1, 1)
CUTOFF_TS   = int(CUTOFF_DATE.timestamp())   # 1577836800

# If True:  skip records where date is unknown (strict)
# If False: keep them with year=None (permissive)
STRICT_DATE_MODE = False

# ─────────────────────────────────────────────────────────────────
#  PER-SOURCE ENABLE / QUOTA
# ─────────────────────────────────────────────────────────────────

SOURCES = {
    "hackernews":    {"enabled": True,  "quota": 180},
    "stackexchange": {"enabled": True,  "quota": 220},
    "gutenberg":     {"enabled": True,  "quota": 100},
    "wikipedia":     {"enabled": True,  "quota": 180},
    "wayback":       {"enabled": True,  "quota": 250},
    "reddit":        {"enabled": True,  "quota": 250},
    "amazon":        {"enabled": True,  "quota": 220},
}

# ─────────────────────────────────────────────────────────────────
#  REDDIT
# ─────────────────────────────────────────────────────────────────

# Reddit — no API key needed (uses public .json endpoints)
REDDIT_USER_AGENT = "HumanTextDataset/1.0 (academic research; by Proud_Commission_732)"


# (subreddit_name, per_subreddit_limit)
REDDIT_SUBREDDITS = [
    ("AskReddit",           35),
    ("worldnews",           25),
    ("science",             25),
    ("todayilearned",       25),
    ("personalfinance",     20),
    ("travel",              20),
    ("LifeAdvice",          20),
    ("tifu",                20),
    ("relationship_advice", 20),
    ("cooking",             20),
    ("explainlikeimfive",   20),
]

# ─────────────────────────────────────────────────────────────────
#  HACKER NEWS  (Algolia API — no key needed)
# ─────────────────────────────────────────────────────────────────

HN_ALGOLIA_BASE = "https://hn.algolia.com/api/v1/search_by_date"
HN_HITS_PER_PAGE = 50
HN_MAX_PAGES = 12           # 12 × 50 = 600 candidates → ~180 pass filters

# ─────────────────────────────────────────────────────────────────
#  STACK EXCHANGE  (Official API — no key needed, optional key below)
# ─────────────────────────────────────────────────────────────────

SE_API_BASE = "https://api.stackexchange.com/2.3"
SE_API_KEY  = ""            # Register at stackapps.com for higher quota
SE_PAGE_SIZE = 50

# (site_slug, per_site_limit)
SE_SITES = [
    ("stackoverflow",  45),
    ("travel",         30),
    ("cooking",        30),
    ("english",        30),
    ("workplace",      30),
    ("scifi",          25),
    ("worldbuilding",  30),
]

SE_REMOVE_CODE_BLOCKS = True   # Strip <pre><code> blocks from answers

# ─────────────────────────────────────────────────────────────────
#  WIKIPEDIA
# ─────────────────────────────────────────────────────────────────

WIKI_API_BASE = "https://en.wikipedia.org/w/api.php"
WIKI_PARAGRAPHS_PER_ARTICLE = 4   # Max paragraph chunks extracted per article

WIKI_TOPICS = [
    "Climate change", "World War II", "Machine learning",
    "Solar system", "Renaissance", "Ancient Rome", "Psychology",
    "Jazz music", "Evolution", "Quantum mechanics",
    "French Revolution", "Buddhism", "Apollo program",
    "Roman Empire", "History of the Internet", "Great Depression",
    "Cold War", "Human migration", "Plate tectonics", "DNA",
    "Black hole", "William Shakespeare", "Leonardo da Vinci",
    "Albert Einstein", "Industrial Revolution", "Ottoman Empire",
    "Silk Road", "Democracy", "Olympic Games", "Periodic table",
    "Magna Carta", "Enlightenment", "Baroque music",
    "Human anatomy", "Artificial intelligence", "Cryptocurrency",
    "Photography history", "Roman Catholic Church", "Amazon River",
    "Ancient Egypt", "Byzantine Empire", "Colonialism",
    "History of medicine", "Impressionism", "Nuclear physics",
    "Romanticism", "Stoicism",
]

# ─────────────────────────────────────────────────────────────────
#  WAYBACK MACHINE
# ─────────────────────────────────────────────────────────────────

WAYBACK_CDX_BASE   = "http://web.archive.org/cdx/search/cdx"
WAYBACK_FETCH_BASE = "http://web.archive.org/web"
WAYBACK_BEFORE_TS  = "20200101"    # CDX API timestamp format YYYYMMDD

# Domains to sample archived blog/article pages from
WAYBACK_DOMAINS = [
    "blogspot.com", "wordpress.com", "livejournal.com",
    "salon.com", "slate.com", "theatlantic.com",
    "arstechnica.com", "smashingmagazine.com",
    "lifehacker.com", "gizmodo.com", "io9.com",
    "scienceblogs.com", "typepad.com",
    "medium.com", "xanga.com",
]

WAYBACK_PAGES_PER_DOMAIN = 20     # CDX results to try per domain

# ─────────────────────────────────────────────────────────────────
#  PROJECT GUTENBERG  (Gutendex public API)
# ─────────────────────────────────────────────────────────────────

#GUTENDEX_API  = "https://gutendex.com/books"
GUTENBERG_CHUNK_WORDS = 180       # Words per extracted paragraph chunk
GUTENBERG_MAX_BOOKS   = 20
GUTENBERG_GENRES = [
    "fiction", "history", "philosophy", "science", "adventure",
]

# ─────────────────────────────────────────────────────────────────
#  AMAZON  (manual HTML import + optional direct scraping)
# ─────────────────────────────────────────────────────────────────

AMAZON_HTML_IMPORT_DIR = "amazon_html_exports"   # Drop saved HTML files here

# Optional direct scraping (fragile — expect blocks without proxy rotation)
AMAZON_SCRAPE_ENABLED = False
AMAZON_ASINS = [
    "B08N5WRWNW", "B07XJ8C8F7", "B09B8RVKGW",
    "B07FZ8S74R", "B00FLYWNYQ", "B074W9TM5J",
]

# ─────────────────────────────────────────────────────────────────
#  LOGGING
# ─────────────────────────────────────────────────────────────────

LOG_LEVEL = "INFO"    # DEBUG | INFO | WARNING | ERROR
LOG_FILE  = "pipeline.log"
