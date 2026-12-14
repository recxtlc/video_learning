"""
video-web - the web app on your own machine: upload a course, then read the notes,
practise flashcards and quizzes, take ISTQB mock exams, try Feynman mode and browse
chapters in the browser.

  video-web                         http://127.0.0.1:8765, data in .\\video-learning-data
  video-web --data "C:\\Learning" --port 9000

Uses the same code as the AWS version (see infra/), with files in a local folder,
Whisper for speech-to-text and the Claude API (ANTHROPIC_API_KEY or `ant auth login`).
"""
from __future__ import annotations

import argparse
import mimetypes
import queue
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from ..llm import DEFAULT_MODEL, get_client
from .api import API
from .db import LocalDB
from .pipeline import LocalTranscriber, Pipeline
from .store import LocalStore

WEB = Path(__file__).parent / "web"


class Worker:
    """Runs pipeline steps one at a time in a background thread."""

    def __init__(self):
        self.q: queue.Queue = queue.Queue()
        self.pipeline: Pipeline | None = None

    def enqueue(self, course_id: str, step: str) -> None:
        self.q.put((course_id, step))

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        while True:
            course_id, step = self.q.get()
            self.pipeline.run(course_id, step)


def make_app(data: Path, token: str = "", model: str = DEFAULT_MODEL, client_factory=get_client,
             whisper_model: str = "small"):
    store, db, worker = LocalStore(data / "files"), LocalDB(data / "courses.json"), Worker()
    worker.pipeline = Pipeline(store, db, worker.enqueue, LocalTranscriber(whisper_model), model, client_factory)
    api = API(store, db, worker.enqueue, token, model, client_factory, local_uploads=True)
    return api, worker


def handler_for(api: API):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # quieter console
            if not self.path.startswith("/api/courses/") or "500" in str(args):
                sys.stderr.write("%s\n" % (fmt % args))

        def _send(self, status, ctype, data: bytes):
            self.send_response(status)
            self.send_header("content-type", ctype)
            self.send_header("content-length", str(len(data)))
            self.send_header("cache-control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _api(self, method):
            url = urlsplit(self.path)
            n = int(self.headers.get("content-length") or 0)
            body = self.rfile.read(n) if n else b""
            self._send(*api.handle(method, url.path, url.query, body, dict(self.headers)))

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path.startswith("/api/"):
                return self._api("GET")
            if url.path == "/config.js":
                return self._send(200, "text/javascript", b'window.VL_CONFIG = {apiBase: "", local: true};')
            rel = url.path.lstrip("/") or "index.html"
            path = (WEB / rel).resolve()
            if WEB.resolve() not in path.parents or not path.is_file():
                path = WEB / "index.html"
            ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            self._send(200, ctype + ("; charset=utf-8" if ctype.startswith("text/") or ctype.endswith("javascript") else ""), path.read_bytes())

        def do_POST(self):
            self._api("POST")

        def do_PUT(self):
            self._api("PUT")

        def do_DELETE(self):
            self._api("DELETE")

    return Handler


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="video-web", description="Run the video learning web app locally.")
    ap.add_argument("--data", type=Path, default=Path.cwd() / "video-learning-data", help="where courses are kept")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--token", default="", help="require this access token (when sharing on a network)")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--whisper-model", default="small")
    args = ap.parse_args(argv)

    api, worker = make_app(args.data.resolve(), args.token, args.model, whisper_model=args.whisper_model)
    worker.start()
    server = ThreadingHTTPServer((args.host, args.port), handler_for(api))
    print(f"Video learning app: http://{args.host}:{args.port}   (data in {args.data.resolve()})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
