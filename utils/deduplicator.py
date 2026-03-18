"""
utils/deduplicator.py — Exact and near-duplicate detection via text hashing.
"""

import hashlib


class Deduplicator:
    """
    Maintains a set of MD5 hashes of seen texts.
    Also catches near-duplicates using a normalised prefix hash.
    """

    def __init__(self):
        self._exact_hashes: set[str] = set()
        self._prefix_hashes: set[str] = set()   # First 120 chars, normalised

    def _exact_hash(self, text: str) -> str:
        return hashlib.md5(text.strip().encode("utf-8")).hexdigest()

    def _prefix_hash(self, text: str) -> str:
        """Hash the first 120 characters (normalised) to catch near-duplicates."""
        prefix = " ".join(text.strip().lower().split())[:120]
        return hashlib.md5(prefix.encode("utf-8")).hexdigest()

    def load_existing(self, existing_texts: list[str]) -> None:
        """Populate the deduplicator from texts already in the CSV."""
        for text in existing_texts:
            if text:
                self._exact_hashes.add(self._exact_hash(text))
                self._prefix_hashes.add(self._prefix_hash(text))

    def is_duplicate(self, text: str) -> bool:
        """Return True if this text (or a near-duplicate) has been seen before."""
        if not text:
            return True
        return (
            self._exact_hash(text) in self._exact_hashes
            or self._prefix_hash(text) in self._prefix_hashes
        )

    def register(self, text: str) -> str:
        """Mark text as seen and return its MD5 hash."""
        h = self._exact_hash(text)
        self._exact_hashes.add(h)
        self._prefix_hashes.add(self._prefix_hash(text))
        return h

    @property
    def size(self) -> int:
        return len(self._exact_hashes)
