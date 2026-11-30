"""Native Fly.io Sprite checkpoint & lifecycle controller.

Uses only verified Sprites runtime primitives:
- `sprite-env checkpoints list / create / restore <id>`
- `/.sprite/api.sock` presence detection
- `/.sprite/checkpoints/<id>/` read-only snapshot browsing for live diffs
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

CHECKPOINT_ID_RE = re.compile(r"^(v\d+|auto-[A-Za-z0-9_-]{1,40})$")
COMMENT_SAFE_RE = re.compile(r"[^A-Za-z0-9 _.:/-]")
SPRITE_SOCKET = Path("/.sprite/api.sock")
SPRITE_CHECKPOINTS_DIR = Path("/.sprite/checkpoints")
SPRITE_ENV_BIN = "/.sprite/bin/sprite-env"


def _find_sprite_env() -> str | None:
    for candidate in (SPRITE_ENV_BIN, "/usr/local/bin/sprite-env", "/usr/bin/sprite-env", "/bin/sprite-env"):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    path_env = os.environ.get("PATH", "")
    for directory in path_env.split(os.pathsep):
        if not directory:
            continue
        candidate = os.path.join(directory, "sprite-env")
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def is_sprite_runtime() -> bool:
    return SPRITE_SOCKET.exists() or _find_sprite_env() is not None


def sanitize_comment(comment: str) -> str:
    cleaned = COMMENT_SAFE_RE.sub("", comment).strip()
    return (cleaned or "schrodinger-snapshot")[:80]


def validate_checkpoint_id(checkpoint_id: str) -> str:
    if not isinstance(checkpoint_id, str) or not CHECKPOINT_ID_RE.match(checkpoint_id):
        raise ValueError("Invalid checkpoint ID format")
    return checkpoint_id


def _run_sprite_env(args: list[str], timeout: int = 30) -> tuple[int, str, str]:
    binary = _find_sprite_env()
    if not binary:
        return 127, "", "sprite-env binary not present (local mode)"
    proc = subprocess.run(
        [binary, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


def _query_socket_checkpoints() -> list[dict[str, Any]]:
    """Query /.sprite/api.sock GET /v1/checkpoints using curl if available."""
    if not SPRITE_SOCKET.exists():
        return []
    curl_bin = "/usr/bin/curl" if os.path.isfile("/usr/bin/curl") else None
    if not curl_bin:
        return []
    try:
        proc = subprocess.run(
            [
                curl_bin,
                "-sS",
                "--max-time",
                "8",
                "--unix-socket",
                str(SPRITE_SOCKET),
                "http://sprite/v1/checkpoints",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout)
            if isinstance(data, list):
                return data
            if isinstance(data, dict) and isinstance(data.get("checkpoints"), list):
                return data["checkpoints"]
    except (subprocess.SubprocessError, json.JSONDecodeError, OSError):
        return []
    return []


def list_checkpoints() -> dict[str, Any]:
    """Return structured checkpoint list from /.sprite/api.sock, CLI, and mount dir."""
    in_sprite = is_sprite_runtime()
    mounted: list[str] = []
    if SPRITE_CHECKPOINTS_DIR.is_dir():
        try:
            mounted = sorted(
                entry.name
                for entry in SPRITE_CHECKPOINTS_DIR.iterdir()
                if entry.is_dir() and CHECKPOINT_ID_RE.match(entry.name)
            )
        except OSError:
            mounted = []

    if not in_sprite:
        return {
            "mode": "local_simulation",
            "in_sprite": False,
            "checkpoints": [
                {
                    "id": "v0",
                    "comment": "local-dev-clean-baseline",
                    "mounted_readonly": False,
                }
            ],
            "mounted_readonly": [],
            "clean_baseline_id": "v0",
        }

    records = _query_socket_checkpoints()
    parsed: list[dict[str, Any]] = []
    for item in records:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("id") or item.get("version") or "").strip()
        if cid and CHECKPOINT_ID_RE.match(cid):
            parsed.append(
                {
                    "id": cid,
                    "comment": str(item.get("comment") or ""),
                    "created_at": str(item.get("create_time") or item.get("created_at") or ""),
                    "mounted_readonly": cid in mounted,
                }
            )

    if not parsed:
        code, stdout, _ = _run_sprite_env(["checkpoints", "list"], timeout=15)
        if code == 0:
            for line in stdout.splitlines():
                m = re.search(r"\b(v\d+|auto-[A-Za-z0-9_-]+)\b", line)
                if m:
                    cid = m.group(1)
                    if not any(x["id"] == cid for x in parsed):
                        parsed.append(
                            {
                                "id": cid,
                                "comment": line.strip(),
                                "created_at": "",
                                "mounted_readonly": cid in mounted,
                            }
                        )

    if not parsed and mounted:
        for cid in mounted:
            parsed.append(
                {
                    "id": cid,
                    "comment": "mounted snapshot",
                    "created_at": "",
                    "mounted_readonly": True,
                }
            )

    baseline = select_clean_baseline(parsed)
    return {
        "mode": "fly_sprite_live",
        "in_sprite": True,
        "checkpoints": parsed,
        "mounted_readonly": mounted,
        "clean_baseline_id": baseline,
    }


def _checkpoint_version_num(cid: str) -> int:
    m = re.match(r"^v(\d+)$", cid)
    return int(m.group(1)) if m else -1


def select_clean_baseline(checkpoints: list[dict[str, Any]]) -> str | None:
    """Pick the highest-numbered explicit clean-baseline checkpoint, or highest v* checkpoint."""
    explicit = sorted(
        (
            c["id"]
            for c in checkpoints
            if "clean-baseline" in str(c.get("comment", "")).lower()
            and str(c.get("id", "")).startswith("v")
        ),
        key=_checkpoint_version_num,
    )
    if explicit:
        return explicit[-1]
    manual = sorted(
        (c["id"] for c in checkpoints if str(c.get("id", "")).startswith("v")),
        key=_checkpoint_version_num,
    )
    if manual:
        return manual[-1]
    if checkpoints:
        return checkpoints[0]["id"]
    return None


def create_checkpoint(comment: str = "clean-baseline") -> dict[str, Any]:
    safe_comment = sanitize_comment(comment)
    started = time.monotonic()
    if not is_sprite_runtime():
        return {
            "ok": True,
            "mode": "local_simulation",
            "checkpoint_id": "v0",
            "comment": safe_comment,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
            "detail": "Simulated locally (not running inside a Fly Sprite).",
        }

    code, stdout, stderr = _run_sprite_env(
        ["checkpoints", "create", "--comment", safe_comment],
        timeout=45,
    )
    elapsed_ms = int((time.monotonic() - started) * 1000)
    combined = f"{stdout}\n{stderr}".strip()
    m = re.search(r"\b(v\d+)\b", combined)
    cid = m.group(1) if m else None
    if code == 0 and not cid:
        info = list_checkpoints()
        manual = [c["id"] for c in info["checkpoints"] if c["id"].startswith("v")]
        cid = manual[-1] if manual else None

    return {
        "ok": code == 0,
        "mode": "fly_sprite_live",
        "checkpoint_id": cid,
        "comment": safe_comment,
        "elapsed_ms": elapsed_ms,
        "detail": combined[:500] if code == 0 else "Checkpoint creation failed",
    }


def schedule_restore(
    checkpoint_id: str,
    detonation_dir: Path,
    delay_seconds: float = 0.9,
) -> dict[str, Any]:
    """Trigger a real Sprite checkpoint restore asynchronously after HTTP reply flushes.

    In local dev mode, wipes only the local detonation sandbox directory safely.
    """
    cid = validate_checkpoint_id(checkpoint_id)
    if not is_sprite_runtime():
        removed = _wipe_local_sandbox(detonation_dir)
        return {
            "ok": True,
            "mode": "local_simulation",
            "checkpoint_id": cid,
            "will_restart_vm": False,
            "detail": f"Local simulation wiped {removed} sandbox artifact(s).",
        }

    binary = _find_sprite_env()
    if not binary:
        return {
            "ok": False,
            "mode": "fly_sprite_live",
            "checkpoint_id": cid,
            "will_restart_vm": False,
            "detail": "sprite-env binary unavailable.",
        }

    # Spawn a detached Python helper that waits briefly so the 202 JSON response
    # reaches the browser cleanly, then calls `sprite-env checkpoints restore <cid>`
    # with strict argv list (no shell interpolation).
    helper_code = (
        "import subprocess, sys, time; "
        "time.sleep(float(sys.argv[1])); "
        "subprocess.run([sys.argv[2], 'checkpoints', 'restore', sys.argv[3]], check=False)"
    )
    subprocess.Popen(
        [
            sys.executable,
            "-c",
            helper_code,
            str(max(0.2, min(delay_seconds, 5.0))),
            binary,
            cid,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return {
        "ok": True,
        "mode": "fly_sprite_live",
        "checkpoint_id": cid,
        "will_restart_vm": True,
        "detail": f"Scheduled Firecracker overlay restore to {cid} in {delay_seconds:.1f}s.",
    }


def _wipe_local_sandbox(detonation_dir: Path) -> int:
    resolved = detonation_dir.resolve()
    count = 0
    if not resolved.exists():
        return 0
    for child in list(resolved.iterdir()):
        try:
            if child.is_dir():
                for sub in sorted(child.rglob("*"), reverse=True):
                    if sub.is_file() or sub.is_symlink():
                        sub.unlink(missing_ok=True)
                        count += 1
                    elif sub.is_dir():
                        sub.rmdir()
                child.rmdir()
            else:
                child.unlink(missing_ok=True)
                count += 1
        except OSError:
            continue
    return count


def snapshot_directory_manifest(root: Path, max_files: int = 400) -> dict[str, dict[str, Any]]:
    """Build a deterministic SHA-256 + size manifest of a directory tree."""
    manifest: dict[str, dict[str, Any]] = {}
    root_resolved = root.resolve()
    if not root_resolved.exists():
        return manifest

    seen = 0
    for dirpath, dirnames, filenames in os.walk(root_resolved):
        dirnames[:] = sorted(d for d in dirnames if d not in (".git", "__pycache__"))
        for fname in sorted(filenames):
            if seen >= max_files:
                return manifest
            fpath = Path(dirpath) / fname
            if fpath.is_symlink():
                rel = str(fpath.relative_to(root_resolved))
                manifest[rel] = {"type": "symlink", "size": 0, "sha256": "symlink"}
                seen += 1
                continue
            try:
                st = fpath.stat()
                digest = hashlib.sha256()
                with fpath.open("rb") as fh:
                    digest.update(fh.read(262144))
                rel = str(fpath.relative_to(root_resolved))
                manifest[rel] = {
                    "type": "file",
                    "size": st.st_size,
                    "sha256": digest.hexdigest()[:16],
                }
                seen += 1
            except OSError:
                continue
    return manifest


def diff_manifests(
    before: dict[str, dict[str, Any]],
    after: dict[str, dict[str, Any]],
    source_label: str,
) -> dict[str, Any]:
    created: list[dict[str, Any]] = []
    modified: list[dict[str, Any]] = []
    deleted: list[dict[str, Any]] = []

    for rel, meta in sorted(after.items()):
        if rel not in before:
            created.append({"path": rel, "size": meta["size"], "sha256": meta["sha256"]})
        elif before[rel]["sha256"] != meta["sha256"] or before[rel]["size"] != meta["size"]:
            modified.append(
                {
                    "path": rel,
                    "before_sha256": before[rel]["sha256"],
                    "after_sha256": meta["sha256"],
                    "size": meta["size"],
                }
            )

    for rel, meta in sorted(before.items()):
        if rel not in after:
            deleted.append({"path": rel, "size": meta["size"]})

    return {
        "source": source_label,
        "created": created,
        "modified": modified,
        "deleted": deleted,
        "total_changes": len(created) + len(modified) + len(deleted),
    }


def diff_against_mounted_checkpoint(
    live_dir: Path,
    checkpoint_id: str | None,
    fallback_before: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Diff live_dir directly against /.sprite/checkpoints/<id>/<live_dir> when mounted."""
    after_manifest = snapshot_directory_manifest(live_dir)
    if checkpoint_id and CHECKPOINT_ID_RE.match(checkpoint_id):
        rel_live = str(live_dir.resolve()).lstrip("/")
        mounted_root = (SPRITE_CHECKPOINTS_DIR / checkpoint_id / rel_live).resolve()
        cp_boundary = (SPRITE_CHECKPOINTS_DIR / checkpoint_id).resolve()
        if str(mounted_root).startswith(str(cp_boundary) + os.sep) and mounted_root.exists():
            before_cp = snapshot_directory_manifest(mounted_root)
            return diff_manifests(
                before_cp,
                after_manifest,
                source_label=f"/.sprite/checkpoints/{checkpoint_id}/{rel_live}",
            )
    return diff_manifests(
        fallback_before,
        after_manifest,
        source_label="pre-detonation manifest",
    )
