from __future__ import annotations

from typing import Optional
from urllib.parse import urlparse

from playwright.sync_api import Browser, BrowserContext, Page, Playwright

from .config import CUSTOM_TURNITIN_URL, DEFAULT_TURNITIN_URL, DEFAULT_TURNITIN_DOMAINS, EDGE_CDP_URL


class EdgeConnectionError(RuntimeError):
    """Raised when Microsoft Edge cannot be reached over CDP."""


class LoginRequiredError(RuntimeError):
    """Raised when Turnitin is signed out or waiting on OTP/2FA."""


def _is_turnitin_url(url: str, custom_url: Optional[str] = None) -> bool:
    if not url:
        return False
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower()
    if custom_url:
        custom_host = (urlparse(custom_url).netloc or "").lower()
        if custom_host and host == custom_host:
            return True
    return any(domain in host for domain in DEFAULT_TURNITIN_DOMAINS)


def connect_to_edge(playwright: Playwright, cdp_url: Optional[str] = None) -> Browser:
    target = (cdp_url or EDGE_CDP_URL).strip()
    try:
        return playwright.chromium.connect_over_cdp(target, timeout=8000)
    except Exception as exc:
        raise EdgeConnectionError(
            f"Could not connect to Microsoft Edge at {target}. "
            f"Make sure Edge is running with --remote-debugging-port=9222. ({exc})"
        ) from exc


def find_or_open_turnitin_tab(
    browser: Browser,
    custom_turnitin_url: Optional[str] = None,
) -> tuple[BrowserContext, Page]:
    """Reuse an existing/pinned Turnitin tab in the active Edge session, or open one."""
    target_base = (custom_turnitin_url or CUSTOM_TURNITIN_URL).strip()

    contexts = browser.contexts
    if not contexts:
        raise EdgeConnectionError(
            "Connected to Edge, but no browser context was found. "
            "Open a normal Edge window and sign in to Turnitin."
        )

    # Search all open/pinned tabs across contexts for an existing Turnitin tab
    # Prefer a tab that is already signed in if multiple Turnitin tabs are open
    fallback_match: Optional[tuple[BrowserContext, Page]] = None
    for ctx in contexts:
        for page in ctx.pages:
            try:
                if _is_turnitin_url(page.url, target_base):
                    needs_login, _ = is_login_or_otp_required(page)
                    if not needs_login:
                        page.bring_to_front()
                        return ctx, page
                    if fallback_match is None:
                        fallback_match = (ctx, page)
            except Exception:
                continue

    if fallback_match is not None:
        ctx, page = fallback_match
        page.bring_to_front()
        return ctx, page

    # Fallback: open Turnitin in the primary active context (reusing cookies/session)
    primary_ctx = contexts[0]
    page = primary_ctx.new_page()
    dest = target_base or DEFAULT_TURNITIN_URL
    page.goto(dest, wait_until="domcontentloaded", timeout=30000)
    page.bring_to_front()
    return primary_ctx, page


def is_login_or_otp_required(page: Page) -> tuple[bool, str]:
    """Detect whether the current Turnitin page is signed out or showing an OTP prompt."""
    url_lower = (page.url or "").lower()
    if any(tok in url_lower for tok in ("/login", "/signin", "/sso", "/auth", "otp", "mfa", "two-factor")):
        if "otp" in url_lower or "mfa" in url_lower or "two-factor" in url_lower:
            return True, "Turnitin is waiting for OTP / two-factor verification."
        return True, "Turnitin session is signed out."

    try:
        otp_locator = page.locator(
            "input[name*='otp' i], input[id*='otp' i], input[placeholder*='otp' i], "
            "input[name*='code' i][type='text'], [data-testid='otp-input']"
        )
        if otp_locator.count() > 0 and otp_locator.first.is_visible():
            return True, "Turnitin is prompting for an OTP verification code."

        pwd_locator = page.locator("input[type='password']")
        if pwd_locator.count() > 0 and pwd_locator.first.is_visible():
            return True, "Turnitin is showing a sign-in form."

        login_btn = page.locator(
            "a:has-text('Log In'), button:has-text('Log In'), "
            "a:has-text('Sign In'), button:has-text('Sign In')"
        )
        quick_submit_marker = page.locator(
            "a:has-text('Quick Submit'), button:has-text('Quick Submit'), "
            "[data-testid='quick-submit-nav'], #quick_submit_btn"
        )
        if (
            login_btn.count() > 0
            and login_btn.first.is_visible()
            and quick_submit_marker.count() == 0
        ):
            return True, "Turnitin is signed out (Log In button visible)."
    except Exception:
        pass

    return False, ""
