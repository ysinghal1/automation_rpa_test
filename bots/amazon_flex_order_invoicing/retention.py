"""
Downloads and logs retention: keep only main output file (last 7 days), day-wise logs (last 7 days).
"""
import logging
import time
from datetime import datetime
from pathlib import Path

from config import DOWNLOAD_DIR, LOGS_DIR, MAIN_OUTPUT_PATTERN, RETENTION_DAYS

logger = logging.getLogger(__name__)


def setup_day_log_file():
    """
    Create logs/ directory and add a FileHandler for today's log file (logs/YYYY-MM-DD.log).
    Call once at startup from main.py.
    """
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    today = datetime.now().strftime("%Y-%m-%d")
    log_file = LOGS_DIR / f"{today}.log"
    handler = logging.FileHandler(log_file, encoding="utf-8")
    handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s [%(levelname)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    handler.setLevel(logging.DEBUG)
    root = logging.getLogger()
    root.addHandler(handler)
    logger.info("Log file: %s", log_file.resolve())
    return log_file


def _is_main_output_file(path: Path) -> bool:
    """True if path is the main expected output (sellerflex-*.csv)."""
    return path.is_file() and path.name.startswith("sellerflex-") and path.name.endswith(".csv")


def cleanup_downloads_folder(keep_days: int = RETENTION_DAYS):
    """
    In downloads folder:
    - Delete all files that are NOT the main output (sellerflex-*.csv).
    - Keep only main output files from the last keep_days days; delete older ones.
    """
    if not DOWNLOAD_DIR.exists():
        return
    cutoff = time.time() - (keep_days * 24 * 3600)
    deleted_count = 0
    for f in DOWNLOAD_DIR.iterdir():
        if not f.is_file():
            continue
        if _is_main_output_file(f):
            if f.stat().st_mtime < cutoff:
                try:
                    f.unlink()
                    deleted_count += 1
                    logger.info("Removed old output (older than %d days): %s", keep_days, f.name)
                except OSError as e:
                    logger.warning("Could not remove %s: %s", f, e)
        else:
            try:
                f.unlink()
                deleted_count += 1
                logger.info("Removed from downloads: %s", f.name)
            except OSError as e:
                logger.warning("Could not remove %s: %s", f, e)
    if deleted_count:
        logger.info("Downloads cleanup: %d file(s) removed. Kept only %s from last %d days.", deleted_count, MAIN_OUTPUT_PATTERN, keep_days)
    else:
        logger.info("Downloads folder: nothing to remove (only %s from last %d days kept).", MAIN_OUTPUT_PATTERN, keep_days)


def cleanup_logs_folder(keep_days: int = RETENTION_DAYS):
    """Delete log files in logs/ older than keep_days."""
    if not LOGS_DIR.exists():
        return
    cutoff = time.time() - (keep_days * 24 * 3600)
    deleted = 0
    for f in LOGS_DIR.iterdir():
        if f.is_file() and f.suffix == ".log" and f.stat().st_mtime < cutoff:
            try:
                f.unlink()
                deleted += 1
                logger.info("Removed old log: %s", f.name)
            except OSError as e:
                logger.warning("Could not remove %s: %s", f, e)
    if deleted:
        logger.info("Logs cleanup: %d old log file(s) removed (kept last %d days).", deleted, keep_days)
