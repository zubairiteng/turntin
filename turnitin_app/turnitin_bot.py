from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from playwright.sync_api import BrowserContext, Locator, Page

from .config import REQUIRED_REPOSITORY_OPTION, REQUIRED_SEARCH_OPTIONS
from .edge_connector import LoginRequiredError, is_login_or_otp_required
from .models import utc_now_iso


class ConfigVerificationError(RuntimeError):
    """Raised when a required Quick Submit option is missing or unverified."""

    def __init__(self, missing_options: list[str]) -> None:
        self.missing_options = missing_options
        joined = ", ".join(missing_options)
        super().__init__(
            f"Required Quick Submit option(s) missing or could not be verified: {joined}"
        )


class PreviewVerificationError(RuntimeError):
    """Raised when the upload preview does not match the expected file or title."""


class UncertainConfirmError(RuntimeError):
    """Raised when the outcome after clicking Confirm is uncertain."""


class SubmissionNotFoundError(RuntimeError):
    """Raised when the submission cannot be found in the inbox."""


class AmbiguousSubmissionError(RuntimeError):
    """Raised when multiple or conflicting rows match in the inbox."""


@dataclass
class InboxMatch:
    submission_id: str
    title: str
    similarity_text: Optional[str]
    row_index: int


@dataclass
class AIReportOutcome:
    available: bool
    display_value: Optional[str]
    status_label: str
    pdf_path: Optional[str]


