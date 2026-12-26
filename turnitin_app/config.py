from __future__ import annotations

import os
from pathlib import Path

APP_HOST = os.environ.get("TURNITIN_APP_HOST", "127.0.0.1")
APP_PORT = int(os.environ.get("TURNITIN_APP_PORT", "8765"))

EDGE_CDP_URL = os.environ.get("TURNITIN_EDGE_CDP_URL", "http://127.0.0.1:9222")

# Default Turnitin domains to recognize an open/pinned tab
DEFAULT_TURNITIN_DOMAINS = (
    "turnitin.com",
    "turnitinuk.com",
)

# Optional override for local testing or custom institutional portals
DEFAULT_TURNITIN_URL = (
    "https://www.turnitin.com/t_home.asp?login=1&svr=01&lang=en_us&r=2.68477927684643"
)
CUSTOM_TURNITIN_URL = os.environ.get("TURNITIN_BASE_URL", "").strip()

DATA_DIR = Path(
    os.environ.get(
        "TURNITIN_DATA_DIR",
        str(Path.home() / ".turnitin_quick_submit"),
    )
)
STATE_FILE = DATA_DIR / "jobs_state.json"

AI_RECHECK_DELAY_SECONDS = int(os.environ.get("TURNITIN_AI_RECHECK_SECONDS", "600"))

ALLOWED_EXTENSIONS = {".pdf", ".doc", ".docx"}

# Required Quick Submit options
REQUIRED_SEARCH_OPTIONS = (
    "Search the internet",
    "Search student papers",
    "Search periodicals, journals & publications",
    "HEC Pakistan",
)
REQUIRED_REPOSITORY_OPTION = "No Repository"
