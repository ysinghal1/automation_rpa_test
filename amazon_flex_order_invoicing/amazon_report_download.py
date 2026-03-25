#!/usr/bin/env python3
"""
Amazon Seller Central Report Central - All Orders Report Downloader

Uses Playwright (Sync API) to:
- Log in to Amazon Seller Central
- Navigate to Report Central and request "All Orders" report (last 30 days)
- Wait for report generation and download the CSV

Designed for AWS EC2 Linux, supports headless mode.
"""

import argparse
import logging
import sys
import time
from pathlib import Path
import csv

from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

# Configuration
REPORT_CENTRAL_URL = "https://sellercentral.amazon.in/reportcentral/"
DEFAULT_EMAIL = "anita@kent.co.in"
DEFAULT_PASSWORD = "Aug@2023"
POLL_INTERVAL_SEC = 10
MAX_WAIT_SEC = 600  # 10 minutes
DOWNLOAD_DIR = Path("./downloads")

# Logging setup
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


def ensure_downloads_dir():
    """Ensure ./downloads directory exists."""
    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    logger.info("Download directory ready: %s", DOWNLOAD_DIR.resolve())


def step_open_report_central(page, context):
    """STEP 1: Open Report Central and detect login/account pages."""

    logger.info("STEP 1: Opening Report Central...")

    page.goto(REPORT_CENTRAL_URL, wait_until="domcontentloaded", timeout=60000)

    # Wait briefly for page state
    page.wait_for_timeout(3000)

    logger.info("STEP 1: Checking page state...")

    # Account selection page
    if page.locator("text=Select an account").count() > 0:
        logger.info("Account selection page detected.")

        page.locator("span.full-page-account-switcher-account-label:has-text('India')").click()
        page.locator('[data-test="confirm-selection"]').click()

        page.wait_for_load_state("networkidle")

        logger.info("Account selected.")

    # Login page
    elif page.locator("#ap_email").count() > 0:
        logger.info("Login page detected.")

    else:
        logger.info("Already logged in.")

def step_enter_email(page, email):
    """STEP 2: Enter email and click Continue."""
    logger.info("STEP 2: Entering email...")
    page.wait_for_selector("#ap_email", state="visible", timeout=15000)
    page.fill("#ap_email", email)
    page.click("#continue")
    logger.info("STEP 2: Clicked Continue.")


def step_enter_password(page, password, max_attempts=3):
    """STEP 3: Enter password with retry if Amazon shows credential error."""

    logger.info("STEP 3: Entering password...")

    for attempt in range(1, max_attempts + 1):

        page.wait_for_selector("#ap_password", state="visible", timeout=15000)

        page.fill("#ap_password", "")
        page.fill("#ap_password", password)

        page.click("#signInSubmit")

        logger.info("Password submitted (attempt %s)", attempt)

        time.sleep(3)

        # Check if credential error appears
        error_box = page.query_selector("#auth-error-message-box")

        if error_box and error_box.is_visible():
            logger.warning("Amazon reported incorrect credentials. Retrying...")
            continue

        # If OTP page appears, login succeeded
        if page.query_selector("#auth-mfa-otpcode"):
            logger.info("Password accepted. OTP step reached.")
            return

        # Sometimes navigation takes time
        try:
            page.wait_for_selector("#auth-mfa-otpcode", timeout=10000)
            logger.info("Password accepted. OTP step reached.")
            return
        except:
            pass

    raise Exception("Password rejected after multiple attempts.")

def step_otp_verification(page):
    """STEP 4: Wait for user to enter OTP and submit."""

    logger.info("STEP 4: Waiting for OTP entry by user...")

    # Wait for OTP field to appear
    page.wait_for_selector("#auth-mfa-otpcode", state="visible", timeout=30000)

    logger.info("OTP page detected. Waiting for user to complete verification...")

    # Wait until OTP page disappears (user clicked Sign In)
    page.wait_for_selector("#auth-mfa-otpcode", state="detached", timeout=180000)

    # Wait for navigation after login
    page.wait_for_load_state("networkidle", timeout=60000)

    logger.info("OTP verification completed.")


