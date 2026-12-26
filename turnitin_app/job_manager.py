from __future__ import annotations

import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Optional

from playwright.sync_api import sync_playwright

from .config import AI_RECHECK_DELAY_SECONDS, ALLOWED_EXTENSIONS
from .edge_connector import (
    EdgeConnectionError,
    LoginRequiredError,
    connect_to_edge,
    find_or_open_turnitin_tab,
)
from .models import (
    JobInput,
    JobRecord,
    JobStatus,
    StageStatus,
    utc_now_iso,
)
from .state_store import StateStore
from .summary import build_results_summary
from .turnitin_bot import (
    AIReportOutcome,
    AmbiguousSubmissionError,
    ConfigVerificationError,
    PreviewVerificationError,
    SubmissionNotFoundError,
    UncertainConfirmError,
    check_ai_writing_and_download,
    ensure_signed_in,
    find_submission_in_inbox,
    open_feedback_studio_and_get_similarity,
    open_quick_submit_and_configure,
    upload_single_file,
    verify_preview_and_confirm_once,
)


class JobManager:
    def __init__(
        self,
        store: Optional[StateStore] = None,
        recheck_delay_seconds: int = AI_RECHECK_DELAY_SECONDS,
    ) -> None:
        self.store = store or StateStore()
        self.recheck_delay_seconds = recheck_delay_seconds
        self._timers: Dict[str, threading.Timer] = {}
        self._active_jobs: set[str] = set()
        self._login_events: Dict[str, threading.Event] = {}
        self._stop_event = threading.Event()
        self._lock = threading.RLock()

    def startup(self) -> None:
        """Resume any pending AI Writing rechecks saved before app restart."""
        pending = self.store.get_pending_rechecks()
        now = datetime.now(timezone.utc)
        for job in pending:
            delay = 1.0
            if job.ai_writing.recheck_at:
                try:
                    target_dt = datetime.fromisoformat(job.ai_writing.recheck_at)
                    remaining = (target_dt - now).total_seconds()
                    delay = max(1.0, remaining)
                except ValueError:
                    delay = 1.0
            self.store.append_stage(
                job.job_id,
                stage="ai_recheck_resumed",
                status=StageStatus.IN_PROGRESS,
                message=(
                    f"App restarted: resumed pending AI Writing recheck for "
                    f"submission ID {job.submission_id} (scheduled at {job.ai_writing.recheck_at})."
                ),
            )
            self._schedule_ai_recheck(job.job_id, delay)

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            for timer in self._timers.values():
                timer.cancel()
            self._timers.clear()
            for ev in self._login_events.values():
                ev.set()

    def validate_inputs(self, data: JobInput) -> None:
        fpath = Path(data.file_path.strip())
        if not fpath.is_file():
            raise ValueError(f"Selected file does not exist: {data.file_path}")
        if fpath.suffix.lower() not in ALLOWED_EXTENSIONS:
            raise ValueError(
                f"Unsupported file type '{fpath.suffix}'. Please select a PDF or Word (.pdf, .doc, .docx) file."
            )
        if not data.first_name.strip():
            raise ValueError("First name is required.")
        if not data.last_name.strip():
            raise ValueError("Last name is required.")
        if not data.submission_title.strip():
            raise ValueError("Submission title is required.")
        if not data.output_folder.strip():
            raise ValueError("Output folder is required.")
        Path(data.output_folder.strip()).mkdir(parents=True, exist_ok=True)

    def create_and_start_job(self, data: JobInput) -> JobRecord:
        self.validate_inputs(data)
        job_id = uuid.uuid4().hex[:12]
        job = JobRecord(
            job_id=job_id,
            status=JobStatus.PENDING,
            current_stage="queued",
            inputs=data,
        )
        self.store.upsert_job(job)
        self.store.append_stage(
            job_id,
            stage="queued",
            status=StageStatus.COMPLETED,
            message=f"Job created for '{data.submission_title}'.",
        )
        self._launch_worker(job_id, mode="full")
        return self.store.get_job(job_id)  # type: ignore[return-value]

    def resume_job(self, job_id: str) -> JobRecord:
        job = self.store.get_job(job_id)
        if not job:
            raise KeyError(f"Job '{job_id}' not found.")

        if job.status == JobStatus.WAITING_AI_RECHECK:
            self.recheck_ai_now(job_id)
            return self.store.get_job(job_id)  # type: ignore[return-value]

        with self._lock:
            ev = self._login_events.get(job_id)
            if ev is not None and job_id in self._active_jobs:
                ev.set()
                return job

        # If submission_id already exists, resume from inbox/report retrieval; never re-submit!
        mode = "retrieve_reports" if job.submission_id else "full"
        if job.confirm_attempted and not job.submission_id:
            mode = "recover_uncertain_confirm"

        self.store.append_stage(
            job_id,
            stage="resuming",
            status=StageStatus.IN_PROGRESS,
            message="Resuming job in existing Edge session.",
        )
        self._launch_worker(job_id, mode=mode)
        return self.store.get_job(job_id)  # type: ignore[return-value]

    def recheck_ai_now(self, job_id: str) -> JobRecord:
        job = self.store.get_job(job_id)
        if not job:
            raise KeyError(f"Job '{job_id}' not found.")
        if not job.submission_id:
            raise ValueError("Cannot recheck AI Writing Detection without a recorded submission ID.")
        with self._lock:
            timer = self._timers.pop(job_id, None)
            if timer:
                timer.cancel()
        self._launch_worker(job_id, mode="ai_recheck")
        return self.store.get_job(job_id)  # type: ignore[return-value]

    def _schedule_ai_recheck(self, job_id: str, delay_seconds: float) -> None:
        with self._lock:
            old = self._timers.pop(job_id, None)
            if old:
                old.cancel()
            timer = threading.Timer(
                delay_seconds,
                self._launch_worker,
                args=(job_id, "ai_recheck"),
            )
            timer.daemon = True
            self._timers[job_id] = timer
            timer.start()

    def _launch_worker(self, job_id: str, mode: str) -> None:
        with self._lock:
            if job_id in self._active_jobs:
                return
            self._active_jobs.add(job_id)
        thread = threading.Thread(
            target=self._run_worker,
            args=(job_id, mode),
            daemon=True,
        )
        thread.start()

    def _set_pause_or_error(
        self,
        job_id: str,
        status: JobStatus,
        stage: str,
        message: str,
        recovery_action: str,
        stage_status: StageStatus = StageStatus.PAUSED,
    ) -> None:
        job = self.store.get_job(job_id)
        if not job:
            return
        job.status = status
        job.error_message = message
        job.recovery_action = recovery_action
        self.store.upsert_job(job)
        self.store.append_stage(
            job_id,
            stage=stage,
            status=stage_status,
            message=message,
            recovery_action=recovery_action,
        )

    def _run_worker(self, job_id: str, mode: str) -> None:
        try:
            job = self.store.get_job(job_id)
            if not job:
                return
            job.status = JobStatus.RUNNING
            job.error_message = None
            job.recovery_action = None
            self.store.upsert_job(job)

            with sync_playwright() as p:
                self.store.append_stage(
                    job_id,
                    stage="connect_edge",
                    status=StageStatus.IN_PROGRESS,
                    message="Connecting to active Microsoft Edge session and locating Turnitin tab.",
                )
                browser = connect_to_edge(p, job.inputs.cdp_url)
                context, page = find_or_open_turnitin_tab(browser, job.inputs.turnitin_url)
                if any(s.stage == "auth_required" for s in job.stages):
                    page.reload(wait_until="domcontentloaded", timeout=20000)
                try:
                    ensure_signed_in(page)
                except LoginRequiredError as exc:
                    ev = threading.Event()
                    with self._lock:
                        self._login_events[job_id] = ev
                    self._set_pause_or_error(
                        job_id,
                        status=JobStatus.PAUSED_LOGIN,
                        stage="auth_required",
                        message=f"{exc} Waiting for you to sign in and complete OTP in Edge...",
                        recovery_action="Complete login/OTP in Edge (auto-resumes) or click 'Resume After Login'.",
                    )
                    try:
                        logged_in = False
                        for _ in range(150):  # Up to 5 minutes (150 * 2s)
                            if self._stop_event.is_set():
                                break
                            signaled = ev.wait(timeout=2.0)
                            if signaled:
                                ev.clear()
                                try:
                                    ensure_signed_in(page)
                                    logged_in = True
                                    break
                                except LoginRequiredError:
                                    page.reload(wait_until="domcontentloaded", timeout=20000)
                            try:
                                ensure_signed_in(page)
                                logged_in = True
                                break
                            except LoginRequiredError:
                                continue
                        if not logged_in:
                            raise exc
                    finally:
                        with self._lock:
                            self._login_events.pop(job_id, None)

                    job = self.store.get_job(job_id)
                    if job:
                        job.status = JobStatus.RUNNING
                        job.error_message = None
                        job.recovery_action = None
                        self.store.upsert_job(job)
                self.store.append_stage(
                    job_id,
                    stage="connect_edge",
                    status=StageStatus.COMPLETED,
                    message=f"Connected to Edge Turnitin tab ({page.url}).",
                )

                if mode == "full":
                    self._execute_submission_flow(job_id, page)
                    self._execute_reports_flow(job_id, context, page, is_recheck=False)
                elif mode == "recover_uncertain_confirm":
                    self._recover_from_uncertain_confirm(job_id, page)
                    self._execute_reports_flow(job_id, context, page, is_recheck=False)
                elif mode == "retrieve_reports":
                    self._execute_reports_flow(job_id, context, page, is_recheck=False)
                elif mode == "ai_recheck":
                    self._execute_reports_flow(job_id, context, page, is_recheck=True)

        except LoginRequiredError as exc:
            self._set_pause_or_error(
                job_id,
                status=JobStatus.PAUSED_LOGIN,
                stage="auth_required",
                message=str(exc),
                recovery_action="Sign in to Turnitin and complete any OTP prompt in Edge, then click 'Resume After Login'.",
            )
        except EdgeConnectionError as exc:
            self._set_pause_or_error(
                job_id,
                status=JobStatus.FAILED,
                stage="connect_edge",
                message=str(exc),
                recovery_action="Start Microsoft Edge with --remote-debugging-port=9222 (run start_edge_debug.bat), then click 'Retry / Resume'.",
                stage_status=StageStatus.ERROR,
            )
        except ConfigVerificationError as exc:
            self._set_pause_or_error(
                job_id,
                status=JobStatus.PAUSED_CONFIG_ERROR,
                stage="quick_submit_config",
                message=str(exc),
                recovery_action="Verify the missing/unchecked Quick Submit options in Turnitin, then click 'Retry / Resume'.",
                stage_status=StageStatus.ERROR,
            )
        except PreviewVerificationError as exc:
            self._set_pause_or_error(
                job_id,
                status=JobStatus.FAILED,
                stage="preview_verification",
                message=str(exc),
                recovery_action="Verify the selected file and submission title, then start a new run.",
                stage_status=StageStatus.ERROR,
            )
        except AmbiguousSubmissionError as exc:
            self._set_pause_or_error(
                job_id,
                status=JobStatus.PAUSED_AMBIGUOUS,
                stage="inbox_lookup",
                message=str(exc),
                recovery_action="Inspect the Assignment Inbox in Edge to resolve the ambiguous match, then click 'Retry / Resume'.",
                stage_status=StageStatus.PAUSED,
            )
        except SubmissionNotFoundError as exc:
            self._set_pause_or_error(
                job_id,
                status=JobStatus.PAUSED_UNCERTAIN,
                stage="inbox_lookup",
                message=str(exc),
                recovery_action="Check the Assignment Inbox in Edge. Never re-upload automatically if a submission may exist; click 'Retry / Resume' to re-check inbox.",
                stage_status=StageStatus.PAUSED,
            )
        except Exception as exc:
            self._set_pause_or_error(
                job_id,
                status=JobStatus.FAILED,
                stage="unexpected_error",
                message=f"Automation stopped: {exc}",
                recovery_action="Check Microsoft Edge and click 'Retry / Resume' (if a submission ID exists, it will resume from the inbox).",
                stage_status=StageStatus.ERROR,
            )
        finally:
            with self._lock:
                self._active_jobs.discard(job_id)

    def _execute_submission_flow(self, job_id: str, page) -> None:
        job = self.store.get_job(job_id)
        assert job is not None

        # Step 2: Quick Submit options
        self.store.append_stage(
            job_id,
            stage="quick_submit_config",
            status=StageStatus.IN_PROGRESS,
            message="Opening Quick Submit and verifying all 4 search options + No Repository.",
        )
        open_quick_submit_and_configure(page)
        self.store.append_stage(
            job_id,
            stage="quick_submit_config",
            status=StageStatus.COMPLETED,
            message="Verified Search the internet, Search student papers, Search periodicals, journals & publications, HEC Pakistan, and No Repository.",
        )

        # Step 3: Single File Upload
        self.store.append_stage(
            job_id,
            stage="single_file_upload",
            status=StageStatus.IN_PROGRESS,
            message=f"Uploading '{Path(job.inputs.file_path).name}' for {job.inputs.first_name} {job.inputs.last_name}.",
        )
        upload_single_file(
            page,
            first_name=job.inputs.first_name,
            last_name=job.inputs.last_name,
            submission_title=job.inputs.submission_title,
            file_path=job.inputs.file_path,
        )
        self.store.append_stage(
            job_id,
            stage="single_file_upload",
            status=StageStatus.COMPLETED,
            message="File uploaded; waiting for preview.",
        )

        # Step 4: Preview & Confirm ONCE
        self.store.append_stage(
            job_id,
            stage="confirm_submission",
            status=StageStatus.IN_PROGRESS,
            message="Verifying preview file and title before clicking Confirm once.",
        )

        def mark_confirm_attempted() -> None:
            current = self.store.get_job(job_id)
            if current:
                current.confirm_attempted = True
                self.store.upsert_job(current)

        try:
            submission_id, confirm_ts = verify_preview_and_confirm_once(
                page,
                expected_file_path=job.inputs.file_path,
                expected_title=job.inputs.submission_title,
                on_before_confirm=mark_confirm_attempted,
            )
            current = self.store.get_job(job_id)
            assert current is not None
            current.submission_id = submission_id
            current.confirmation_timestamp = confirm_ts
            self.store.upsert_job(current)
            self.store.append_stage(
                job_id,
                stage="confirm_submission",
                status=StageStatus.COMPLETED,
                message=f"Confirmed submission. Turnitin Submission ID: {submission_id} at {confirm_ts}.",
            )
        except UncertainConfirmError as exc:
            self.store.append_stage(
                job_id,
                stage="confirm_uncertain",
                status=StageStatus.WARNING,
                message=str(exc),
            )
            self._recover_from_uncertain_confirm(job_id, page)

    def _recover_from_uncertain_confirm(self, job_id: str, page) -> None:
        job = self.store.get_job(job_id)
        assert job is not None
        self.store.append_stage(
            job_id,
            stage="inbox_recovery_check",
            status=StageStatus.IN_PROGRESS,
            message="Checking assignment inbox for existing submission before taking any further action.",
        )
        match = find_submission_in_inbox(
            page,
            submission_id=job.submission_id,
            submission_title=job.inputs.submission_title,
        )
        job.submission_id = match.submission_id
        job.confirmation_timestamp = job.confirmation_timestamp or utc_now_iso()
        self.store.upsert_job(job)
        self.store.append_stage(
            job_id,
            stage="inbox_recovery_check",
            status=StageStatus.COMPLETED,
            message=f"Found existing submission in inbox (ID: {match.submission_id}). Skipping re-upload.",
        )

    def _execute_reports_flow(
        self,
        job_id: str,
        context,
        page,
        is_recheck: bool,
    ) -> None:
        job = self.store.get_job(job_id)
        assert job is not None

        # Step 5: Locate submission in inbox by ID and title
        self.store.append_stage(
            job_id,
            stage="inbox_lookup",
            status=StageStatus.IN_PROGRESS,
            message=f"Refreshing assignment inbox to locate submission ID {job.submission_id} ('{job.inputs.submission_title}').",
        )
        match = find_submission_in_inbox(
            page,
            submission_id=job.submission_id,
            submission_title=job.inputs.submission_title,
        )
        self.store.append_stage(
            job_id,
            stage="inbox_lookup",
            status=StageStatus.COMPLETED,
            message=f"Located submission ID {match.submission_id} in inbox.",
        )

        # Step 6: Open Feedback Studio & retrieve Similarity (if not already downloaded)
        self.store.append_stage(
            job_id,
            stage="similarity_report",
            status=StageStatus.IN_PROGRESS,
            message="Opening Feedback Studio to record similarity score and download Current View PDF.",
        )
        def notify(message: str) -> None:
            self.store.append_stage(job_id, stage="manual_action", status=StageStatus.WARNING, message=message)

        sim_val, sim_status, sim_pdf, studio_page = open_feedback_studio_and_get_similarity(
            page,
            context,
            match,
            output_folder=job.inputs.output_folder,
            submission_title=job.inputs.submission_title,
            notify=notify,
        )
        job = self.store.get_job(job_id)
        assert job is not None
        job.similarity.display_value = sim_val
        job.similarity.status_label = sim_status
        if sim_pdf:
            job.similarity.pdf_path = sim_pdf
        job.similarity.checked_at = utc_now_iso()
        self.store.upsert_job(job)
        self.store.append_stage(
            job_id,
            stage="similarity_report",
            status=StageStatus.COMPLETED,
            message=(
                f"Similarity result: {sim_val or sim_status}. "
                + (f"Saved PDF to {sim_pdf}." if sim_pdf else "PDF not available.")
            ),
        )

        # Step 7: Check AI Writing Detection
        self.store.append_stage(
            job_id,
            stage="ai_writing_check",
            status=StageStatus.IN_PROGRESS,
            message="Checking AI Writing Detection for the submission.",
        )
        ai_outcome = AIReportOutcome(False, None, "Not ready", None) if studio_page is None else check_ai_writing_and_download(
            studio_page,
            notify=notify,
            output_folder=job.inputs.output_folder,
            submission_id=match.submission_id,
            submission_title=job.inputs.submission_title,
        )
        now_iso = utc_now_iso()
        job = self.store.get_job(job_id)
        assert job is not None
        job.ai_writing.last_checked_at = now_iso
        if is_recheck:
            job.ai_writing.recheck_count += 1

        if ai_outcome.available:
            job.ai_writing.display_value = ai_outcome.display_value
            job.ai_writing.status_label = ai_outcome.status_label
            if ai_outcome.pdf_path:
                job.ai_writing.pdf_path = ai_outcome.pdf_path
            job.ai_writing.recheck_at = None
            job.status = JobStatus.COMPLETED
            job.summary = build_results_summary(job)
            self.store.upsert_job(job)
            self.store.append_stage(
                job_id,
                stage="ai_writing_check",
                status=StageStatus.COMPLETED,
                message=(
                    f"AI Writing Detection: {ai_outcome.display_value or ai_outcome.status_label}. "
                    + (f"Saved PDF to {ai_outcome.pdf_path}." if ai_outcome.pdf_path else "")
                ),
            )
            return

        # Unavailable
        if not is_recheck:
            recheck_dt = datetime.now(timezone.utc) + timedelta(seconds=self.recheck_delay_seconds)
            recheck_iso = recheck_dt.isoformat(timespec="seconds")
            job.ai_writing.display_value = None
            job.ai_writing.status_label = ai_outcome.status_label
            job.ai_writing.recheck_at = recheck_iso
            job.status = JobStatus.WAITING_AI_RECHECK
            job.summary = build_results_summary(job)
            self.store.upsert_job(job)
            self.store.append_stage(
                job_id,
                stage="ai_writing_scheduled",
                status=StageStatus.WARNING,
                message=(
                    f"AI Writing report is currently {ai_outcome.status_label}. "
                    f"Scheduled automatic recheck at {recheck_iso} (10 minutes later)."
                ),
                recovery_action="Wait for automatic 10-minute recheck or click 'Recheck AI Now'.",
            )
            self._schedule_ai_recheck(job_id, float(self.recheck_delay_seconds))
        else:
            job.ai_writing.display_value = None
            job.ai_writing.status_label = ai_outcome.status_label
            job.ai_writing.recheck_at = None
            job.status = JobStatus.COMPLETED
            job.summary = build_results_summary(job)
            self.store.upsert_job(job)
            self.store.append_stage(
                job_id,
                stage="ai_writing_recheck_unavailable",
                status=StageStatus.WARNING,
                message=(
                    f"AI Writing report is still {ai_outcome.status_label} as of {now_iso}."
                ),
                recovery_action="You can click 'Recheck AI Now' later if Turnitin finishes processing.",
            )
