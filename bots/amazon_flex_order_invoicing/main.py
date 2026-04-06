#!/usr/bin/env python3
"""
Amazon Flex Order Invoicing — main pipeline.

Runs 3 steps in order:
  1. amazon_report_download    — Seller Central All Orders report (last 30 days)
  2. sellerflex_warehouse_download — Seller Flex Customer Order reports per warehouse, merge
  3. enrich_sellerflex        — Add Pincode from Seller Central to merged Seller Flex file

Usage:
  python main.py
  python main.py --headless
  python main.py --skip-central   # use existing allorders_*.csv in ./downloads/
  python main.py --skip-flex      # only run step 1
"""

import argparse
import logging
import sys
from pathlib import Path

# Configure logging first so all modules see it (force=True overrides any prior config)
_LOG_FORMAT = "%(asctime)s [%(levelname)s] %(message)s"
_LOG_DATEFMT = "%Y-%m-%d %H:%M:%S"
logging.basicConfig(
    level=logging.INFO,
    format=_LOG_FORMAT,
    datefmt=_LOG_DATEFMT,
    force=True,
    handlers=[logging.StreamHandler(sys.stdout)],
)
root = logging.getLogger()
root.setLevel(logging.INFO)

# Add day-wise log file under logs/ and prune old logs (last 7 days kept)
from config import LOGS_DIR, RETENTION_DAYS
from retention import setup_day_log_file, cleanup_logs_folder, cleanup_downloads_folder

LOGS_DIR.mkdir(parents=True, exist_ok=True)
setup_day_log_file()
cleanup_logs_folder(keep_days=RETENTION_DAYS)

logger = logging.getLogger(__name__)


def main():
    parser = argparse.ArgumentParser(
        description="Run full pipeline: (1) Seller Central All Orders, (2) Seller Flex warehouse reports + merge, (3) Enrich with Pincode."
    )
    parser.add_argument("--email", default=None, help="Seller Central email")
    parser.add_argument("--password", default=None, help="Seller Central password")
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run browser in headless mode (default: False = browser visible, for OTP)",
    )
    parser.add_argument("--no-screenshot", action="store_true", help="Do not save screenshots on failure")
    parser.add_argument("--cleanup", action="store_true", help="Delete intermediate sellerflex_orders_*.csv after merge")
    parser.add_argument(
        "--no-enrich",
        action="store_true",
        help="Skip step 3 (enrich with Pincode)",
    )
    parser.add_argument(
        "--skip-central",
        action="store_true",
        help="Skip step 1; use existing allorders_*.csv in ./downloads/",
    )
    parser.add_argument(
        "--skip-flex",
        action="store_true",
        help="Only run step 1 (Seller Central); skip steps 2 and 3",
    )
    parser.add_argument(
        "--warehouses",
        nargs="+",
        default=None,
        help="Warehouse codes for step 2 (default: all). Ignored if --skip-flex.",
    )
    args = parser.parse_args()

    from amazon_report_download import run as run_central, DEFAULT_EMAIL, DEFAULT_PASSWORD
    from sellerflex_warehouse_download import run_sellerflex, apply_msku_mapping, WAREHOUSE_MAP, DOWNLOAD_DIR
    from enrich_sellerflex import filter_csv_exsd_today, run as run_enrich

    email = args.email or DEFAULT_EMAIL
    password = args.password or DEFAULT_PASSWORD
    headless = args.headless  # default False = browser visible
    warehouses = args.warehouses or list(WAREHOUSE_MAP)

    logger.info("Pipeline started. headless=%s", headless)
    central_path = None

    # ——— Step 1: Amazon Report Download (Seller Central All Orders) ———
    if not args.skip_central:
        logger.info("========================================")
        logger.info("STEP 1: amazon_report_download")
        logger.info("========================================")
        central_path = run_central(
            email=email,
            password=password,
            headless=headless,
            screenshot_on_fail=not args.no_screenshot,
        )
        if not central_path:
            logger.error("Step 1 failed: Seller Central download failed. Exiting.")
            sys.exit(1)
        central_path = Path(central_path)
        logger.info("Step 1 done. File: %s", central_path.resolve())
    else:
        candidates = sorted(
            DOWNLOAD_DIR.glob("allorders_*.csv"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if candidates:
            central_path = candidates[0]
            logger.info("Skipping step 1. Using existing: %s", central_path)
        else:
            logger.warning("--skip-central set but no allorders_*.csv in ./downloads/")

    if args.skip_flex:
        logger.info("--skip-flex: steps 2 and 3 skipped.")
        sys.exit(0)

    # ——— Step 2: Seller Flex warehouse download + merge ———
    logger.info("========================================")
    logger.info("STEP 2: sellerflex_warehouse_download")
    logger.info("========================================")
    all_ok, flex_path = run_sellerflex(
        warehouses=warehouses,
        headless=headless,
        cleanup=args.cleanup,
        central_file=None,  # step 3 will do enrichment
        no_enrich=True,
        no_screenshot=args.no_screenshot,
    )
    if not flex_path:
        logger.error("Step 2 failed: no Seller Flex output file. Exiting.")
        sys.exit(1)
    logger.info("Step 2 done. Merged file: %s", flex_path.resolve())

    # ——— Step 3: Enrich Seller Flex with Pincode (from Seller Central) ———
    if args.no_enrich:
        logger.info("--no-enrich: step 3 skipped.")
    else:
        logger.info("========================================")
        logger.info("STEP 3: enrich_sellerflex (add Pincode)")
        logger.info("========================================")
        if not central_path or not central_path.exists():
            logger.warning("Step 3 skipped: no Seller Central file for enrichment.")
        else:
            if run_enrich(flex_path, central_path):
                logger.info("Step 3 done. Enriched file: %s", Path(flex_path).resolve())
            else:
                logger.error("Step 3 failed: enrichment error.")

    # Apply MSKU mapping to final dataset (after merge and optional enrich)
    apply_msku_mapping(flex_path)
    # Final file: only rows whose ExSD calendar date is today (local machine date)
    filter_csv_exsd_today(flex_path)

    logger.info("========================================")
    logger.info("Pipeline finished.")
    logger.info("========================================")
    if flex_path:
        print("\nFinal Seller Flex dataset:", Path(flex_path).resolve())

    # Keep only main output file (sellerflex-*.csv) in downloads; retain last 7 days only
    logger.info("Cleaning downloads folder (keep only %s, last %d days).", "sellerflex-*.csv", RETENTION_DAYS)
    cleanup_downloads_folder(keep_days=RETENTION_DAYS)

    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
