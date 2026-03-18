"""
utils/logger.py — Centralised logging setup used by all modules.
"""

import logging
import sys


def get_logger(name: str) -> logging.Logger:
    """Return a named logger with console + file handlers."""
    import config  # imported here to avoid circular issues at startup

    logger = logging.getLogger(name)
    if logger.handlers:
        return logger   # Already configured (idempotent)

    level = getattr(logging, config.LOG_LEVEL, logging.INFO)
    logger.setLevel(level)

    fmt = logging.Formatter(
        "%(asctime)s  [%(levelname)s]  %(name)s — %(message)s",
        datefmt="%H:%M:%S",
    )

    # Console handler
    ch = logging.StreamHandler(sys.stdout)
    ch.setFormatter(fmt)
    logger.addHandler(ch)

    # File handler
    fh = logging.FileHandler(config.LOG_FILE, encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    return logger
