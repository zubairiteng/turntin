# Turnitin Quick Submit — Windows Edge Automation Tool

A local Windows tool with a clean web UI (`http://127.0.0.1:8765`) that automates Turnitin **Quick Submit** inside your existing, signed-in **Microsoft Edge** browser.

## Key Capabilities

- **Reuses your active Edge session**: Connects over Chrome DevTools Protocol (`--remote-debugging-port=9222`) to your signed-in Microsoft Edge window and locates your open/pinned Turnitin tab.
- **Login & OTP pause/resume**: If your session is signed out or prompts for OTP/2FA, the run pauses cleanly (`PAUSED_LOGIN`) so you can sign in inside Edge and click **Resume After Login**.
- **Strict Quick Submit verification**: Enables and verifies **Search the internet**, **Search student papers**, **Search periodicals, journals & publications**, **HEC Pakistan**, and **No Repository** before clicking **Submit**. Stops and names any missing or unverified option.
- **Idempotent Single File Upload & Confirm**: Verifies the preview file and title, clicks **Confirm** once, and records the Turnitin submission ID and confirmation timestamp. If the outcome after **Confirm** is uncertain, it checks the inbox for an existing submission first and never retries confirmation or upload automatically.
- **Separate Similarity & AI Writing Reports**:
  - Refreshes the assignment inbox, locates the row by **ID and title** (pauses if ambiguous), opens **Feedback Studio**, records the exact similarity score, and saves the **Current View PDF** to your chosen folder.
  - Checks **AI Writing Detection**, records the exact Turnitin result or status label (never showing missing/suppressed scores as `0`), and saves its PDF.
  - If AI Writing Detection is unavailable, schedules an automatic recheck **10 minutes later** and persists the state to disk (`~/.turnitin_quick_submit/jobs_state.json`) so restarting the app resumes pending rechecks from the saved submission ID.
- **Local-only results**: Separate **Download Similarity Report** and **Download AI Writing Report** buttons, exact saved paths, a 2–3 line summary of actual results, and no emailing.

---

## Windows Setup Instructions

### 1. Prerequisites
- **Windows 10 / 11** with **Microsoft Edge** installed.
- **Python 3.10+** installed (with `Add Python to PATH` checked during installation).

### 2. Install Dependencies (One-Time)
Open PowerShell or Command Prompt in this folder and run:

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

*(Or simply double-click `run_app.bat`, which creates `.venv` and installs `requirements.txt` automatically.)*

### 3. Start Microsoft Edge with Remote Debugging
To allow the tool to reuse your existing signed-in Edge profile and pinned Turnitin tab:

1. **Close all running Microsoft Edge windows** (check Task Manager / system tray if needed so Edge isn't running in the background without the debugging flag).
2. Run **`start_edge_debug.bat`** (or `.\start_edge_debug.ps1`).
3. In the Edge window that opens, make sure your **Turnitin** tab is open/pinned and signed in.

### 4. Launch the Tool
Double-click **`run_app.bat`** (or run `python run.py`).

Your browser will open **`http://127.0.0.1:8765`**:
1. Select your local **PDF or Word** file (`.pdf`, `.doc`, `.docx`) using **Browse…** (or paste the path).
2. Enter **First Name**, **Last Name**, and **Submission Title**.
3. Select the **Local Folder for Saving Reports**.
4. Click **Start Quick Submit** and watch the live stage timeline, timestamps, submission ID, and report downloads.

---

## Environment Variables (Optional)

- `TURNITIN_EDGE_CDP_URL`: Default `http://127.0.0.1:9222`
- `TURNITIN_APP_HOST`: Default `127.0.0.1`
- `TURNITIN_APP_PORT`: Default `8765`
- `TURNITIN_DATA_DIR`: Default `~/.turnitin_quick_submit`
- `TURNITIN_AI_RECHECK_SECONDS`: Default `600` (10 minutes)

## When a report does not download automatically
Turnitin changes its Feedback Studio page often. The tool first clicks Download itself. If no file arrives,
the progress list asks you to download it in the browser; you have 3 minutes and the tool saves the file.
A missing score is shown as unavailable, never as 0%.

Tests run against a mock Turnitin page, not the real site. Check the first real run yourself.