def step_select_account_if_needed(page):
    """Handle 'Select an account' page if it appears."""

    logger.info("Checking if account selection page is present...")

    try:
        page.wait_for_selector("text=Select an account", timeout=5000)

        logger.info("Account selection page detected.")

        # Click India account
        page.locator("span.full-page-account-switcher-account-label:has-text('India')").click()

        # Click Select account button
        page.locator('[data-test="confirm-selection"]').click()

        page.wait_for_timeout(2000)

        logger.info("India account selected.")

    except PlaywrightTimeoutError:
        logger.info("Account selection page not present.")

def step_navigate_all_orders(page):
    """STEP 5: Navigate directly to All Orders report."""

    logger.info("STEP 5: Navigating to All Orders report...")

    page.goto(
        "https://sellercentral.amazon.in/reportcentral/FlatFileAllOrdersReport/1",
        wait_until="networkidle",
        timeout=60000
    )

    logger.info("STEP 5: All Orders report page loaded.")

def step_select_date_range(page):
    """STEP 6: Open date dropdown and select Last 30 days."""
    logger.info("STEP 6: Selecting date range (Last 30 days)...")
    header = page.wait_for_selector(".select-header", state="visible", timeout=15000)
    header.click()
    option = page.wait_for_selector(
        'kat-option[value="30"]',
        state="visible",
        timeout=10000,
    )
    option.click()
    time.sleep(1)  # Allow dropdown to close and UI to update
    logger.info("STEP 6: Date range set to Last 30 days.")


def step_request_download(page):
    """STEP 7: Click Request Download button."""
    logger.info("STEP 7: Requesting report download...")
    btn = page.wait_for_selector(
        'kat-button[label="Request Download"]',
        state="visible",
        timeout=15000,
    )
    btn.click()
    logger.info("STEP 7: Request Download clicked.")

def step_check_existing_report(page):
    """
    Check if a report for ~last 30 days already exists in the table.
    If found and ready → download it.
    If found but still processing → wait for completion.
    If not found → return False so script can request a new report.
    """

    logger.info("Checking if a last 30 days report already exists...")

    rows = page.query_selector_all("kat-table-row")

    if not rows:
        logger.info("No existing reports found.")
        return None

    for row in rows:
        text = row.inner_text()

        # crude check: row contains Order Date and looks like a range
        if "Order Date" in text and "-" in text:

            logger.info("Found possible existing report row:")
            logger.info(text)

            download_btn = row.query_selector('kat-button[label="Download"]')

            if download_btn and download_btn.is_visible():
                logger.info("Existing report already generated. Downloading...")

                with page.expect_download(timeout=60000) as download_info:
                    download_btn.click()

                download = download_info.value
                original_name = download.suggested_filename

                # Save TXT file
                txt_path = DOWNLOAD_DIR / original_name
                download.save_as(txt_path)

                # Convert to CSV
                csv_name = original_name.replace(".txt", ".csv")
                csv_path = DOWNLOAD_DIR / csv_name

                convert_tsv_to_csv(txt_path, csv_path)

                logger.info("Converted report to CSV: %s", csv_path)

                return str(csv_path)

            if "In Progress" in text:
                logger.info("Existing report still generating. Waiting...")
                return "WAIT"

    logger.info("No matching last 30 days report found.")
    return None

def convert_tsv_to_csv(tsv_path, csv_path):
    """Convert tab separated TXT report to CSV."""
    with open(tsv_path, "r", encoding="utf-8") as tsv_file, \
         open(csv_path, "w", newline="", encoding="utf-8") as csv_file:

        reader = csv.reader(tsv_file, delimiter="\t")
        writer = csv.writer(csv_file)

        for row in reader:
            writer.writerow(row)

