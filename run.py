from __future__ import annotations

import threading
import webbrowser

import uvicorn

from turnitin_app.config import APP_HOST, APP_PORT
from turnitin_app.server import create_app


def main() -> None:
    url = f"http://{APP_HOST}:{APP_PORT}"
    threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app(), host=APP_HOST, port=APP_PORT, log_level="info")


if __name__ == "__main__":
    main()
