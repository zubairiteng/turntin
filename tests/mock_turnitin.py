from __future__ import annotations

import email
import html
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse


class MockTurnitinState:
    def __init__(self) -> None:
        self.signed_in: bool = True
        self.otp_required: bool = False
        self.missing_hec_pakistan: bool = False
        self.uncertain_confirm: bool = False
        self.ambiguous_inbox: bool = False
        self.similarity_score: str = "16%"
        self.ai_score_sequence: List[str] = ["24%"]
        self.ai_check_calls: int = 0
        self.confirm_clicks: int = 0
        self.upload_calls: int = 0
        self.next_id: int = 20001001
        self.pending_upload: Optional[Dict[str, str]] = None
        self.submissions: List[Dict[str, Any]] = []

    def reset(self) -> None:
        self.signed_in = True
        self.otp_required = False
        self.missing_hec_pakistan = False
        self.uncertain_confirm = False
        self.ambiguous_inbox = False
        self.similarity_score = "16%"
        self.ai_score_sequence = ["24%"]
        self.ai_check_calls = 0
        self.confirm_clicks = 0
        self.upload_calls = 0
        self.pending_upload = None
        self.submissions = []


def _minimal_pdf(label: str) -> bytes:
    content = f"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n% {label}\n%%EOF\n"
    return content.encode("utf-8")


