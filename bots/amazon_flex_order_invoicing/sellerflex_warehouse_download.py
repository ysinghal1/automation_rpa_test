#!/usr/bin/env python3
"""
Seller Flex - Customer Order reports downloader for multiple warehouses.

Uses Playwright (Sync API) to:
- Loop through configured warehouses
- Select each warehouse on Seller Flex Orders page
- Request "Customer order" report for last 30 days
- Wait for generation and download CSV per warehouse
- Add warehouse_code column to each file, then merge into one final CSV
- Enrich with Seller Central data (Pincode from ship-postal-code via order ID join)

Designed for AWS EC2 Linux, supports headless mode.
"""

import argparse
import logging
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

from enrich_sellerflex import filter_csv_exsd_today

# Warehouse mapping: display code -> facility code (script uses keys for dropdown and filenames)
WAREHOUSE_MAP = {
    "HNAP": "UP20FA",
    "RWOE": "MH03FA",
    "KWZS": "WB07FA",
    "YSRK": "KA13FA",
    "REMM": "TG04FA",
    "RER6": "RJ04FA",
    "RER7": "PB02FA",
    "RER8": "GJ01FA",
    "REMJ": "MH02FA",
    "REMF": "TN02FA",
    "KWK9": "GJ01FA",
}

SELLERFLEX_ORDERS_URL = "https://sellerflex.amazon.in/orders/all"
DOWNLOAD_DIR = Path("./downloads")
POLL_INTERVAL_SEC = 10
MAX_WAIT_SEC = 600  # 10 minutes
MAX_RETRIES = 2

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


def _date_display_variants(dt: datetime) -> list[str]:
    """Seller Flex table text may use zero-padded or unpadded day (e.g. 06 vs 6)."""
    padded = dt.strftime("%d %b %Y")
    unpadded = f"{dt.day} {dt.strftime('%b')} {dt.year}"
    return list(dict.fromkeys([padded, unpadded]))


def _row_matches_customer_order_report(row_text: str, start_dt: datetime, end_dt: datetime) -> bool:
    if "Customer Order" not in row_text:
        return False
    norm = " ".join(row_text.split())
    start_ok = any(s in norm for s in _date_display_variants(start_dt))
    end_ok = any(e in norm for e in _date_display_variants(end_dt))
    return start_ok and end_ok


def _find_customer_order_download_link(page, start_dt: datetime, end_dt: datetime):
    """
    Walk each [data-testid=download-link], resolve the table row via ancestor tr,
    and return the link when the row matches Customer Order + date range.
    """
    links = page.locator('[data-testid="download-link"]')
    n = links.count()
    for i in range(n):
        link = links.nth(i)
        try:
            row = link.locator("xpath=ancestor::tr[1]")
            if row.count() == 0:
                row = link.locator("xpath=ancestor::*[@role='row'][1]")
            if row.count() == 0:
                continue
            row_text = row.first.inner_text()
        except Exception:
            continue
        if not _row_matches_customer_order_report(row_text, start_dt, end_dt):
            continue
        if "In Progress" in row_text or "Generating" in row_text:
            continue
        try:
            if link.is_visible():
                return link
        except Exception:
            continue
    return None


def ensure_downloads_dir():
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    logger.info("Download directory ready: %s", DOWNLOAD_DIR.resolve())


def add_warehouse_column(file_path: str | Path, warehouse: str) -> None:
    """
    STEP 14: Add WarehouseCode column to downloaded CSV.
    warehouse is the key (e.g. HNAP); column value is WAREHOUSE_MAP[warehouse] (e.g. UP20FA).
    """
    path = Path(file_path)
    if not path.exists():
        logger.warning("[%s] File not found for warehouse column: %s", warehouse, path)
        return
    try:
        df = pd.read_csv(path)
        df["WarehouseCode"] = WAREHOUSE_MAP[warehouse]
        df.to_csv(path, index=False)
        logger.info("[%s] STEP: Added WarehouseCode column (%s)", warehouse, WAREHOUSE_MAP[warehouse])
    except Exception as e:
        logger.exception("[%s] Failed to add warehouse_code column: %s", warehouse, e)


