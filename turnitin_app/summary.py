from __future__ import annotations

from .models import AIWritingResult, JobRecord, SimilarityResult


def _format_similarity_phrase(sim: SimilarityResult) -> str:
    if sim.display_value:
        return f"Similarity score is {sim.display_value}"
    if sim.status_label:
        return f"Similarity status is {sim.status_label}"
    return "Similarity score is unavailable"


def _format_ai_phrase(ai: AIWritingResult) -> str:
    if ai.display_value:
        return f"AI writing detection is {ai.display_value}"
    if ai.status_label:
        return f"AI writing detection status is {ai.status_label}"
    return "AI writing detection is unavailable"


def build_results_summary(job: JobRecord) -> str:
    """Build a 2-3 line summary from actual Turnitin results.

    Never converts a missing, suppressed, or unavailable score into 0 or 0%.
    """
    title = job.inputs.submission_title
    sid = job.submission_id or "pending ID"
    line1 = f"Submission \"{title}\" (ID: {sid}) was processed via Turnitin Quick Submit."

    sim_phrase = _format_similarity_phrase(job.similarity)
    ai_phrase = _format_ai_phrase(job.ai_writing)
    line2 = f"{sim_phrase}; {ai_phrase}."

    saved_parts: list[str] = []
    if job.similarity.pdf_path:
        saved_parts.append("Similarity PDF saved")
    if job.ai_writing.pdf_path:
        saved_parts.append("AI Writing PDF saved")

    if saved_parts:
        line3 = " and ".join(saved_parts) + " to the selected output folder."
    elif job.ai_writing.recheck_at:
        line3 = (
            f"AI Writing report was unavailable; automatic recheck scheduled for "
            f"{job.ai_writing.recheck_at}."
        )
    else:
        line3 = "Check the report download buttons and saved paths below for available files."

    return "\n".join([line1, line2, line3])
