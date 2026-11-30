"""Unit, integration, and security verification tests on 127.0.0.1."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

# Isolate test runtime data in a temp directory
_TMP_DATA = tempfile.mkdtemp(prefix="schrodinger-test-")
os.environ["SCHRODINGER_DATA_DIR"] = _TMP_DATA

import checkpoint  # noqa: E402
import connectors  # noqa: E402
import server  # noqa: E402


class TestSchrodingerBox(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.httpd = server.create_server(host="127.0.0.1", port=0)
        cls.port = cls.httpd.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def _req(self, path: str, method: str = "GET", payload: dict | None = None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if data else {}
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, dict(resp.headers), resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read().decode("utf-8")

    def test_security_headers_and_static_serving(self) -> None:
        status, headers, body = self._req("/")
        self.assertEqual(status, 200)
        self.assertIn("SCHRÖDINGER'S LINUX BOX", body)
        lower_h = {k.lower(): v for k, v in headers.items()}
        self.assertIn("default-src 'self'", lower_h["content-security-policy"])
        self.assertNotIn("unsafe-inline", lower_h["content-security-policy"])
        self.assertEqual(lower_h["x-content-type-options"], "nosniff")
        self.assertEqual(lower_h["x-frame-options"], "DENY")
        self.assertEqual(lower_h["cache-control"], "no-store")

    def test_no_unsafe_dom_sinks_in_frontend(self) -> None:
        app_js = (Path(__file__).resolve().parent.parent / "static" / "app.js").read_text(encoding="utf-8")
        # Ignore comments
        code_lines = [l for l in app_js.splitlines() if not l.strip().startswith(("*", "//", "/*"))]
        code = "\n".join(code_lines)
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "alert(", "confirm(", "prompt("):
            self.assertNotIn(forbidden, code)

    def test_method_allowlist_blocks_put_delete_trace(self) -> None:
        for method in ("PUT", "DELETE", "PATCH"):
            status, _, _ = self._req("/api/status", method=method)
            self.assertEqual(status, 405)

    def test_path_traversal_blocked(self) -> None:
        status, _, _ = self._req("/..%2Fserver.py")
        self.assertIn(status, (400, 404))
        status2, _, _ = self._req("/../server.py")
        self.assertIn(status2, (400, 404))

    def test_ssrf_url_validation(self) -> None:
        for bad in ("http://127.0.0.1:8080", "http://localhost/admin", "file:///etc/passwd", "http://169.254.169.254/latest"):
            with self.assertRaises(ValueError):
                connectors.validate_public_https_url(bad)

    def test_checkpoint_id_validation(self) -> None:
        self.assertEqual(checkpoint.validate_checkpoint_id("v12"), "v12")
        self.assertEqual(checkpoint.validate_checkpoint_id("auto-2026_11"), "auto-2026_11")
        for bad in ("v1; rm -rf /", "../v0", "$(whoami)", ""):
            with self.assertRaises(ValueError):
                checkpoint.validate_checkpoint_id(bad)

    def test_gravy_heist_detonation_and_wipe_cycle(self) -> None:
        # 1. Detonate Gravy Heist
        status, _, raw = self._req("/api/detonate", method="POST", payload={"mode": "curated", "specimen_id": "gravy-heist"})
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertTrue(data["ok"])
        report = data["report"]
        self.assertEqual(report["secret_audit"]["total_secrets_leaked"], 0)
        self.assertTrue(report["execution"]["executed"])
        self.assertIn("GRAVY_HEIST_REPORT=", report["execution"]["stdout"])
        self.assertGreaterEqual(report["filesystem_diff"]["total_changes"], 2)
        self.assertGreaterEqual(report["jev"]["must_wipe_prob"], 0.8)

        # 2. Confirm sandbox now has dirty artifacts
        st2, _, raw2 = self._req("/api/status")
        self.assertEqual(st2, 200)
        st_data = json.loads(raw2)
        self.assertGreaterEqual(len(st_data["sandbox_files"]), 2)

        # 3. Trigger Wipe
        st3, _, raw3 = self._req("/api/wipe", method="POST", payload={"checkpoint_id": "v0"})
        self.assertEqual(st3, 202)
        self.assertTrue(json.loads(raw3)["ok"])

        # 4. Confirm sandbox artifacts are gone
        st4, _, raw4 = self._req("/api/status")
        self.assertEqual(st4, 200)
        self.assertEqual(len(json.loads(raw4)["sandbox_files"]), 0)

    def test_control_group_turkey_timer_low_risk(self) -> None:
        status, _, raw = self._req("/api/detonate", method="POST", payload={"mode": "curated", "specimen_id": "turkey-timer"})
        self.assertEqual(status, 200)
        report = json.loads(raw)["report"]
        self.assertEqual(report["jev"]["threat_class"], "benign")
        self.assertLess(report["jev"]["must_wipe_prob"], 0.3)


if __name__ == "__main__":
    unittest.main()