def download_sellerflex_orders(page, warehouse_code: str) -> str | None:
    """
    For a single warehouse: select it, open download modal, set last 30 days,
    submit, wait for report, download and save. Returns path to saved file or None.
    """
    today = datetime.today()
    start_date = today - timedelta(days=30)
    start_str = start_date.strftime("%m/%d/%Y")
    end_str = today.strftime("%m/%d/%Y")

    logger.info("[%s] STEP: Select warehouse", warehouse_code)
    try:
        page.click("#awui-masthead-warehouse-dropdown", timeout=15000)
        page.wait_for_timeout(500)
        combobox = page.locator('input[role="combobox"]').first
        combobox.click()
        combobox.clear()
        combobox.fill(warehouse_code)
        page.keyboard.press("Enter")

        # wait for warehouse change
        page.wait_for_load_state("networkidle", timeout=30000)

        # Seller Flex sometimes redirects to dashboard after warehouse switch
        logger.info("[%s] Navigating back to All Orders page", warehouse_code)

        page.goto(SELLERFLEX_ORDERS_URL, wait_until="networkidle", timeout=60000)

        page.wait_for_selector("#awui-masthead-warehouse-dropdown", state="visible", timeout=20000)
    except PlaywrightTimeoutError as e:
        logger.error("[%s] Warehouse dropdown failed: %s", warehouse_code, e)
        return None

    logger.info("[%s] STEP: Open download modal", warehouse_code)
    try:
        page.click('button[data-testid="download-button"]', timeout=15000)
    except PlaywrightTimeoutError as e:
        logger.error("[%s] Download button not found: %s", warehouse_code, e)
        return None

    logger.info("[%s] STEP: Wait for download modal", warehouse_code)
    try:
        page.wait_for_selector(
            'fieldset[data-testid="download-modal-date-range-picker"]',
            state="visible",
            timeout=10000,
        )
    except PlaywrightTimeoutError as e:
        logger.error("[%s] Download modal did not appear: %s", warehouse_code, e)
        return None

    logger.info("[%s] STEP: Set date range (last 30 days)", warehouse_code)
    try:
        inputs = page.locator(
            'fieldset[data-testid="download-modal-date-range-picker"] input'
        )
        inputs.nth(0).click()
        inputs.nth(0).click()
        inputs.nth(0).press("Control+A")
        inputs.nth(0).fill(start_str)
        page.keyboard.press("Enter")

        # Set end date
        inputs.nth(1).click()
        inputs.nth(1).fill(end_str)
        page.keyboard.press("Enter")

        page.wait_for_timeout(500)
    except Exception as e:
        logger.error("[%s] Date range fill failed: %s", warehouse_code, e)
        return None

    logger.info("[%s] STEP: Submit report request", warehouse_code)

    try:
        page.click('button[data-testid="download-modal-submit-button"]', timeout=10000)

        # Wait a moment to allow redirect
        page.wait_for_timeout(3000)

        current_url = page.url

        # Sometimes SellerFlex does not redirect automatically
        if "/downloads" not in current_url:
            logger.info("[%s] Redirect to downloads page manually", warehouse_code)
            page.goto(
                "https://sellerflex.amazon.in/downloads",
                wait_until="networkidle",
                timeout=60000
            )

    except PlaywrightTimeoutError as e:
        logger.error("[%s] Submit failed: %s", warehouse_code, e)
        return None

    logger.info("[%s] STEP: Wait for downloads table and locate report row", warehouse_code)
    try:
        # Table may be classic <table> or cells with data-testid downloads-table-cell-*
        page.wait_for_selector(
            "table tbody tr, [data-testid^='downloads-table-cell'], [data-testid='download-link']",
            state="visible",
            timeout=45000,
        )
    except PlaywrightTimeoutError:
        logger.error("[%s] Downloads table did not appear", warehouse_code)
        return None

    start = time.time()
    download_btn = None

    while (time.time() - start) < MAX_WAIT_SEC:
        try:
            # Prefer rows that contain a download control (matches current Seller Flex markup)
            row_locators = [
                page.locator("table tbody tr"),
                page.locator('[role="row"]'),
            ]
            rows = []
            for loc in row_locators:
                try:
                    n = loc.count()
                    if n > 0:
                        rows = [loc.nth(i) for i in range(n)]
                        break
                except Exception:
                    continue

            for row in rows:
                try:
                    row_text = row.inner_text()
                except Exception:
                    continue

                if not _row_matches_customer_order_report(row_text, start_date, today):
                    continue

                if "In Progress" in row_text or "Generating" in row_text:
                    logger.info("[%s] Report still generating", warehouse_code)
                    continue

                prim = row.locator('[data-testid="download-link"]')
                if prim.count() > 0:
                    candidate = prim.first
                else:
                    candidate = row.locator('a:has-text("Download")').first
                try:
                    if candidate.is_visible():
                        download_btn = candidate
                        logger.info("[%s] Download link found", warehouse_code)
                        break
                except Exception:
                    continue

            if not download_btn:
                download_btn = _find_customer_order_download_link(page, start_date, today)
                if download_btn:
                    logger.info("[%s] Download link found (via download-link scan)", warehouse_code)

            if download_btn:
                break

        except Exception as e:
            logger.warning("[%s] Scan downloads table: %s", warehouse_code, e)

        elapsed = int(time.time() - start)
        logger.info("[%s] Waiting for report... (%ss)", warehouse_code, elapsed)

        page.reload(wait_until="networkidle")
        time.sleep(POLL_INTERVAL_SEC)

    if not download_btn:
        logger.error("[%s] Timeout waiting for report (max %ss)", warehouse_code, MAX_WAIT_SEC)
        return None

    logger.info("[%s] STEP: Download file", warehouse_code)
    try:
        with page.expect_download(timeout=60000) as download_info:
            download_btn.click()
        download = download_info.value
        suggested = download.suggested_filename or "report.csv"
        if not suggested.lower().endswith(".csv"):
            suggested = suggested + ".csv"
        target_name = f"sellerflex_orders_{warehouse_code}.csv"
        target_path = DOWNLOAD_DIR / target_name
        download.save_as(target_path)
        path_str = str(target_path.resolve())
        logger.info("[%s] STEP: Saved to %s", warehouse_code, path_str)
        add_warehouse_column(path_str, warehouse_code)
        return path_str
    except PlaywrightTimeoutError as e:
        logger.error("[%s] Download timeout: %s", warehouse_code, e)
        return None
    except Exception as e:
        logger.exception("[%s] Download failed: %s", warehouse_code, e)
        return None


