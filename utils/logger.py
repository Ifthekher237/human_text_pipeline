"""
utils/logger.py — Centralised logging setup for the pipeline.
"""

import logging
import os


def setup_logging(level: str = "INFO", log_file: str = "pipeline.log") -> None:
    """
    Configure root logger with:
      - Console handler (stdout)
      - File handler (log_file)
    Call this once at the start of main.py.
    """
    numeric_level = getattr(logging, level.upper(), logging.INFO)

    # Root logger
    root = logging.getLogger()
    root.setLevel(numeric_level)

    # Avoid duplicate handlers if called more than once
    if root.handlers:
        root.handlers.clear()

    formatter = logging.Formatter(
        fmt="%(asctime)s  [%(levelname)s]  %(name)s — %(message)s",
        datefmt="%H:%M:%S",
    )

    # Console handler
    console_handler = logging.StreamHandler()
    console_handler.setLevel(numeric_level)
    console_handler.setFormatter(formatter)
    root.addHandler(console_handler)

    # File handler
    try:
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setLevel(numeric_level)
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
    except Exception as exc:
        root.warning(f"Could not create log file '{log_file}': {exc}")


def get_logger(name: str) -> logging.Logger:
    """
    Return a named logger. Call setup_logging() first in main.py.
    Usage: log = get_logger("hackernews")
    """
    return logging.getLogger(name)