def start_mock_turnitin_server() -> tuple[ThreadingHTTPServer, MockTurnitinState, str]:
    state = MockTurnitinState()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_html(self, body: str, status: int = 200) -> None:
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _send_pdf(self, filename: str, label: str) -> None:
            data = _minimal_pdf(label)
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _redirect(self, location: str) -> None:
            self.send_response(302)
            self.send_header("Location", location)
            self.end_headers()

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if not state.signed_in or state.otp_required:
                if state.otp_required:
                    self._send_html(
                        """<html><body><h1>Two-Factor Authentication</h1>
                        <input type="text" name="otp" placeholder="Enter OTP" />
                        <button type="submit">Verify</button></body></html>"""
                    )
                else:
                    self._send_html(
                        """<html><body><h1>Turnitin Sign In</h1>
                        <form><input type="password" name="password" /><button>Log In</button></form></body></html>"""
                    )
                return

            if path == "/" or path == "/home":
                self._send_html(
                    """<html><body>
                    <h1>Turnitin Instructor Home</h1>
                    <nav>
                      <a href="/quick-submit" data-testid="quick-submit-nav">Quick Submit</a>
                      <a href="/inbox" data-testid="inbox-nav">Assignment Inbox</a>
                    </nav>
                    </body></html>"""
                )
                return

            if path == "/quick-submit":
                hec_html = (
                    ""
                    if state.missing_hec_pakistan
                    else '<label><input type="checkbox" name="hec_pakistan" /> HEC Pakistan</label><br/>'
                )
                self._send_html(
                    f"""<html><body>
                    <h1>Quick Submit</h1>
                    <form method="POST" action="/quick-submit">
                      <label><input type="checkbox" name="internet" /> Search the internet</label><br/>
                      <label><input type="checkbox" name="student_papers" /> Search student papers</label><br/>
                      <label><input type="checkbox" name="periodicals" /> Search periodicals, journals &amp; publications</label><br/>
                      {hec_html}
                      <label>Submit papers to:
                        <select name="repository">
                          <option value="standard">Standard paper repository</option>
                          <option value="no_repository">No Repository</option>
                        </select>
                      </label><br/>
                      <button type="submit">Submit</button>
                    </form>
                    </body></html>"""
                )
                return

            if path == "/upload":
                self._send_html(
                    """<html><body>
                    <h1>Single File Upload</h1>
                    <form method="POST" action="/upload" enctype="multipart/form-data">
                      <label>First name <input type="text" name="first_name" /></label><br/>
                      <label>Last name <input type="text" name="last_name" /></label><br/>
                      <label>Submission title <input type="text" name="submission_title" /></label><br/>
                      <button type="button" data-testid="from-this-computer">From this computer</button><br/>
                      <input type="file" name="paper_file" /><br/>
                      <button type="submit">Upload</button>
                    </form>
                    </body></html>"""
                )
                return

            if path == "/preview":
                p = state.pending_upload or {"filename": "unknown.pdf", "title": "Unknown"}
                self._send_html(
                    f"""<html><body>
                    <h1>Submission Preview</h1>
                    <div>File: <strong>{html.escape(p['filename'])}</strong></div>
                    <div>Title: <strong>{html.escape(p['title'])}</strong></div>
                    <form method="POST" action="/confirm">
                      <button type="submit">Confirm</button>
                    </form>
                    </body></html>"""
                )
                return

            if path == "/inbox":
                rows_html = []
                for sub in state.submissions:
                    sid = html.escape(sub["id"])
                    title = html.escape(sub["title"])
                    sim = html.escape(sub["similarity"])
                    rows_html.append(
                        f'<tr data-testid="inbox-row" data-submission-id="{sid}">'
                        f"<td>{sid}</td>"
                        f"<td>{title}</td>"
                        f'<td><a class="similarity-link" data-testid="similarity-link" href="/studio?id={sid}">{sim}</a></td>'
                        f"</tr>"
                    )
                self._send_html(
                    f"""<html><body>
                    <h1>Assignment Inbox</h1>
                    <a href="/inbox" data-testid="inbox-nav">Refresh Inbox</a>
                    <table>
                      <thead><tr><th>ID</th><th>Title</th><th>Similarity</th></tr></thead>
                      <tbody>{"".join(rows_html)}</tbody>
                    </table>
                    </body></html>"""
                )
                return

            if path == "/studio":
                sid = qs.get("id", [""])[0]
                sub = next((s for s in state.submissions if s["id"] == sid), None)
                sim = sub["similarity"] if sub else state.similarity_score

                idx = min(state.ai_check_calls, len(state.ai_score_sequence) - 1)
                ai_val = state.ai_score_sequence[idx]
                state.ai_check_calls += 1

                ai_dl_html = (
                    f'<a href="/download-ai?id={html.escape(sid)}" data-testid="download-ai-report">Download AI Report</a>'
                    if ai_val.lower() not in {"unavailable", "pending", "--"}
                    else ""
                )
                self._send_html(
                    f"""<html><body>
                    <h1>Feedback Studio</h1>
                    <div>Submission ID: {html.escape(sid)}</div>
                    <div data-testid="similarity-percentage">{html.escape(sim)}</div>
                    <a href="/download-sim?id={html.escape(sid)}" data-testid="download-current-view">Current View</a>
                    <hr/>
                    <h2>AI Writing Detection</h2>
                    <div data-testid="ai-writing-score">{html.escape(ai_val)}</div>
                    {ai_dl_html}
                    </body></html>"""
                )
                return

            if path == "/download-sim":
                sid = qs.get("id", [""])[0]
                self._send_pdf(f"similarity_{sid}.pdf", f"Similarity Report {sid}")
                return

            if path == "/download-ai":
                sid = qs.get("id", [""])[0]
                self._send_pdf(f"ai_{sid}.pdf", f"AI Writing Report {sid}")
                return

            self._send_html("Not found", status=404)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length) if length > 0 else b""

            if path == "/quick-submit":
                self._redirect("/upload")
                return

            if path == "/upload":
                state.upload_calls += 1
                ctype = self.headers.get("Content-Type", "")
                msg = email.message_from_bytes(
                    f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + raw_body
                )
                fields: Dict[str, str] = {}
                filename = "paper.pdf"
                if msg.is_multipart():
                    for part in msg.walk():
                        disp = part.get("Content-Disposition", "")
                        if not disp or "name=" not in disp:
                            continue
                        name = part.get_param("name", header="Content-Disposition")
                        fname = part.get_filename()
                        payload = part.get_payload(decode=True) or b""
                        if fname:
                            filename = fname
                        elif name:
                            fields[name] = payload.decode("utf-8", errors="replace")
                state.pending_upload = {
                    "first_name": fields.get("first_name", ""),
                    "last_name": fields.get("last_name", ""),
                    "title": fields.get("submission_title", "Untitled"),
                    "filename": filename,
                }
                self._redirect("/preview")
                return

            if path == "/confirm":
                state.confirm_clicks += 1
                sid = str(state.next_id)
                state.next_id += 1
                p = state.pending_upload or {"title": "Untitled", "filename": "paper.pdf"}
                state.submissions.append(
                    {
                        "id": sid,
                        "title": p["title"],
                        "similarity": state.similarity_score,
                    }
                )
                if state.ambiguous_inbox:
                    state.submissions.append(
                        {
                            "id": sid,
                            "title": p["title"],
                            "similarity": state.similarity_score,
                        }
                    )

                if state.uncertain_confirm:
                    # Simulate a confirmation page missing the ID even though submission was saved
                    self._send_html(
                        "<html><body><h1>Processing...</h1><p>Status unavailable.</p></body></html>"
                    )
                    return

                self._send_html(
                    f"""<html><body>
                    <h1>Submission Confirmed</h1>
                    <div data-testid="submission-id">Submission ID: {sid}</div>
                    <a href="/inbox" data-testid="inbox-nav">Go to Assignment Inbox</a>
                    </body></html>"""
                )
                return

            self._send_html("Not found", status=404)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, state, f"http://127.0.0.1:{port}"
