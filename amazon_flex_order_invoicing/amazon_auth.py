#!/usr/bin/env python3
"""
Amazon 3-tier authentication for Playwright persistent context.

Priority order:
  1. Interactive browser cookies (SE_COOKIES_FILE from Cookie Sync extension)
  2. Stored profile cookies (./amazon_profile persistent context)
  3. Fresh login (email + password + OTP) → auto-saved to profile

Usage:
    from amazon_auth import create_authenticated_context

    with sync_playwright() as p:
        context, page = create_authenticated_context(
            p, email="...", password="...",
            check_url="https://sellercentral.amazon.in/reportcentral/",
        )
        # page is ready and logged in
        ...
        context.close()
"""

import json
import logging
import os
import time
from pathlib import Path

from playwright.sync_api import (
    Playwright,
    BrowserContext,
    Page,
    TimeoutError as PlaywrightTimeoutError,
)

logger = logging.getLogger(__name__)

PROFILE_DIR = "./amazon_profile"
_COOKIES_FILE = os.environ.get("SE_COOKIES_FILE", "")


# ── Helpers ──────────────────────────────────────────────────────────────────


def _load_interactive_cookies() -> list[dict]:
    """Load cookies from SE_COOKIES_FILE (set by ScriptEngine interactive mode)."""
    if not _COOKIES_FILE or not os.path.isfile(_COOKIES_FILE):
        return []
    try:
        with open(_COOKIES_FILE, "r") as fh:
            data = json.load(fh)
        cookies = data.get("cookies", data) if isinstance(data, dict) else data
        return cookies if isinstance(cookies, list) else []
    except Exception as exc:
        logger.warning("Failed to read SE_COOKIES_FILE: %s", exc)
        return []


def _convert_to_playwright_cookies(raw_cookies: list[dict]) -> list[dict]:
    """Convert Chrome-style cookies to Playwright add_cookies format."""
    pw_cookies = []
    for c in raw_cookies:
        domain = c.get("domain", "")
        if not domain:
            continue
        pw = {
            "name": c.get("name", ""),
            "value": c.get("value", ""),
            "domain": domain,
            "path": c.get("path", "/"),
            "httpOnly": c.get("httpOnly", False),
            "secure": c.get("secure", False),
        }
        expires = c.get("expires", c.get("expirationDate", -1))
        if expires and expires > 0:
            pw["expires"] = expires
        ss = str(c.get("sameSite", "Lax"))
        pw["sameSite"] = ss.capitalize() if ss.lower() in ("lax", "strict", "none") else "Lax"
        pw_cookies.append(pw)
    return pw_cookies


def _filter_amazon_cookies(cookies: list[dict]) -> list[dict]:
    """Keep only Amazon-related cookies."""
    return [
        c for c in cookies
        if "amazon" in c.get("domain", "").lower()
    ]


def _check_logged_in(page: Page, check_url: str) -> bool:
    """Navigate to check_url and determine if we're already logged in."""
    logger.info("Navigating to %s to check login status...", check_url)
    try:
        page.goto(check_url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3000)
    except PlaywrightTimeoutError:
        logger.warning("Timeout navigating to check URL")

    # Seller Central: login page has #ap_email
    if page.locator("#ap_email").count() > 0:
        logger.info("Login page detected — NOT logged in")
        return False

    # Seller Flex: check for dashboard elements
    if "sellerflex" in check_url.lower():
        if page.locator("#awui-masthead-warehouse-dropdown").count() > 0:
            logger.info("Seller Flex dashboard detected — LOGGED IN")
            return True
        if page.locator("#ap_email").count() > 0:
            logger.info("Login page detected — NOT logged in")
            return False

    # Seller Central: check for account selection or report page
    if page.locator("text=Select an account").count() > 0:
        logger.info("Account selection page — LOGGED IN (needs account pick)")
        return True

    # If no login form visible, assume logged in
    if page.locator("#ap_email").count() == 0:
        logger.info("No login form found — LOGGED IN")
        return True

    return False


