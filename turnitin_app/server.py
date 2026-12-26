from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from .models import JobInput, JobRecord
from .job_manager import JobManager

STATIC_DIR = Path(__file__).parent / "static"


def _pick_file_dialog() -> str:
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    path = filedialog.askopenfilename(
        title="Select PDF or Word Paper",
        filetypes=[
            ("Documents", "*.pdf *.doc *.docx"),
            ("PDF files", "*.pdf"),
            ("Word files", "*.doc *.docx"),
        ],
    )
    root.destroy()
    return path or ""


def _pick_folder_dialog() -> str:
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    path = filedialog.askdirectory(title="Select Folder for Saving Reports")
    root.destroy()
    return path or ""


def create_app(manager: Optional[JobManager] = None) -> FastAPI:
    job_manager = manager or JobManager()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        job_manager.startup()
        yield
        job_manager.shutdown()

    app = FastAPI(title="Turnitin Quick Submit Local Tool", lifespan=lifespan)
    app.state.manager = job_manager

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    def index():
        index_file = STATIC_DIR / "index.html"
        return HTMLResponse(index_file.read_text(encoding="utf-8"))

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    @app.post("/api/pick-file")
    def pick_file():
        try:
            path = _pick_file_dialog()
            return {"path": path}
        except Exception as exc:
            raise HTTPException(
                status_code=501,
                detail=f"Native file picker unavailable ({exc}). Please paste the file path directly.",
            )

    @app.post("/api/pick-folder")
    def pick_folder():
        try:
            path = _pick_folder_dialog()
            return {"path": path}
        except Exception as exc:
            raise HTTPException(
                status_code=501,
                detail=f"Native folder picker unavailable ({exc}). Please paste the folder path directly.",
            )

    @app.get("/api/jobs", response_model=list[JobRecord])
    def list_jobs():
        return job_manager.store.list_jobs()

    @app.post("/api/jobs", response_model=JobRecord)
    def create_job(payload: JobInput):
        try:
            return job_manager.create_and_start_job(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/jobs/{job_id}", response_model=JobRecord)
    def get_job(job_id: str):
        job = job_manager.store.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        return job

    @app.post("/api/jobs/{job_id}/resume", response_model=JobRecord)
    def resume_job(job_id: str):
        try:
            return job_manager.resume_job(job_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Job not found")

    @app.post("/api/jobs/{job_id}/recheck-ai", response_model=JobRecord)
    def recheck_ai(job_id: str):
        try:
            return job_manager.recheck_ai_now(job_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Job not found")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/jobs/{job_id}/download/{report_type}")
    def download_report(job_id: str, report_type: str):
        job = job_manager.store.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")

        if report_type == "similarity":
            pdf_path = job.similarity.pdf_path
        elif report_type == "ai":
            pdf_path = job.ai_writing.pdf_path
        else:
            raise HTTPException(status_code=400, detail="report_type must be 'similarity' or 'ai'")

        if not pdf_path or not Path(pdf_path).is_file():
            raise HTTPException(status_code=404, detail="Report PDF has not been saved yet.")

        return FileResponse(
            path=pdf_path,
            media_type="application/pdf",
            filename=Path(pdf_path).name,
        )

    return app