def step_wait_and_download(page, context):
    """
    STEP 8 & 9: Poll table for completion, click Download, capture file.
    Returns path to downloaded file or None.
    """
    logger.info("STEP 8: Waiting for report generation (poll every %s s, max %s s)...", POLL_INTERVAL_SEC, MAX_WAIT_SEC)
    start = time.time()
    downloaded_path = None

    while (time.time() - start) < MAX_WAIT_SEC:
        try:
            download_btn = page.query_selector('kat-button[label="Download"]')
            if download_btn and download_btn.is_visible():
                logger.info("STEP 8: Download button visible, clicking...")
                with page.expect_download(timeout=60000) as download_info:
                    download_btn.click()
                download = download_info.value
                original_name = download.suggested_filename

                # Save original txt file
                txt_path = DOWNLOAD_DIR / original_name
                download.save_as(txt_path)

                # Create csv filename
                csv_name = original_name.replace(".txt", ".csv")
                csv_path = DOWNLOAD_DIR / csv_name

                # Convert TSV → CSV
                convert_tsv_to_csv(txt_path, csv_path)

                logger.info("Converted report to CSV: %s", csv_path)

                downloaded_path = csv_path.resolve()
                return str(downloaded_path)
        except PlaywrightTimeoutError:
            pass
        except Exception as e:
            logger.debug("Poll attempt: %s", e)

        time.sleep(POLL_INTERVAL_SEC)
        logger.info("  ... still waiting (elapsed: %.0f s)", time.time() - start)

    logger.error("STEP 8: Timeout waiting for report (max %s s).", MAX_WAIT_SEC)
    return None


def run(email, password, headless=False, screenshot_on_fail=True):
    """Run the full flow. Returns path to downloaded file or None."""
    from amazon_auth import create_authenticated_context

    ensure_downloads_dir()
    downloaded_path = None

    with sync_playwright() as p:

        context, page = create_authenticated_context(
            p,
            email=email,
            password=password,
            check_url=REPORT_CENTRAL_URL,
            headless=headless,
            accept_downloads=True,
            screenshot_on_fail=screenshot_on_fail,
        )

        try:
            # Handle account selection if needed after auth
            step_select_account_if_needed(page)

            # Always continue to report logic
            step_navigate_all_orders(page)

            # Select date range first
            step_select_date_range(page)

            existing = step_check_existing_report(page)

            if existing and existing != "WAIT":
                downloaded_path = existing

            else:
                if existing == "WAIT":
                    logger.info("Waiting for existing report to complete...")
                else:
                    logger.info("No existing report. Requesting new report...")
                    step_request_download(page)

                time.sleep(2)
                downloaded_path = step_wait_and_download(page, context)

        except PlaywrightTimeoutError as e:
            logger.error("Timeout: %s", e)
            if screenshot_on_fail:
                path = DOWNLOAD_DIR / "failure_screenshot.png"
                page.screenshot(path=path)
                logger.info("Screenshot saved: %s", path.resolve())
        except Exception as e:
            logger.exception("Error: %s", e)
            if screenshot_on_fail:
                try:
                    path = DOWNLOAD_DIR / "failure_screenshot.png"
                    page.screenshot(path=path)
                    logger.info("Screenshot saved: %s", path.resolve())
                except Exception:
                    pass
        finally:
            context.close()

    return downloaded_path


def main():
    parser = argparse.ArgumentParser(description="Download All Orders report from Amazon Seller Central Report Central.")
    parser.add_argument("--email", default=DEFAULT_EMAIL, help="Seller Central email")
    parser.add_argument("--password", default=DEFAULT_PASSWORD, help="Seller Central password")
    parser.add_argument("--no-headless", action="store_true", help="Run browser with UI (e.g. for debugging)")
    parser.add_argument("--no-screenshot", action="store_true", help="Do not save screenshot on failure")
    args = parser.parse_args()

    headless = False
    logger.info("Starting (headless=%s)...", headless)

    path = run(
        email=args.email,
        password=args.password,
        headless=headless,
        screenshot_on_fail=not args.no_screenshot,
    )

    if path:
        print("\nDownloaded file path:", path)
        sys.exit(0)
    else:
        print("\nDownload failed or timed out.")
        sys.exit(1)


if __name__ == "__main__":
    main()