def _do_login(page: Page, email: str, password: str, screenshot_on_fail: bool = True):
    """Full login flow: email → password → OTP (interactive wait)."""
    logger.info("Starting full login flow...")

    # Step 1: Email
    logger.info("Entering email: %s", email)
    page.wait_for_selector("#ap_email", state="visible", timeout=15000)
    page.fill("#ap_email", email)
    page.click("#continue")
    time.sleep(2)

    # Step 2: Password
    logger.info("Entering password...")
    max_attempts = 3
    for attempt in range(1, max_attempts + 1):
        page.wait_for_selector("#ap_password", state="visible", timeout=15000)
        page.fill("#ap_password", "")
        page.fill("#ap_password", password)
        page.click("#signInSubmit")
        logger.info("Password submitted (attempt %d)", attempt)
        time.sleep(3)

        error_box = page.query_selector("#auth-error-message-box")
        if error_box and error_box.is_visible():
            logger.warning("Credentials rejected, retrying...")
            continue

        # Check for OTP page
        if page.query_selector("#auth-mfa-otpcode"):
            logger.info("OTP page reached")
            break

        try:
            page.wait_for_selector("#auth-mfa-otpcode", timeout=10000)
            logger.info("OTP page reached")
            break
        except PlaywrightTimeoutError:
            # Maybe no OTP needed, check if we're logged in
            if page.locator("#ap_email").count() == 0 and page.locator("#ap_password").count() == 0:
                logger.info("Login succeeded (no OTP required)")
                return
            if attempt == max_attempts:
                raise Exception("Password rejected after multiple attempts")

    # Step 3: Wait for OTP (user enters it in interactive mode)
    if page.query_selector("#auth-mfa-otpcode"):
        logger.info("Waiting for user to enter OTP (timeout: 3 minutes)...")
        page.wait_for_selector("#auth-mfa-otpcode", state="detached", timeout=180000)
        page.wait_for_load_state("networkidle", timeout=60000)
        logger.info("OTP verification completed")

    # Step 4: Handle account selection if needed
    try:
        page.wait_for_selector("text=Select an account", timeout=5000)
        logger.info("Account selection page detected")
        page.locator(
            "span.full-page-account-switcher-account-label:has-text('India')"
        ).click()
        page.locator('[data-test="confirm-selection"]').click()
        page.wait_for_timeout(2000)
        logger.info("India account selected")
    except PlaywrightTimeoutError:
        pass

    logger.info("Login flow completed successfully")


# ── Main API ─────────────────────────────────────────────────────────────────


def create_authenticated_context(
    playwright: Playwright,
    *,
    email: str,
    password: str,
    check_url: str,
    headless: bool = False,
    viewport: dict | None = None,
    accept_downloads: bool = True,
    profile_dir: str = PROFILE_DIR,
    screenshot_on_fail: bool = True,
) -> tuple[BrowserContext, Page]:
    """
    Create a Playwright persistent context with 3-tier authentication.

    Returns (context, page) — page is navigated to check_url and logged in.

    Tier 1: Inject interactive browser cookies (SE_COOKIES_FILE)
    Tier 2: Profile cookies from persistent context (profile_dir)
    Tier 3: Full login (email + password + OTP)
    """
    viewport = viewport or {"width": 1300, "height": 1080}

    logger.info("=" * 60)
    logger.info("AMAZON AUTH: 3-tier authentication")
    logger.info("  Profile dir : %s", Path(profile_dir).resolve())
    logger.info("  Check URL   : %s", check_url)
    logger.info("  Cookies file: %s", _COOKIES_FILE or "(none)")
    logger.info("=" * 60)

    # Launch persistent context (Tier 2: profile cookies are loaded automatically)
    context = playwright.chromium.launch_persistent_context(
        user_data_dir=profile_dir,
        headless=headless,
        accept_downloads=accept_downloads,
        viewport=viewport,
    )

    page = context.pages[0] if context.pages else context.new_page()

    # ── Tier 1: Inject interactive cookies ──
    interactive_cookies = _load_interactive_cookies()
    amazon_cookies = _filter_amazon_cookies(interactive_cookies)

    if amazon_cookies:
        pw_cookies = _convert_to_playwright_cookies(amazon_cookies)
        logger.info("TIER 1: Injecting %d Amazon cookies from interactive session", len(pw_cookies))
        try:
            context.add_cookies(pw_cookies)
            logger.info("TIER 1: Cookies injected successfully")
        except Exception as exc:
            logger.warning("TIER 1: Cookie injection failed: %s", exc)
    else:
        logger.info("TIER 1: No interactive Amazon cookies available")

    # ── Check if logged in (Tier 1 or Tier 2) ──
    logged_in = _check_logged_in(page, check_url)

    if logged_in:
        tier = "1 (interactive cookies)" if amazon_cookies else "2 (profile cookies)"
        logger.info("AUTH SUCCESS via Tier %s", tier)
        return context, page

    # ── Tier 3: Full login ──
    logger.info("TIER 3: Profile cookies expired or absent — starting full login")
    _do_login(page, email, password, screenshot_on_fail=screenshot_on_fail)
    logger.info("TIER 3: Login complete — session saved to profile: %s", profile_dir)

    return context, page