def merge_sellerflex_files(output_path: Path, file_paths: list[str] | None = None) -> None:
    """
    STEP 15–17: Combine sellerflex_orders_*.csv into one file.
    If file_paths is given, merge only those; otherwise all sellerflex_orders_*.csv in ./downloads/.
    Final filename: sellerflex-<startdate>_<enddate>.csv (MM-DD-YYYY).
    """
    if file_paths:
        files = [Path(p) for p in file_paths if Path(p).exists()]
    else:
        files = sorted(DOWNLOAD_DIR.glob("sellerflex_orders_*.csv"))
    if not files:
        logger.warning("No sellerflex_orders_*.csv files to merge")
        return
    try:
        df_list = [pd.read_csv(f) for f in files]
        combined_df = pd.concat(df_list, ignore_index=True)
        combined_df.to_csv(output_path, index=False)
        logger.info("STEP: Merged %d files -> %s", len(files), output_path.resolve())
        print(f"\nFinal file: {output_path.resolve()}")
    except Exception as e:
        logger.exception("Merge failed: %s", e)


def find_seller_central_report() -> Path | None:
    """Find Seller Central All Orders report in ./downloads/ (allorders_*.csv)."""
    candidates = sorted(DOWNLOAD_DIR.glob("allorders_*.csv"), key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0] if candidates else None


def enrich_sellerflex_with_central(sellerflex_path: Path, central_path: Path) -> bool:
    """
    STEP 20–28: Enrich Seller Flex dataset with Seller Central Pincode.
    Join on amazon-order-id = Customer Order ID; add Pincode from ship-postal-code.
    Missing matches get blank Pincode. Overwrites sellerflex_path.
    """
    logger.info("STEP: Enrich Seller Flex with Seller Central (Pincode)")
    try:
        central_df = pd.read_csv(central_path)
        flex_df = pd.read_csv(sellerflex_path)
    except Exception as e:
        logger.exception("Failed to load datasets: %s", e)
        return False

    required_central = {"amazon-order-id", "ship-postal-code"}
    if not required_central.issubset(central_df.columns):
        missing = required_central - set(central_df.columns)
        logger.error("Seller Central file missing columns: %s", missing)
        return False
    if "Customer Order ID" not in flex_df.columns:
        logger.error("Seller Flex file missing column: Customer Order ID")
        return False

    try:
        merged_df = flex_df.merge(
            central_df[["amazon-order-id", "ship-postal-code"]],
            left_on="Customer Order ID",
            right_on="amazon-order-id",
            how="left",
        )
        merged_df.rename(columns={"ship-postal-code": "Pincode"}, inplace=True)
        merged_df.drop(columns=["amazon-order-id"], inplace=True)
        merged_df["Pincode"] = merged_df["Pincode"].fillna("").astype(str)
        merged_df.to_csv(sellerflex_path, index=False)
        logger.info("STEP: Enrichment complete; Pincode added, saved to %s", sellerflex_path)
        return True
    except Exception as e:
        logger.exception("Enrichment failed: %s", e)
        return False


