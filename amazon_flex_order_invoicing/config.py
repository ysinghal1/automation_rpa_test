"""
Paths and retention settings for downloads and logs.
"""
from pathlib import Path

# Base directories
DOWNLOAD_DIR = Path("./downloads")
LOGS_DIR = Path("./logs")

# Main output file pattern (final expected file)
MAIN_OUTPUT_PATTERN = "sellerflex-*.csv"

# Retention: keep files for this many days
RETENTION_DAYS = 7
