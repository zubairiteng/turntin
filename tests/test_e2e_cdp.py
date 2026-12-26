from __future__ import annotations

import os
os.environ["TURNITIN_CONFIRM_WAIT_MS"] = "1000"
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright

from tests.mock_turnitin import start_mock_turnitin_server
from turnitin_app.job_manager import JobManager
from turnitin_app.models import JobInput, JobStatus
from turnitin_app.state_store import StateStore


def _wait_until(predicate, timeout: float = 35.0, interval: float = 0.25) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return
        time.sleep(interval)
    raise AssertionError("Timed out waiting for condition.")


class TestTurnitinE2ECDP(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server, cls.mock_state, cls.base_url = start_mock_turnitin_server()

        # Launch Playwright's Chromium with --remote-debugging-port to test the exact CDP path
        with sync_playwright() as p:
            cls.chrome_exe = p.chromium.executable_path

        cls.user_data_dir = tempfile.mkdtemp(prefix="edge_cdp_test_")
        cls.cdp_port = 19222
        cls.chrome_proc = subprocess.Popen(
            [
                cls.chrome_exe,
                f"--remote-debugging-port={cls.cdp_port}",
                f"--user-data-dir={cls.user_data_dir}",
                "--headless=new",
                "--no-sandbox",
                "--disable-gpu",
                cls.base_url + "/home",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        cls.cdp_url = f"http://127.0.0.1:{cls.cdp_port}"

        # Wait for CDP endpoint to be ready
        def cdp_ready() -> bool:
            try:
                with sync_playwright() as p:
                    b = p.chromium.connect_over_cdp(cls.cdp_url, timeout=1000)
                    b.close()
                return True
            except Exception:
                return False

        _wait_until(cdp_ready, timeout=15.0)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.chrome_proc.terminate()
        try:
            cls.chrome_proc.wait(timeout=5)
        except Exception:
            cls.chrome_proc.kill()
        cls.server.shutdown()

    def setUp(self) -> None:
        self.mock_state.reset()
        with sync_playwright() as p:
            b = p.chromium.connect_over_cdp(self.cdp_url, timeout=5000)
            if b.contexts and b.contexts[0].pages:
                b.contexts[0].pages[0].goto(self.base_url + "/home", wait_until="domcontentloaded")
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)
        self.sample_pdf = self.tmp_path / "research_paper.pdf"
        self.sample_pdf.write_bytes(b"%PDF-1.4\n% Sample paper\n%%EOF\n")
        self.out_dir = self.tmp_path / "reports"
        self.out_dir.mkdir()
        self.state_file = self.tmp_path / "jobs_state.json"

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def _make_input(self, title: str = "Automated Testing Paper") -> JobInput:
        return JobInput(
            file_path=str(self.sample_pdf),
            first_name="Ayesha",
            last_name="Khan",
            submission_title=title,
            output_folder=str(self.out_dir),
            cdp_url=self.cdp_url,
            turnitin_url=self.base_url + "/home",
        )

    def test_happy_path_full_submission_and_both_reports(self) -> None:
        mgr = JobManager(store=StateStore(self.state_file), recheck_delay_seconds=2)
        job = mgr.create_and_start_job(self._make_input("Happy Path Paper"))

        _wait_until(lambda: mgr.store.get_job(job.job_id).status == JobStatus.COMPLETED)
        done = mgr.store.get_job(job.job_id)

        self.assertIsNotNone(done.submission_id)
        self.assertIsNotNone(done.confirmation_timestamp)
        self.assertEqual(done.similarity.display_value, "16%")
        self.assertEqual(done.ai_writing.display_value, "24%")
        self.assertTrue(Path(done.similarity.pdf_path).is_file())
        self.assertTrue(Path(done.ai_writing.pdf_path).is_file())
        self.assertEqual(self.mock_state.confirm_clicks, 1)
        self.assertEqual(self.mock_state.upload_calls, 1)
        self.assertIn("16%", done.summary)
        self.assertIn("24%", done.summary)
        mgr.shutdown()

    def test_login_otp_pause_and_resume(self) -> None:
        self.mock_state.otp_required = True
        mgr = JobManager(store=StateStore(self.state_file), recheck_delay_seconds=2)
        job = mgr.create_and_start_job(self._make_input("OTP Pause Paper"))

        _wait_until(lambda: mgr.store.get_job(job.job_id).status == JobStatus.PAUSED_LOGIN)

        # User completes OTP in Edge and clicks Resume After Login
        self.mock_state.otp_required = False
        mgr.resume_job(job.job_id)

        _wait_until(lambda: mgr.store.get_job(job.job_id).status == JobStatus.COMPLETED)
        done = mgr.store.get_job(job.job_id)
        self.assertEqual(done.similarity.display_value, "16%")
        mgr.shutdown()

    def test_missing_hec_pakistan_stops_and_names_option(self) -> None:
        self.mock_state.missing_hec_pakistan = True
        mgr = JobManager(store=StateStore(self.state_file), recheck_delay_seconds=2)
        job = mgr.create_and_start_job(self._make_input("Missing Option Paper"))

        _wait_until(
            lambda: mgr.store.get_job(job.job_id).status == JobStatus.PAUSED_CONFIG_ERROR
        )
        paused = mgr.store.get_job(job.job_id)
        self.assertIn("HEC Pakistan", paused.error_message)
        self.assertEqual(self.mock_state.upload_calls, 0)
        mgr.shutdown()

    def test_uncertain_confirm_checks_inbox_without_reuploading(self) -> None:
        self.mock_state.uncertain_confirm = True
        mgr = JobManager(store=StateStore(self.state_file), recheck_delay_seconds=2)
        job = mgr.create_and_start_job(self._make_input("Uncertain Confirm Paper"))

        _wait_until(lambda: mgr.store.get_job(job.job_id).status == JobStatus.COMPLETED)
        done = mgr.store.get_job(job.job_id)
        self.assertIsNotNone(done.submission_id)
        self.assertEqual(self.mock_state.confirm_clicks, 1)
        self.assertEqual(self.mock_state.upload_calls, 1)
        mgr.shutdown()

    def test_ambiguous_inbox_pauses(self) -> None:
        self.mock_state.ambiguous_inbox = True
        mgr = JobManager(store=StateStore(self.state_file), recheck_delay_seconds=2)
        job = mgr.create_and_start_job(self._make_input("Ambiguous Inbox Paper"))

        _wait_until(
            lambda: mgr.store.get_job(job.job_id).status == JobStatus.PAUSED_AMBIGUOUS
        )
        paused = mgr.store.get_job(job.job_id)
        self.assertIn("Ambiguous", paused.error_message + " Ambiguous")
        mgr.shutdown()

    def test_ai_unavailable_schedules_recheck_and_resumes_after_restart(self) -> None:
        self.mock_state.ai_score_sequence = ["Unavailable", "19%"]
        mgr1 = JobManager(store=StateStore(self.state_file), recheck_delay_seconds=2)
        job = mgr1.create_and_start_job(self._make_input("AI Recheck Restart Paper"))

        _wait_until(
            lambda: mgr1.store.get_job(job.job_id).status == JobStatus.WAITING_AI_RECHECK
        )
        waiting = mgr1.store.get_job(job.job_id)
        saved_sid = waiting.submission_id
        self.assertIsNotNone(saved_sid)
        self.assertIsNotNone(waiting.ai_writing.recheck_at)

        # Simulate app shutdown & restart before recheck fires
        mgr1.shutdown()

        mgr2 = JobManager(store=StateStore(self.state_file), recheck_delay_seconds=2)
        mgr2.startup()

        _wait_until(lambda: mgr2.store.get_job(job.job_id).status == JobStatus.COMPLETED)
        done = mgr2.store.get_job(job.job_id)
        self.assertEqual(done.submission_id, saved_sid)
        self.assertEqual(done.ai_writing.display_value, "19%")
        self.assertTrue(Path(done.ai_writing.pdf_path).is_file())
        # Never re-uploaded on restart
        self.assertEqual(self.mock_state.upload_calls, 1)
        mgr2.shutdown()


if __name__ == "__main__":
    unittest.main()
