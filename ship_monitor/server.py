"""Loopback-only UI server, with per-run capability URL and no remote assets."""
from __future__ import annotations

import json
import logging
import mimetypes
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

LOG = logging.getLogger(__name__)


class DesktopServer:
    def __init__(self, application, web_root: Path, *, port: int = 0):
        self.application = application
        self.root = web_root.resolve()
        self.prefix = "/" + secrets.token_urlsafe(24) + "/"
        owner = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "ShipMonitor"

            def setup(self):
                super().setup()
                self.connection.settimeout(5)

            def log_message(self, _format, *args):
                # Never log the capability URL.
                pass

            def end_headers(self):
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'none'")
                super().end_headers()

            def _path(self) -> str | None:
                if self.headers.get("Host") != owner.authority:
                    self._json({"error": "Invalid host"}, 403)
                    return None
                origin = self.headers.get("Origin")
                if origin is not None and origin != f"http://{owner.authority}":
                    self._json({"error": "Invalid origin"}, 403)
                    return None
                path = unquote(urlsplit(self.path).path)
                if not path.startswith(owner.prefix):
                    self._json({"error": "Not found"}, 404)
                    return None
                return path[len(owner.prefix):]

            def _json(self, value, status=200):
                body = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = self._path()
                if path is None:
                    return
                if path == "api/state":
                    self._json(owner.application.snapshot())
                    return
                candidate = (owner.root / (path or "index.html")).resolve()
                if not candidate.is_relative_to(owner.root) or not candidate.is_file():
                    self._json({"error": "Not found"}, 404)
                    return
                allowed = {".html", ".css", ".js", ".svg", ".txt", ".ico", ".glb"}
                if candidate.suffix.lower() not in allowed:
                    self._json({"error": "Not found"}, 404)
                    return
                body = candidate.read_bytes()
                content_type = {".js": "text/javascript", ".css": "text/css", ".html": "text/html",
                                ".glb": "model/gltf-binary"}.get(candidate.suffix, mimetypes.guess_type(candidate.name)[0] or "application/octet-stream")
                self.send_response(200)
                self.send_header("Content-Type", content_type + ("; charset=utf-8" if candidate.suffix in {".html", ".css", ".js"} else ""))
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                path = self._path()
                if path is None:
                    return
                if path != "api/action":
                    self._json({"error": "Not found"}, 404)
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= 4096:
                        raise ValueError("Invalid request size")
                    if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                        raise ValueError("JSON is required")
                    payload = json.loads(self.rfile.read(length))
                    if not isinstance(payload, dict):
                        raise TypeError("Expected an object")
                    owner.application.action(payload)
                    self._json({"ok": True})
                except (ValueError, TypeError, KeyError) as error:
                    self._json({"error": str(error)}, 400)
                except Exception:
                    LOG.exception("Desktop action failed")
                    self._json({"error": "The action failed. See this app's log."}, 500)

        self.http = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.http.daemon_threads = True
        self.authority = f"127.0.0.1:{self.http.server_port}"
        self.url = f"http://{self.authority}{self.prefix}"
        self._thread = threading.Thread(target=self.http.serve_forever, name="ship-ui", daemon=True)

    def start(self):
        self._thread.start()

    def close(self):
        self.http.shutdown()
        self.http.server_close()
        self._thread.join(timeout=2.0)
