"""Hardened Pure-Python HTTP Server for Schrodinger's Linux Box.

Zero third-party dependencies. Runs natively on a Fly.io Sprite via:
  sprite-env services create schrodinger --cmd python3 --args /app/server.py --http-port 8080

Security controls (mandatory-secure-web-skills):
- Strict CSP (no unsafe-inline / unsafe-eval), X-Frame-Options: DENY, nosniff, no-store
- Strict HTTP method allow-list (GET, POST only)
- Per-IP sliding-window rate limiting on all /api/* endpoints
- Bounded JSON request body size & strict input validation
- Realpath traversal protection for static assets
- Listens on 127.0.0.1 by default for local testing; binds 0.0.0.0 only when
  running inside a Fly Sprite (or when SPRITE_BIND_HOST is explicitly set).
"""

from __future__ import annotations

import collections
import datetime
import json
import mimetypes
import os
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from checkpoint import (
    create_checkpoint,
    is_sprite_runtime,
    list_checkpoints,
    schedule_restore,
    snapshot_directory_manifest,
    validate_checkpoint_id,
)
from connectors import ConnectorHub, validate_public_https_url
from detonator import (
    CURATED_SPECIMENS,
    SANDBOX_DIR,
    audit_sprite_secrets,
    init_storage,
    list_local_ledger,
    run_detonation,
)

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = (APP_DIR / "static").resolve()
MAX_JSON_BODY_BYTES = 65536
BOOT_TIME_UTC = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
BOOT_MONOTONIC = time.monotonic()

# TODO(security): Public unauthenticated arbitrary Python code execution is disabled by
# default on public Sprite URLs to prevent abuse; only curated specimens, Apify URLs,
# Box files, and static custom-text inspection run publicly unless ENABLE_CUSTOM_EXEC=1.
ENABLE_CUSTOM_EXEC = os.environ.get("ENABLE_CUSTOM_EXEC", "0") == "1"

# TODO(security): Public hackathon demo endpoints are intentionally readable/triggerable
# by Fly.io judges visiting the public Sprite URL without user accounts; write/detonate/wipe
# actions are bounded by strict per-IP rate limiting, input validation, and Firecracker isolation.


class SlidingWindowRateLimiter:
    def __init__(self, max_requests: int, window_seconds: int) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, collections.deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            dq = self._hits.setdefault(key, collections.deque())
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= self.max_requests:
                return False
            dq.append(now)
            return True


HUB = ConnectorHub()
READ_LIMITER = SlidingWindowRateLimiter(max_requests=120, window_seconds=60)
ACTION_LIMITER = SlidingWindowRateLimiter(max_requests=20, window_seconds=60)