def apply_msku_mapping(
    sellerflex_csv_path: str | Path,
    mapping_csv_path: str | Path | None = None,
) -> bool:
    """
    Replace MSKU column in the Seller Flex dataset using sku_mapping.csv.
    Matches MSKU to seller-sku; replaces with new sku code. Unmatched values stay unchanged.
    Saves back to the same file. No columns are removed.
    Uses low_memory=False for large files (100k+ rows). Returns True on success.
    """
    path = Path(sellerflex_csv_path)
    if not path.exists():
        logger.warning("Seller Flex file not found for MSKU mapping: %s", path)
        return False
    map_path = Path(mapping_csv_path) if mapping_csv_path else (Path(__file__).parent / "sku_mapping.csv")
    if not map_path.exists():
        logger.warning("SKU mapping file not found: %s; skipping MSKU mapping.", map_path)
        return True
    try:
        df = pd.read_csv(path, low_memory=False)
        if "MSKU" not in df.columns:
            logger.warning("MSKU column not found in %s; skipping mapping.", path)
            return True
        mapping_df = pd.read_csv(map_path, low_memory=False)
        if "seller-sku" not in mapping_df.columns or "new sku code" not in mapping_df.columns:
            logger.error("sku_mapping.csv must have columns 'seller-sku' and 'new sku code'.")
            return False
        # Build seller-sku -> new sku code (string for consistent types)
        mapping = dict(
            zip(
                mapping_df["seller-sku"].astype(str),
                mapping_df["new sku code"].astype(str),
            )
        )
        # Replace only where we have a match; keep original otherwise
        df["MSKU"] = df["MSKU"].map(mapping).fillna(df["MSKU"])
        df.to_csv(path, index=False)
        logger.info("Applied MSKU mapping to %s", path)
        return True
    except Exception as e:
        logger.exception("MSKU mapping failed: %s", e)
        return False


def cleanup_intermediate_files(file_paths: list[str] | None = None) -> None:
    """STEP 19: Delete per-warehouse sellerflex_orders_*.csv after merge."""
    if file_paths:
        paths = [Path(p) for p in file_paths]
    else:
        paths = list(DOWNLOAD_DIR.glob("sellerflex_orders_*.csv"))
    for path in paths:
        if not path.exists():
            continue
        try:
            path.unlink()
            logger.info("Removed intermediate file: %s", path.name)
        except OSError as e:
            logger.warning("Could not remove %s: %s", path, e)


def run_warehouse_with_retry(page, warehouse_code: str) -> str | None:
    """Run download for one warehouse with retries. Returns file path or None."""
    for attempt in range(1, MAX_RETRIES + 1):
        logger.info("[%s] Attempt %d/%d", warehouse_code, attempt, MAX_RETRIES)
        result = download_sellerflex_orders(page, warehouse_code)
        if result:
            return result
        if attempt < MAX_RETRIES:
            logger.warning("[%s] Retrying...", warehouse_code)
            page.goto(SELLERFLEX_ORDERS_URL, wait_until="networkidle", timeout=60000)
            page.wait_for_timeout(2000)
    return None