def _sanitize_filename(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", text.strip())
    return cleaned.strip("_")[:60] or "submission"


def ensure_signed_in(page: Page) -> None:
    needs_login, reason = is_login_or_otp_required(page)
    if needs_login:
        raise LoginRequiredError(reason)


def _get_search_scopes(page: Page):
    """Return main page plus any child frames (Turnitin Classic often uses iframes)."""
    scopes = [page]
    try:
        for frame in page.frames:
            if frame != page.main_frame:
                scopes.append(frame)
    except Exception:
        pass
    return scopes


def _find_checkbox_for_label(page: Page, label_text: str) -> Optional[Locator]:
    # Accept minor punctuation/spacing variants
    patterns = [re.escape(label_text)]
    if "periodicals" in label_text.lower():
        patterns.append(r"periodicals")
    if "hec" in label_text.lower() and "pakistan" in label_text.lower():
        patterns = [r"HEC[\s\-–:_]*Pakistan", r"Higher\s+Education\s+Commission.*Pakistan"]

    for scope in _get_search_scopes(page):
        for pat in patterns:
            rx = re.compile(pat, re.IGNORECASE)
            # 1. Playwright's built-in label lookup
            try:
                cb = scope.get_by_label(rx)
                if cb.count() > 0:
                    return cb.first
            except Exception:
                pass

            # 2. <label> containing text -> 'for' attribute or nested checkbox
            try:
                lbl = scope.locator("label", has_text=rx)
                if lbl.count() > 0:
                    first_lbl = lbl.first
                    for_attr = first_lbl.get_attribute("for")
                    if for_attr:
                        target = scope.locator(f"#{for_attr}")
                        if target.count() > 0:
                            return target.first
                    nested = first_lbl.locator("input[type='checkbox']")
                    if nested.count() > 0:
                        return nested.first
            except Exception:
                pass

            # 3. Classic Turnitin table row / container containing text + checkbox
            try:
                row = scope.locator("tr, div, li, p", has_text=rx).filter(
                    has=scope.locator("input[type='checkbox']")
                )
                if row.count() > 0:
                    return row.last.locator("input[type='checkbox']").first
            except Exception:
                pass

            # 4. JS DOM walker fallback: inspect every checkbox and its nearest row/parent text
            try:
                matched_idx = scope.evaluate(
                    """(patternStr) => {
                        const rx = new RegExp(patternStr, 'i');
                        const boxes = Array.from(document.querySelectorAll("input[type='checkbox']"));
                        for (let i = 0; i < boxes.length; i++) {
                            const box = boxes[i];
                            const container = box.closest('tr, li, p, label, div') || box.parentElement;
                            const txt = (container ? container.innerText || container.textContent : '') || '';
                            if (rx.test(txt)) return i;
                            if (box.id) {
                                const lbl = document.querySelector(`label[for="${CSS.escape(box.id)}"]`);
                                if (lbl && rx.test(lbl.innerText || lbl.textContent || '')) return i;
                            }
                        }
                        return -1;
                    }""",
                    pat,
                )
                if isinstance(matched_idx, int) and matched_idx >= 0:
                    return scope.locator("input[type='checkbox']").nth(matched_idx)
            except Exception:
                pass

    return None


def _find_repository_select(page: Page) -> Optional[Locator]:
    for scope in _get_search_scopes(page):
        for selector in (
            "select[name*='repository' i]",
            "select[id*='repository' i]",
            "[data-testid='repository-select']",
        ):
            loc = scope.locator(selector)
            if loc.count() > 0:
                return loc.first

        try:
            by_label = scope.get_by_label("Submit papers to", exact=False)
            if by_label.count() > 0:
                return by_label.first
        except Exception:
            pass

        try:
            container = scope.locator(
                "tr, div, fieldset",
                has_text=re.compile(r"Submit papers to", re.IGNORECASE),
            ).filter(has=scope.locator("select"))
            if container.count() > 0:
                return container.last.locator("select").first
        except Exception:
            pass

    return None


def _has_quick_submit_options(page: Page) -> bool:
    for scope in _get_search_scopes(page):
        try:
            if scope.locator("text=/Search the internet/i").count() > 0:
                return True
        except Exception:
            continue
    return False


def _wait_for_quick_submit_options(page: Page, timeout_ms: int = 12000) -> bool:
    import time

    deadline = time.time() + (timeout_ms / 1000.0)
    while time.time() < deadline:
        if _has_quick_submit_options(page):
            return True
        page.wait_for_timeout(300)
    return _has_quick_submit_options(page)


def open_quick_submit_and_configure(page: Page) -> None:
    """Open Quick Submit, enable the 4 search options + No Repository, verify all, and click Submit."""
    ensure_signed_in(page)

    # Step A: If Quick Submit options aren't visible yet, navigate to Quick Submit tab
    if not _has_quick_submit_options(page):
        nav = page.locator(
            "a:has-text('Quick Submit'), button:has-text('Quick Submit'), [data-testid='quick-submit-nav']"
        )
        if nav.count() == 0 or not nav.first.is_visible():
            from urllib.parse import urlparse

            parsed = urlparse(page.url)
            if parsed.scheme and parsed.netloc:
                page.goto(f"{parsed.scheme}://{parsed.netloc}/", wait_until="domcontentloaded", timeout=20000)
                ensure_signed_in(page)
                nav = page.locator(
                    "a:has-text('Quick Submit'), button:has-text('Quick Submit'), [data-testid='quick-submit-nav']"
                )
        if nav.count() > 0:
            nav.first.click()
            page.wait_for_load_state("domcontentloaded", timeout=20000)
            _wait_for_quick_submit_options(page, timeout_ms=3000)

    ensure_signed_in(page)

    # Step B: In Turnitin Classic, Quick Submit tab opens the Quick Submit Inbox first;
    # click its "Submit" button/link to enter t_custom_search.asp (Quick Submit settings).
    if not _has_quick_submit_options(page):
        enter_submit = page.locator(
            "a:text-is('Submit'), button:text-is('Submit'), "
            "input[type='button'][value*='Submit' i], input[type='submit'][value*='Submit' i]"
        )
        if enter_submit.count() > 0 and enter_submit.first.is_visible():
            enter_submit.first.click()
            page.wait_for_load_state("domcontentloaded", timeout=20000)
            _wait_for_quick_submit_options(page, timeout_ms=12000)

    ensure_signed_in(page)

    missing_or_unverified: list[str] = []
    located_checkboxes: list[tuple[str, Locator]] = []

    for option_label in REQUIRED_SEARCH_OPTIONS:
        cb = _find_checkbox_for_label(page, option_label)
        if cb is None or cb.count() == 0:
            missing_or_unverified.append(option_label)
            continue
        try:
            if not cb.is_checked():
                cb.check(force=False)
            located_checkboxes.append((option_label, cb))
        except Exception:
            missing_or_unverified.append(option_label)

    # Repository dropdown -> No Repository
    repo_select = _find_repository_select(page)
    repo_verified = False
    if repo_select is None or repo_select.count() == 0:
        missing_or_unverified.append(f"Submit papers to: {REQUIRED_REPOSITORY_OPTION}")
    else:
        try:
            options = repo_select.locator("option").all()
            matched_value: Optional[str] = None
            for opt in options:
                txt = (opt.inner_text() or "").strip()
                if txt.lower() == REQUIRED_REPOSITORY_OPTION.lower() or "no repository" in txt.lower():
                    matched_value = opt.get_attribute("value") or txt
                    break
            if matched_value is not None:
                repo_select.select_option(value=matched_value)
                selected_text = repo_select.locator("option:checked").inner_text().strip()
                if "no repository" in selected_text.lower():
                    repo_verified = True
        except Exception:
            repo_verified = False

        if not repo_verified:
            missing_or_unverified.append(f"Submit papers to: {REQUIRED_REPOSITORY_OPTION}")

    # Re-verify every located checkbox is actually checked before clicking Submit
    for option_label, cb in located_checkboxes:
        try:
            if not cb.is_checked():
                if option_label not in missing_or_unverified:
                    missing_or_unverified.append(option_label)
        except Exception:
            if option_label not in missing_or_unverified:
                missing_or_unverified.append(option_label)

    if missing_or_unverified:
        missing_or_unverified.append(f"(Current URL: {page.url})")
        raise ConfigVerificationError(missing_or_unverified)

    # All 4 options and No Repository verified -> click Submit
    submit_btn = None
    for scope in _get_search_scopes(page):
        cand = scope.locator(
            "button[type='submit']:has-text('Submit'), input[type='submit'][value*='Submit' i], "
            "button:text-is('Submit'), [data-testid='quick-submit-next']"
        )
        if cand.count() > 0:
            submit_btn = cand.first
            break
    if submit_btn is None:
        raise ConfigVerificationError(["Quick Submit 'Submit' button"])
    submit_btn.click()
    page.wait_for_load_state("domcontentloaded", timeout=20000)
    # Wait for Single File Upload form to appear
    try:
        page.locator("input[type='file']").first.wait_for(state="attached", timeout=15000)
    except Exception:
        pass


def _fill_by_selectors(page: Page, selectors: list[str], label_text: str, value: str) -> None:
    for scope in _get_search_scopes(page):
        for sel in selectors:
            loc = scope.locator(sel)
            if loc.count() > 0 and loc.first.is_visible():
                loc.first.fill(value)
                return
        try:
            by_label = scope.get_by_label(label_text, exact=False)
            if by_label.count() > 0:
                by_label.first.fill(value)
                return
        except Exception:
            pass
    raise RuntimeError(f"Could not find input field for '{label_text}'.")


def upload_single_file(
    page: Page,
    first_name: str,
    last_name: str,
    submission_title: str,
    file_path: str,
) -> None:
    """Fill Single File Upload form, choose From this computer, attach file, and click Upload."""
    ensure_signed_in(page)

    _fill_by_selectors(
        page,
        ["input[name*='first' i]", "input[id*='first' i]", "[data-testid='first-name']"],
        "First name",
        first_name,
    )
    _fill_by_selectors(
        page,
        ["input[name*='last' i]", "input[id*='last' i]", "[data-testid='last-name']"],
        "Last name",
        last_name,
    )
    _fill_by_selectors(
        page,
        ["input[name*='title' i]", "input[id*='title' i]", "[data-testid='submission-title']"],
        "Submission title",
        submission_title,
    )

    # Choose "From this computer" if a source selector/button/radio exists
    for scope in _get_search_scopes(page):
        from_computer = scope.locator(
            "button:has-text('From this computer'), a:has-text('From this computer'), "
            "label:has-text('From this computer'), [data-testid='from-this-computer']"
        )
        if from_computer.count() > 0 and from_computer.first.is_visible():
            from_computer.first.click()
            break

    file_input = None
    for scope in _get_search_scopes(page):
        cand = scope.locator("input[type='file']")
        if cand.count() > 0:
            file_input = cand.first
            break
    if file_input is None:
        raise RuntimeError("Could not find file upload input on Single File Upload page.")
    file_input.set_input_files(file_path)

    upload_btn = None
    for scope in _get_search_scopes(page):
        cand = scope.locator(
            "button:has-text('Upload'), input[type='submit'][value*='Upload' i], "
            "input[type='button'][value*='Upload' i], [data-testid='upload-btn']"
        )
        if cand.count() > 0:
            upload_btn = cand.first
            break
    if upload_btn is None:
        raise RuntimeError("Could not find 'Upload' button on Single File Upload page.")
    upload_btn.click()
    page.wait_for_load_state("domcontentloaded", timeout=30000)


def verify_preview_and_confirm_once(
    page: Page,
    expected_file_path: str,
    expected_title: str,
    on_before_confirm: Optional[Callable[[], None]] = None,
) -> tuple[str, str]:
    """Verify file and title on preview page, click Confirm ONCE, and return (submission_id, timestamp)."""
    ensure_signed_in(page)

    confirm_btn = None
    import time

    deadline = time.time() + 45.0
    while time.time() < deadline and confirm_btn is None:
        for scope in _get_search_scopes(page):
            cand = scope.locator(
                "button:has-text('Confirm'), input[type='submit'][value*='Confirm' i], "
                "input[type='button'][value*='Confirm' i], [data-testid='confirm-btn']"
            )
            if cand.count() > 0 and cand.first.is_visible():
                confirm_btn = cand.first
                target_scope = scope
                break
        if confirm_btn is None:
            page.wait_for_timeout(400)

    if confirm_btn is None:
        raise UncertainConfirmError(
            "Timed out waiting for the submission preview 'Confirm' button. "
            "Checking inbox before taking any further action."
        )

    body_text = target_scope.locator("body").inner_text()
    expected_filename = Path(expected_file_path).name
    expected_stem = Path(expected_file_path).stem

    if expected_filename not in body_text and expected_stem not in body_text:
        raise PreviewVerificationError(
            f"Preview does not show expected file '{expected_filename}'."
        )
    if expected_title not in body_text:
        raise PreviewVerificationError(
            f"Preview does not show expected submission title '{expected_title}'."
        )

    # Record checkpoint BEFORE clicking Confirm so we never retry Confirm blindly
    if on_before_confirm:
        on_before_confirm()

    try:
        confirm_btn.click()
        page.get_by_text(re.compile(r"(Submission|Paper)\s*ID\s*[:#]?\s*\d{4,}", re.I)).or_(
            page.locator("[data-testid='submission-id'], .submission-id")
        ).first.wait_for(timeout=int(os.environ.get("TURNITIN_CONFIRM_WAIT_MS", "90000")))
    except Exception as exc:
        raise UncertainConfirmError(
            f"Outcome after clicking Confirm is uncertain ({exc}). "
            "Checking inbox before taking any further action."
        ) from exc

    # Extract Turnitin Submission ID from confirmation page
    try:
        id_loc = page.locator("[data-testid='submission-id'], .submission-id")
        if id_loc.count() > 0:
            raw_id = id_loc.first.inner_text().strip()
            match = re.search(r"\d{4,}", raw_id)
            if match:
                return match.group(0), utc_now_iso()

        confirm_text = page.locator("body").inner_text()
        match = re.search(
            r"(?:Submission\s*ID|Paper\s*ID|ID)\s*[:#]?\s*(\d{4,})",
            confirm_text,
            re.IGNORECASE,
        )
        if match:
            return match.group(1), utc_now_iso()
    except Exception:
        pass

    raise UncertainConfirmError(
        "Confirmation page did not clearly display a Turnitin submission ID. "
        "Checking inbox for an existing submission before taking any further action."
    )


def _navigate_to_inbox(page: Page) -> None:
    inbox_link = page.locator(
        "a:has-text('Go to Assignment Inbox'), a:has-text('Assignment Inbox'), "
        "a:has-text('Inbox'), button:has-text('Assignment Inbox'), [data-testid='inbox-nav']"
    )
    if inbox_link.count() > 0 and inbox_link.first.is_visible():
        inbox_link.first.click()
        page.wait_for_load_state("domcontentloaded", timeout=20000)
        return

    from urllib.parse import urlparse

    parsed = urlparse(page.url)
    if parsed.scheme and parsed.netloc and "inbox" not in (parsed.path or "").lower():
        page.goto(f"{parsed.scheme}://{parsed.netloc}/", wait_until="domcontentloaded", timeout=20000)
        inbox_link = page.locator(
            "a:has-text('Go to Assignment Inbox'), a:has-text('Assignment Inbox'), "
            "a:has-text('Inbox'), button:has-text('Assignment Inbox'), [data-testid='inbox-nav']"
        )
        if inbox_link.count() > 0 and inbox_link.first.is_visible():
            inbox_link.first.click()
            page.wait_for_load_state("domcontentloaded", timeout=20000)
            return

    quick = page.locator("a:has-text('Quick Submit')")
    if quick.count() > 0 and quick.first.is_visible():
        quick.first.click()
    else:
        page.reload(wait_until="domcontentloaded", timeout=20000)
    page.wait_for_load_state("load", timeout=20000)


def find_submission_in_inbox(
    page: Page,
    submission_id: Optional[str],
    submission_title: str,
) -> InboxMatch:
    """Refresh Assignment Inbox and locate the submission by ID and title."""
    ensure_signed_in(page)
    _navigate_to_inbox(page)

    rows = page.locator("table tbody tr, [data-testid='inbox-row']")
    row_count = rows.count()
    if row_count == 0:
        raise SubmissionNotFoundError("Assignment inbox has no submission rows.")

    matches: list[InboxMatch] = []
    title_only_matches: list[InboxMatch] = []

    for idx in range(row_count):
        row = rows.nth(idx)
        row_text = row.inner_text()
        attr_id = row.get_attribute("data-submission-id") or ""
        id_in_row = submission_id and (submission_id == attr_id or submission_id in row_text)
        title_in_row = submission_title in row_text

        sim_loc = row.locator("[data-testid='similarity-score'], .similarity-score, a.similarity-link")
        sim_text = sim_loc.first.inner_text().strip() if sim_loc.count() > 0 else None

        # Extract ID if we didn't have one yet
        extracted_id = submission_id or attr_id
        if not extracted_id:
            m = re.search(r"\b(\d{4,})\b", row_text)
            extracted_id = m.group(1) if m else ""

        if id_in_row and title_in_row:
            matches.append(
                InboxMatch(
                    submission_id=extracted_id,
                    title=submission_title,
                    similarity_text=sim_text,
                    row_index=idx,
                )
            )
        elif title_in_row:
            title_only_matches.append(
                InboxMatch(
                    submission_id=extracted_id,
                    title=submission_title,
                    similarity_text=sim_text,
                    row_index=idx,
                )
            )

    if len(matches) == 1:
        return matches[0]

    if len(matches) > 1:
        raise AmbiguousSubmissionError(
            f"Found {len(matches)} inbox rows matching both ID '{submission_id}' and title '{submission_title}'."
        )

    # When recovering from uncertain Confirm (submission_id is None):
    if not submission_id:
        if len(title_only_matches) == 1 and title_only_matches[0].submission_id:
            return title_only_matches[0]
        if len(title_only_matches) > 1:
            raise AmbiguousSubmissionError(
                f"Found {len(title_only_matches)} inbox rows matching title '{submission_title}' while recovering from uncertain Confirm."
            )
        raise SubmissionNotFoundError(
            f"No existing submission with title '{submission_title}' found in inbox."
        )

    if title_only_matches:
        raise AmbiguousSubmissionError(
            f"Found row(s) with title '{submission_title}', but none matched recorded submission ID '{submission_id}'."
        )

    raise SubmissionNotFoundError(
        f"Submission ID '{submission_id}' with title '{submission_title}' was not found in the inbox."
    )


PERCENT = re.compile(r"(\*|\d{1,3})\s*%")


def _first_visible(page: Page, locators: list[Locator], wait_ms: int = 20000) -> Optional[Locator]:
    """Poll several candidate locators (Playwright CSS/text also pierces open shadow DOM)."""
    for _ in range(max(1, wait_ms // 500)):
        for loc in locators:
            try:
                for i in range(min(loc.count(), 5)):
                    if loc.nth(i).is_visible():
                        return loc.nth(i)
            except Exception:
                pass
        page.wait_for_timeout(500)
    return None


def _capture_download(page: Page, dest: Path, click: Callable[[], None], what: str,
                      notify: Optional[Callable[[str], None]], manual_ms: int = 180000) -> Optional[str]:
    """Try an automatic click; if no file arrives, let the user click Download in the browser."""
    got: list = []
    hooked: list[Page] = []

    def on_download(download) -> None:
        got.append(download)

    def hook(p: Page) -> None:
        p.on("download", on_download)
        hooked.append(p)

    for p in page.context.pages:
        hook(p)
    page.context.on("page", hook)

    def wait(ms: int) -> None:
        waited = 0
        while not got and waited < ms:
            page.wait_for_timeout(500)
            waited += 500

    try:
        try:
            click()
            wait(30000)
        except Exception:
            pass
        if not got and notify and manual_ms:
            notify(f"Could not download the {what} automatically. In the browser, download it "
                   f"yourself within {manual_ms // 60000} minutes; the tool will save it.")
            page.bring_to_front()
            wait(manual_ms)
        if not got:
            return None
        dest.parent.mkdir(parents=True, exist_ok=True)
        got[0].save_as(str(dest))
    finally:
        page.context.remove_listener("page", hook)
        for p in hooked:
            p.remove_listener("download", on_download)

    if dest.read_bytes()[:4] != b"%PDF":
        dest.unlink()
        return None
    return str(dest)


def _click_and_follow(page: Page, context: BrowserContext, target: Locator) -> Page:
    """Click and return the new tab if one opens, else the same page."""
    before = set(context.pages)
    target.click()
    page.wait_for_timeout(3000)
    new = [p for p in context.pages if p not in before]
    result = new[-1] if new else page
    result.wait_for_load_state("domcontentloaded", timeout=30000)
    return result


def open_feedback_studio_and_get_similarity(
    page: Page, context: BrowserContext, match: InboxMatch, output_folder: str,
    submission_title: str, notify: Optional[Callable[[str], None]] = None,
) -> tuple[Optional[str], str, Optional[str], Optional[Page]]:
    row = page.locator("table tbody tr, [data-testid='inbox-row']").nth(match.row_index)
    link = row.locator("[data-testid='similarity-link'], a.similarity-link, "
                       "[data-testid='similarity-score'] a, a:has-text('%')")
    if link.count() == 0:
        return None, "Not ready", None, None
    inbox_score = PERCENT.search(link.first.inner_text())
    studio = _click_and_follow(page, context, link.first)

    score = _first_visible(studio, [
        studio.locator("[data-testid='similarity-percentage'], .similarity-percentage, .similarity-score-value"),
        studio.get_by_text(re.compile(r"\d{1,3}\s*%\s*Overall Similarity", re.I)),
    ])
    found = PERCENT.search(score.inner_text()) if score else None
    found = found or inbox_score
    value = f"{found.group(1)}%" if found else None

    dest = Path(output_folder) / f"{_sanitize_filename(submission_title)}_{match.submission_id}_similarity.pdf"

    def click() -> None:
        view = studio.locator("[data-testid='download-current-view']").or_(studio.get_by_text("Current View"))
        if not _first_visible(studio, [view], 3000):
            menu = _first_visible(studio, [
                studio.locator("[data-testid='download-menu'], tii-sws-download-btn-mfe"),
                studio.get_by_role("button", name=re.compile("download", re.I)),
            ])
            if menu:
                menu.click()
        target = _first_visible(studio, [view])
        if target:
            target.click()

    saved = _capture_download(studio, dest, click, "similarity Current View PDF", notify)
    return value, "Available" if value else "Unavailable", saved, studio


def check_ai_writing_and_download(
    studio_page: Page, output_folder: str, submission_id: str, submission_title: str,
    notify: Optional[Callable[[str], None]] = None,
) -> AIReportOutcome:
    context = studio_page.context
    tab = _first_visible(studio_page, [
        studio_page.locator("[data-testid='ai-writing-tab'], tii-aiw-button"),
        studio_page.get_by_role("button", name=re.compile(r"\bAI\b")),
    ], 10000)
    report = _click_and_follow(studio_page, context, tab) if tab else studio_page

    el = _first_visible(report, [
        report.locator("[data-testid='ai-writing-score'], .ai-writing-score, [data-testid='ai-score']"),
        report.get_by_text(re.compile(r"(\*|\d{1,3})\s*%\s*(detected as|AI)", re.I)),
    ])
    raw = el.inner_text().strip() if el else ""
    found = PERCENT.search(raw)
    if not found:
        return AIReportOutcome(False, None, raw or "Unavailable", None)

    suppressed = found.group(1) == "*"
    dest = Path(output_folder) / f"{_sanitize_filename(submission_title)}_{submission_id}_ai_writing.pdf"

    def click() -> None:
        locs = [report.locator("[data-testid='download-ai-report']"),
                report.get_by_role("button", name=re.compile("download", re.I))]
        btn = _first_visible(report, locs)
        if btn:
            btn.click()
            option = _first_visible(report, [report.get_by_text(re.compile("AI (Writing )?Report", re.I))
                                             .and_(report.get_by_role("menuitem"))], 3000)
            if option:
                option.click()

    saved = _capture_download(report, dest, click, "AI writing report PDF", notify)
    label = "Below 20% (exact value not shown by Turnitin)" if suppressed else "Available"
    return AIReportOutcome(True, f"{found.group(1)}%", label, saved)