class SchrodingerHandler(BaseHTTPRequestHandler):
    server_version = "SchrodingerBunker/1.0"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:
        # Minimal structured logging without ever logging request bodies or tokens
        ts = datetime.datetime.now(datetime.timezone.utc).strftime("%H:%M:%S")
        print(f"[{ts}] {self.command} {self.path.split('?')[0]}", flush=True)

    def _client_ip(self) -> str:
        forwarded = self.headers.get("Fly-Client-IP") or self.headers.get("X-Forwarded-For", "")
        if forwarded:
            return forwarded.split(",")[0].strip()[:64]
        return str(self.client_address[0])[:64]

    def _send_security_headers(self) -> None:
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Cache-Control", "no-store")

    def _send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self._send_security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length_str = self.headers.get("Content-Length", "0")
        try:
            length = int(length_str)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length") from exc
        if length < 0 or length > MAX_JSON_BODY_BYTES:
            raise ValueError("Request body exceeds 64KB limit")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Malformed JSON payload") from exc
        if not isinstance(parsed, dict):
            raise ValueError("JSON body must be an object")
        return parsed

    def _serve_static(self, rel_path: str) -> None:
        clean_rel = "index.html" if rel_path in ("", "/") else rel_path.lstrip("/")
        if ".." in clean_rel or "\\" in clean_rel:
            self._send_json({"error": "Invalid path"}, status=HTTPStatus.BAD_REQUEST)
            return
        candidate = (STATIC_DIR / clean_rel).resolve()
        if not str(candidate).startswith(str(STATIC_DIR) + os.sep) or not candidate.is_file():
            self._send_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return
        ctype, _ = mimetypes.guess_type(str(candidate))
        content = candidate.read_bytes()
        self.send_response(HTTPStatus.OK)
        self._send_security_headers()
        self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    # Strict HTTP method allow-list: only GET and POST
    def _reject_method(self) -> None:
        self._send_json({"error": "Method not allowed"}, status=HTTPStatus.METHOD_NOT_ALLOWED)

    do_PUT = _reject_method
    do_DELETE = _reject_method
    do_PATCH = _reject_method
    do_OPTIONS = _reject_method
    do_TRACE = _reject_method

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path.startswith("/api/"):
            if not READ_LIMITER.allow(self._client_ip()):
                self._send_json({"error": "Rate limit exceeded"}, status=HTTPStatus.TOO_MANY_REQUESTS)
                return

        try:
            if path == "/api/health":
                self._send_json(
                    {
                        "ok": True,
                        "boot_time_utc": BOOT_TIME_UTC,
                        "uptime_seconds": round(time.monotonic() - BOOT_MONOTONIC, 2),
                        "in_sprite": is_sprite_runtime(),
                        "sandbox_files_count": len(snapshot_directory_manifest(SANDBOX_DIR)),
                    }
                )
                return

            if path == "/api/status":
                force_refresh = "refresh=1" in parsed.query
                connectors = HUB.discover(force=force_refresh)
                checkpoints = list_checkpoints()
                secret_audit = audit_sprite_secrets()
                sandbox_manifest = snapshot_directory_manifest(SANDBOX_DIR)
                self._send_json(
                    {
                        "ok": True,
                        "boot_time_utc": BOOT_TIME_UTC,
                        "uptime_seconds": round(time.monotonic() - BOOT_MONOTONIC, 2),
                        "in_sprite": is_sprite_runtime(),
                        "custom_exec_enabled": ENABLE_CUSTOM_EXEC,
                        "connectors": connectors,
                        "checkpoints": checkpoints,
                        "secret_audit": secret_audit,
                        "sandbox_files": sorted(sandbox_manifest.keys()),
                        "local_ledger": list_local_ledger(limit=10),
                        "specimens": [
                            {
                                "id": s["id"],
                                "title": s["title"],
                                "badge": s["badge"],
                                "risk_hint": s["risk_hint"],
                                "description": s["description"],
                                "kind": s["kind"],
                            }
                            for s in CURATED_SPECIMENS.values()
                        ],
                    }
                )
                return

            if path == "/api/conspiracy":
                board = HUB.query_conspiracy_board(
                    "malware credential heist prompt injection postinstall recipe web harvest detonation",
                    top_k=16,
                )
                self._send_json({"ok": True, "board": board})
                return

            if path == "/api/box/files":
                box_files = HUB.list_box_files("0")
                self._send_json({"ok": True, "box": box_files})
                return

            if path.startswith("/api/"):
                self._send_json({"error": "Unknown API endpoint"}, status=HTTPStatus.NOT_FOUND)
                return

            self._serve_static(path)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
        except Exception:
            self._send_json({"error": "Internal bunker error"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if not ACTION_LIMITER.allow(self._client_ip()):
            self._send_json({"error": "Rate limit exceeded"}, status=HTTPStatus.TOO_MANY_REQUESTS)
            return

        try:
            body = self._read_json_body()

            if path == "/api/detonate":
                mode = str(body.get("mode") or "curated").strip()
                specimen_id = str(body.get("specimen_id") or "").strip() or None
                custom_text = str(body.get("custom_text") or "") or None
                target_url = str(body.get("target_url") or "").strip() or None
                box_file_id = str(body.get("box_file_id") or "").strip() or None

                if mode == "apify_url" and target_url:
                    validate_public_https_url(target_url)

                report = run_detonation(
                    hub=HUB,
                    mode=mode,
                    specimen_id=specimen_id,
                    custom_text=custom_text,
                    target_url=target_url,
                    box_file_id=box_file_id,
                    allow_custom_exec=ENABLE_CUSTOM_EXEC,
                )
                self._send_json({"ok": True, "report": report})
                return

            if path == "/api/checkpoint/baseline":
                comment = str(body.get("comment") or "clean-baseline")
                res = create_checkpoint(comment=comment)
                self._send_json({"ok": res["ok"], "checkpoint": res})
                return

            if path == "/api/wipe":
                cp_info = list_checkpoints()
                requested = str(body.get("checkpoint_id") or "").strip()
                target_id = validate_checkpoint_id(
                    requested or cp_info.get("clean_baseline_id") or "v0"
                )
                res = schedule_restore(target_id, SANDBOX_DIR, delay_seconds=0.9)
                self._send_json(
                    {"ok": res["ok"], "wipe": res},
                    status=HTTPStatus.ACCEPTED if res["ok"] else HTTPStatus.INTERNAL_SERVER_ERROR,
                )
                return

            self._send_json({"error": "Unknown API endpoint"}, status=HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
        except Exception:
            self._send_json({"error": "Detonation failed internally"}, status=HTTPStatus.INTERNAL_SERVER_ERROR)


def create_server(host: str | None = None, port: int | None = None) -> ThreadingHTTPServer:
    init_storage()
    # Listen on 127.0.0.1 for local testing; only bind 0.0.0.0 inside Fly Sprite runtime
    default_host = "0.0.0.0" if is_sprite_runtime() else "127.0.0.1"
    bind_host = host or os.environ.get("SPRITE_BIND_HOST", default_host)
    bind_port = int(port if port is not None else os.environ.get("PORT", "8080"))
    return ThreadingHTTPServer((bind_host, bind_port), SchrodingerHandler)


def main() -> None:
    srv = create_server()
    addr, port = srv.server_address
    print(
        f"Schrodinger's Linux Box online at http://{addr}:{port} "
        f"(sprite_runtime={is_sprite_runtime()})",
        flush=True,
    )
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