def run_sellerflex(
    *,
    warehouses: list[str] | None = None,
    headless: bool = True,
    cleanup: bool = False,
    central_file: Path | None = None,
    no_enrich: bool = False,
    no_screenshot: bool = False,
) -> tuple[bool, Path | None]:
    """
    Run the full Seller Flex pipeline: download per warehouse, merge, optionally enrich.
    Returns (all_warehouses_success, output_file_path or None).
    """
    warehouses = warehouses or list(WAREHOUSE_MAP)
    invalid = [w for w in warehouses if w not in WAREHOUSE_MAP]
    if invalid:
        logger.error("Unknown warehouse codes: %s. Valid: %s", invalid, list(WAREHOUSE_MAP))
        return (False, None)

    logger.info("Seller Flex: starting for %d warehouse(s): %s", len(warehouses), warehouses)
    ensure_downloads_dir()
    results = {}

    from amazon_auth import create_authenticated_context

    with sync_playwright() as p:
        context, page = create_authenticated_context(
            p,
            email="anita@kent.co.in",
            password="Aug@2023",
            check_url=SELLERFLEX_ORDERS_URL,
            headless=headless,
            accept_downloads=True,
            screenshot_on_fail=not no_screenshot,
        )

        try:
            logger.info("STEP: Verifying Seller Flex Orders page")
            # Auth already navigated to the URL; ensure warehouse dropdown is ready
            try:
                page.wait_for_selector("#awui-masthead-warehouse-dropdown", state="visible", timeout=15000)
            except PlaywrightTimeoutError:
                # Re-navigate in case auth landed on a different page
                page.goto(SELLERFLEX_ORDERS_URL, wait_until="networkidle", timeout=60000)
                page.wait_for_selector("#awui-masthead-warehouse-dropdown", state="visible", timeout=30000)
            logger.info("Seller Flex Orders page loaded")

            for warehouse_code in warehouses:
                try:
                    path = run_warehouse_with_retry(page, warehouse_code)
                    results[warehouse_code] = path
                    if path:
                        page.goto(SELLERFLEX_ORDERS_URL, wait_until="networkidle", timeout=60000)
                        page.wait_for_timeout(1500)
                except Exception as e:
                    logger.exception("[%s] Unexpected error: %s", warehouse_code, e)
                    results[warehouse_code] = None
                    if not no_screenshot:
                        try:
                            page.screenshot(path=DOWNLOAD_DIR / f"failure_{warehouse_code}.png")
                        except Exception:
                            pass

        except PlaywrightTimeoutError as e:
            logger.error("Page load timeout: %s", e)
            if not no_screenshot:
                try:
                    page.screenshot(path=DOWNLOAD_DIR / "failure_screenshot.png")
                except Exception:
                    pass
        except Exception as e:
            logger.exception("Fatal error: %s", e)
            if not no_screenshot:
                try:
                    page.screenshot(path=DOWNLOAD_DIR / "failure_screenshot.png")
                except Exception:
                    pass
        finally:
            context.close()

    success = sum(1 for v in results.values() if v)
    logger.info("Done: %d/%d warehouses downloaded", success, len(results))
    for code, path in results.items():
        status = path if path else "FAILED"
        print(f"  {code}: {status}")

    today = datetime.today()
    start_date = today - timedelta(days=30)
    start_str = start_date.strftime("%m-%d-%Y")
    end_str = today.strftime("%m-%d-%Y")
    start_table = start_date.strftime("%d %b %Y")
    end_table = today.strftime("%d %b %Y")
    output_file = DOWNLOAD_DIR / f"sellerflex-{start_str}_{end_str}.csv"

    if success > 0:
        successful_paths = [p for p in results.values() if p]
        merge_sellerflex_files(output_file, file_paths=successful_paths)
        if cleanup:
            cleanup_intermediate_files(file_paths=successful_paths)

        if not no_enrich:
            central_path = central_file or find_seller_central_report()
            if central_path and central_path.exists():
                enrich_sellerflex_with_central(output_file, central_path)
            else:
                logger.warning(
                    "Seller Central report not found; run with --central-file PATH or place allorders_*.csv in ./downloads/"
                )
        apply_msku_mapping(output_file)
        filter_csv_exsd_today(output_file)

    all_ok = success == len(results)
    return (all_ok, output_file if success > 0 else None)


def main():
    parser = argparse.ArgumentParser(
        description="Download Seller Flex Customer Order reports for all configured warehouses."
    )
    parser.add_argument(
        "--warehouses",
        nargs="+",
        default=list(WAREHOUSE_MAP),
        help="Warehouse codes to process (default: all in WAREHOUSE_MAP)",
    )
    parser.add_argument(
        "--no-headless",
        action="store_true",
        help="Run browser with UI",
    )
    parser.add_argument(
        "--no-screenshot",
        action="store_true",
        help="Do not save screenshot on failure",
    )
    parser.add_argument(
        "--cleanup",
        action="store_true",
        help="Delete intermediate sellerflex_orders_*.csv after merging",
    )
    parser.add_argument(
        "--central-file",
        type=Path,
        default=None,
        metavar="PATH",
        help="Seller Central All Orders CSV (default: look for allorders_*.csv in ./downloads/)",
    )
    parser.add_argument(
        "--no-enrich",
        action="store_true",
        help="Skip enriching Seller Flex with Seller Central Pincode",
    )
    args = parser.parse_args()

    all_ok, _ = run_sellerflex(
        warehouses=args.warehouses,
        headless=not args.no_headless,
        cleanup=args.cleanup,
        central_file=args.central_file,
        no_enrich=args.no_enrich,
        no_screenshot=args.no_screenshot,
    )
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
