from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from turnitin_app.models import (
    AIWritingResult,
    JobInput,
    JobRecord,
    JobStatus,
    SimilarityResult,
)
from turnitin_app.state_store import StateStore
from turnitin_app.summary import build_results_summary


class TestStateAndSummary(unittest.TestCase):
    def test_state_store_persistence_and_pending_rechecks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "state.json"
            store1 = StateStore(state_file)
            job = JobRecord(
                job_id="job123",
                status=JobStatus.WAITING_AI_RECHECK,
                submission_id="987654321",
                inputs=JobInput(
                    file_path="/tmp/paper.pdf",
                    first_name="Ali",
                    last_name="Raza",
                    submission_title="Thesis Draft",
                    output_folder=tmp,
                ),
                ai_writing=AIWritingResult(
                    status_label="Unavailable",
                    recheck_at="2026-12-26T13:00:00+00:00",
                ),
            )
            store1.upsert_job(job)

            # Simulate app restart with a fresh StateStore
            store2 = StateStore(state_file)
            pending = store2.get_pending_rechecks()
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0].job_id, "job123")
            self.assertEqual(pending[0].submission_id, "987654321")

    def test_summary_never_shows_missing_or_suppressed_as_zero(self) -> None:
        job = JobRecord(
            job_id="j1",
            status=JobStatus.COMPLETED,
            submission_id="555111",
            inputs=JobInput(
                file_path="/tmp/paper.pdf",
                first_name="Sara",
                last_name="Ahmed",
                submission_title="AI Ethics",
                output_folder="/tmp/out",
            ),
            similarity=SimilarityResult(
                display_value="14%",
                status_label="Available",
                pdf_path="/tmp/out/sim.pdf",
            ),
            ai_writing=AIWritingResult(
                display_value=None,
                status_label="Unavailable",
                recheck_at="2026-12-26T13:10:00+00:00",
            ),
        )
        summary = build_results_summary(job)
        self.assertIn("14%", summary)
        self.assertIn("Unavailable", summary)
        self.assertNotIn("0%", summary)

        # Suppressed AI score (*%)
        job.ai_writing.display_value = "*% (1-19%)"
        job.ai_writing.status_label = "Suppressed / Below 20% threshold"
        summary2 = build_results_summary(job)
        self.assertIn("*% (1-19%)", summary2)
        self.assertNotIn("0%", summary2)


if __name__ == "__main__":
    unittest.main()
