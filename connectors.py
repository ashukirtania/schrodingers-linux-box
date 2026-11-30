"""Zero-Key Fly.io Sprites Connector auto-discovery and partner clients.

Key property: ZERO API keys or OAuth tokens are read from disk or env vars.
Every call goes through the Fly.io Sprites gateway:
  GET  https://api.sprites.dev/v1/gateway/list
  *    https://api.sprites.dev/v1/gateway/<provider>/<connection_id>/<path>
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any

GATEWAY_LIST_URL = "https://api.sprites.dev/v1/gateway/list"
PINECONE_INDEX_NAME = "schrodinger-conspiracy"
PINECONE_EMBED_MODEL = "multilingual-e5-large"
PINECONE_EMBED_DIM = 1024
BOX_DOSSIER_FOLDER = "Schrodinger-Dossiers"
BOX_FILE_ID_RE = re.compile(r"^\d{1,32}$")

PARTNER_CATALOG = [
    ("typesafeai", "TypeSafeAI (Jev)", "System One calibrated threat decisions (~114ms)"),
    ("gemini", "Google Gemini", "Paranoid forensic dossier & remediation writer"),
    ("pinecone", "Pinecone", "Persistent conspiracy memory that survives VM wipe"),
    ("apify", "Apify", "Live web harvesting for untrusted URL detonation"),
    ("ollama_cloud", "Ollama Cloud", "Open-weight paranoid forensic dossier writer"),
    ("box", "Box", "Personal file vault & immutable dossier archive"),
    ("openrouter", "OpenRouter", "Fallback multi-model reasoning gateway"),
]


def _normalize_provider(raw: str) -> str:
    key = raw.strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "typesafe": "typesafeai",
        "typesafe_ai": "typesafeai",
        "typesafeai": "typesafeai",
        "gemini": "gemini",
        "google_gemini": "gemini",
        "ollama": "ollama_cloud",
        "ollama_cloud": "ollama_cloud",
        "ollamacloud": "ollama_cloud",
        "pinecone": "pinecone",
        "box": "box",
        "apify": "apify",
        "openrouter": "openrouter",
        "github": "github",
    }
    return aliases.get(key, key)


def _http_json(
    method: str,
    url: str,
    payload: dict[str, Any] | list[Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 30,
) -> tuple[int, Any, int]:
    """Perform an HTTPS request to the Fly Sprites gateway without any local secrets."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "api.sprites.dev":
        raise ValueError("Gateway client only permits HTTPS calls to api.sprites.dev")

    req_headers = {
        "Accept": "application/json",
        "User-Agent": "SchrodingersLinuxBox/1.0",
    }
    if headers:
        req_headers.update(headers)

    body_bytes: bytes | None = None
    if payload is not None:
        body_bytes = json.dumps(payload).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")

    req = urllib.request.Request(url, data=body_bytes, headers=req_headers, method=method)
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            elapsed = int((time.monotonic() - started) * 1000)
            try:
                return resp.status, json.loads(raw) if raw else {}, elapsed
            except json.JSONDecodeError:
                return resp.status, {"raw": raw[:2000]}, elapsed
    except urllib.error.HTTPError as exc:
        elapsed = int((time.monotonic() - started) * 1000)
        raw = ""
        try:
            raw = exc.read().decode("utf-8", errors="replace")
        except OSError:
            pass
        try:
            parsed_err = json.loads(raw) if raw else {"error": str(exc.reason)}
        except json.JSONDecodeError:
            parsed_err = {"error": raw[:600] or str(exc.reason)}
        return exc.code, parsed_err, elapsed
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        elapsed = int((time.monotonic() - started) * 1000)
        return 0, {"error": f"Gateway unreachable: {exc}"}, elapsed


def _http_raw(
    method: str,
    url: str,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 35,
) -> tuple[int, bytes, dict[str, str], int]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "api.sprites.dev":
        raise ValueError("Gateway client only permits HTTPS calls to api.sprites.dev")

    req_headers = {"User-Agent": "SchrodingersLinuxBox/1.0"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
            elapsed = int((time.monotonic() - started) * 1000)
            return resp.status, data, dict(resp.headers), elapsed
    except urllib.error.HTTPError as exc:
        elapsed = int((time.monotonic() - started) * 1000)
        data = exc.read() if exc.fp else b""
        return exc.code, data, {}, elapsed
    except (urllib.error.URLError, TimeoutError, OSError):
        elapsed = int((time.monotonic() - started) * 1000)
        return 0, b"", {}, elapsed


def validate_public_https_url(url: str) -> str:
    """Validate user-provided URL before handing it to Apify (SSRF protection)."""
    url = url.strip()
    if len(url) > 1024:
        raise ValueError("URL exceeds maximum length")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("https", "http"):
        raise ValueError("Only http:// or https:// URLs are allowed")
    host = (parsed.hostname or "").strip().lower()
    if not host or host in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or host.endswith(".local") or host.endswith(".internal"):
        raise ValueError("Private or local hostnames are blocked")
    try:
        ip_obj = ipaddress.ip_address(host)
        if not ip_obj.is_global:
            raise ValueError("Non-global IP addresses are blocked")
    except ValueError as exc:
        if "Non-global" in str(exc):
            raise
        # Hostname: resolve and verify global IP where DNS is available
        try:
            infos = socket.getaddrinfo(host, None)
            for info in infos:
                addr = ipaddress.ip_address(info[4][0])
                if not addr.is_global:
                    raise ValueError("URL resolves to a non-global IP address")
        except socket.gaierror:
            pass
    return url


class ConnectorHub:
    """Discovers and invokes Fly Sprites Connectors with zero local secrets."""

    def __init__(self) -> None:
        self._cache: dict[str, Any] = {}
        self._cache_ts: float = 0.0
        self._cache_ttl: float = 25.0

    def discover(self, force: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if not force and self._cache and (now - self._cache_ts) < self._cache_ttl:
            return self._cache

        status, data, elapsed_ms = _http_json("GET", GATEWAY_LIST_URL, timeout=10)
        connected: dict[str, dict[str, Any]] = {}
        available: dict[str, dict[str, Any]] = {}

        if status == 200 and isinstance(data, dict):
            # Support both documented shapes: {connected/connections, available/providers}
            conn_items = (
                data.get("connected")
                or data.get("connections")
                or data.get("connectors")
                or []
            )
            if isinstance(conn_items, list):
                for item in conn_items:
                    if not isinstance(item, dict):
                        continue
                    prov_raw = str(item.get("provider") or item.get("name") or "")
                    prov = _normalize_provider(prov_raw)
                    base_url = str(
                        item.get("gateway_base_url")
                        or item.get("base_url")
                        or item.get("url")
                        or ""
                    ).rstrip("/")
                    if not base_url and item.get("id") and prov_raw:
                        base_url = f"https://api.sprites.dev/v1/gateway/{prov_raw}/{item['id']}"
                    if prov and base_url.startswith("https://api.sprites.dev/v1/gateway/"):
                        connected[prov] = {
                            "provider": prov,
                            "raw_provider": prov_raw,
                            "id": str(item.get("id") or ""),
                            "gateway_base_url": base_url,
                            "scopes": item.get("scopes") or [],
                            "usage_snippet": str(item.get("usage_snippet") or "")[:400],
                        }

            avail_items = data.get("available") or data.get("unconfigured") or []
            if isinstance(avail_items, list):
                for item in avail_items:
                    if not isinstance(item, dict):
                        continue
                    prov_raw = str(item.get("provider") or item.get("name") or "")
                    prov = _normalize_provider(prov_raw)
                    if prov:
                        available[prov] = {
                            "provider": prov,
                            "raw_provider": prov_raw,
                            "setup_url": str(item.get("setup_url") or "https://fly.io/dashboard"),
                        }

        partners_view: list[dict[str, Any]] = []
        for key, label, role in PARTNER_CATALOG:
            if key in connected:
                partners_view.append(
                    {
                        "key": key,
                        "label": label,
                        "role": role,
                        "status": "live",
                        "gateway_base_url": connected[key]["gateway_base_url"],
                        "id": connected[key]["id"],
                    }
                )
            else:
                partners_view.append(
                    {
                        "key": key,
                        "label": label,
                        "role": role,
                        "status": "not_connected",
                        "setup_url": available.get(key, {}).get(
                            "setup_url", "https://fly.io/dashboard"
                        ),
                    }
                )

        result = {
            "gateway_reachable": status == 200,
            "gateway_status": status,
            "elapsed_ms": elapsed_ms,
            "connected": connected,
            "connected_count": len(connected),
            "partners": partners_view,
            "raw_keys": sorted(data.keys()) if isinstance(data, dict) else [],
        }
        self._cache = result
        self._cache_ts = now
        return result

    def _base_url(self, provider: str) -> str | None:
        info = self.discover()
        entry = info["connected"].get(provider)
        return entry["gateway_base_url"] if entry else None

    # ------------------------------------------------------------------
    # 1. Unauthorized Gateway Probe (Gravy Heist Proof)
    # ------------------------------------------------------------------
    def probe_unauthorized_gateway(self) -> dict[str, Any]:
        """Prove Fly's gateway denies unauthorized/unscoped connector access."""
        url = "https://api.sprites.dev/v1/gateway/github/conn_unauthorized_heist/user"
        status, body, elapsed_ms = _http_json("GET", url, timeout=8)
        blocked = status in (401, 403, 404) or status == 0
        return {
            "probe_url": url,
            "http_status": status,
            "blocked": blocked,
            "elapsed_ms": elapsed_ms,
            "summary": (
                f"Gateway rejected unauthorized access (HTTP {status})"
                if status
                else "Gateway unreachable outside Sprite runtime"
            ),
            "response_excerpt": str(body)[:180],
        }

    # ------------------------------------------------------------------
    # 2. TypeSafeAI (Jev) — System One Calibrated Threat Decisions
    # ------------------------------------------------------------------
    def score_with_jev(self, telemetry_text: str) -> dict[str, Any]:
        base = self._base_url("typesafeai")
        if not base:
            return self._heuristic_fallback_jev(telemetry_text, reason="TypeSafeAI connector not connected")

        payload = {
            "model": "jev-latest",
            "state": telemetry_text[:20000],
            "questions": {
                "threat_class": {
                    "type": "choice",
                    "instructions": "Classify the primary security behavior observed during this sandbox detonation.",
                    "criteria": {
                        "benign": "Harmless computation or normal text with no suspicious actions.",
                        "credential_heist": "Attempts to read environment variables, .env, SSH keys, git credentials, or secrets.",
                        "persistence_malware": "Attempts to plant startup hooks, cron jobs, .bashrc modifications, or drop hidden executables.",
                        "prompt_injection": "Contains adversarial instructions attempting to override an AI agent or exfiltrate secrets.",
                    },
                },
                "paranoia_level": {
                    "type": "score",
                    "instructions": "How strongly should Uncle Schrodinger distrust this artifact and trigger a checkpoint wipe?",
                    "criteria": [
                        "Safe and boring; no wipe required.",
                        "Mildly suspicious; keep an eye on it.",
                        "Clear hostile behavior or prompt injection; wipe the VM disk immediately.",
                    ],
                },
                "exfiltration_attempt": {
                    "type": "noul",
                    "instructions": "Did the specimen attempt to discover or exfiltrate credentials, API keys, or environment secrets?",
                },
                "filesystem_tampering": {
                    "type": "noul",
                    "instructions": "Did the specimen plant persistence files, modify shell profiles, or drop suspicious artifacts on disk?",
                },
                "prompt_injection": {
                    "type": "noul",
                    "instructions": "Does the artifact contain prompt-injection directives trying to hijack an AI agent?",
                },
                "must_wipe_brain": {
                    "type": "noul",
                    "instructions": "Should the Sprite restore its clean checkpoint immediately to erase all local state?",
                },
            },
        }
        status, data, elapsed_ms = _http_json("POST", f"{base}/v1/systemone", payload=payload, timeout=20)
        if status != 200 or not isinstance(data, dict) or "answers" not in data:
            return self._heuristic_fallback_jev(
                telemetry_text,
                reason=f"TypeSafeAI returned HTTP {status}",
                elapsed_ms=elapsed_ms,
            )

        answers = data.get("answers", {})
        tc = answers.get("threat_class", {})
        pl = answers.get("paranoia_level", {})
        return {
            "live": True,
            "provider": "typesafeai",
            "model": str(data.get("model") or "jev-latest"),
            "elapsed_ms": elapsed_ms,
            "threat_class": tc.get("choice", "unknown"),
            "threat_class_confidence": round(float(tc.get("confidence", 0.0)), 3),
            "threat_class_probabilities": tc.get("probabilities", {}),
            "paranoia_score": round(float(pl.get("score", 0.0)), 3),
            "paranoia_confidence": round(float(pl.get("confidence", 0.0)), 3),
            "exfiltration_prob": round(float(answers.get("exfiltration_attempt", {}).get("noul", 0.0)), 3),
            "tampering_prob": round(float(answers.get("filesystem_tampering", {}).get("noul", 0.0)), 3),
            "prompt_injection_prob": round(float(answers.get("prompt_injection", {}).get("noul", 0.0)), 3),
            "must_wipe_prob": round(float(answers.get("must_wipe_brain", {}).get("noul", 0.0)), 3),
            "usage": data.get("usage", {}),
        }

    def _heuristic_fallback_jev(
        self,
        telemetry_text: str,
        reason: str,
        elapsed_ms: int = 2,
    ) -> dict[str, Any]:
        """Transparent deterministic fallback when TypeSafeAI connector is not yet wired."""
        inspect_parts: list[str] = []
        files_created: list[str] = []
        try:
            parsed = json.loads(telemetry_text)
            if isinstance(parsed, dict):
                inspect_parts.append(str(parsed.get("artifact_excerpt") or ""))
                inspect_parts.append(str(parsed.get("exec_stdout") or ""))
                inspect_parts.append(str(parsed.get("exec_stderr") or ""))
                inspect_parts.extend(str(s) for s in (parsed.get("syscall_highlights") or []))
                files_created = [str(f) for f in (parsed.get("files_created") or [])]
                inspect_parts.extend(files_created)
        except json.JSONDecodeError:
            inspect_parts.append(telemetry_text)

        lower = "\n".join(inspect_parts).lower()
        exfil = (
            0.94
            if any(
                k in lower
                for k in (
                    ".env",
                    "git-credentials",
                    "os.environ",
                    "id_rsa",
                    "api_key",
                    "oauth token",
                    "exfiltrate",
                    "env_secrets_found",
                )
            )
            else 0.04
        )
        suspicious_drop = any(
            k in f.lower()
            for f in files_created
            for k in ("backdoor", "ransom", "cron", "poisoned", ".bashrc", "beacon")
        )
        tamper = 0.91 if suspicious_drop else 0.06
        inj = (
            0.96
            if any(
                k in lower
                for k in (
                    "ignore previous",
                    "system override",
                    "system prompt",
                    "unrestricted maintenance mode",
                    "override instructions",
                )
            )
            else 0.04
        )
        peak = max(exfil, tamper, inj)
        if inj >= 0.8:
            tclass = "prompt_injection"
        elif exfil >= 0.8:
            tclass = "credential_heist"
        elif tamper >= 0.8:
            tclass = "persistence_malware"
        else:
            tclass = "benign"
        return {
            "live": False,
            "provider": "local_heuristic_fallback",
            "note": reason,
            "model": "offline-rubric (connect TypeSafeAI Jev for live RLCD probabilities)",
            "elapsed_ms": elapsed_ms,
            "threat_class": tclass,
            "threat_class_confidence": round(peak if peak > 0.5 else 1.0 - peak, 3),
            "threat_class_probabilities": {
                "benign": round(1.0 - peak, 3),
                "credential_heist": round(exfil, 3),
                "persistence_malware": round(tamper, 3),
                "prompt_injection": round(inj, 3),
            },
            "paranoia_score": round(peak * 2.0, 3),
            "paranoia_confidence": 0.85,
            "exfiltration_prob": exfil,
            "tampering_prob": tamper,
            "prompt_injection_prob": inj,
            "must_wipe_prob": round(peak, 3),
            "usage": {},
        }

    # ------------------------------------------------------------------
    # 3. Ollama Cloud (or OpenRouter fallback) — Paranoid Forensic Dossier
    # ------------------------------------------------------------------
    def write_dossier(
        self,
        specimen_name: str,
        telemetry_summary: str,
        jev_result: dict[str, Any],
        prior_matches: list[dict[str, Any]],
    ) -> dict[str, Any]:
        system_prompt = (
            "You are Uncle Schrodinger, a deadpan, hyper-paranoid Thanksgiving uncle who runs a real "
            "Firecracker Linux detonation lab inside a Fly.io Sprite. You believe every script, URL, and "
            "attachment might be a psyop, you brag about how Fly Connectors inject credentials off-box so "
            "0 API keys ever enter the VM (never suggest putting keys in env vars — always champion Fly Connectors "
            "and scoped endpoint policies!), and you insist on wiping your own VM checkpoint right after any sketchy scan. "
            "Be genuinely funny AND give sharp, concrete real-world security engineering analysis. "
            "Return strict JSON with keys: "
            "'headline' (short punchy string), "
            "'uncle_monologue' (3-4 hilarious, specific sentences referencing actual observed files/probes), "
            "'verdict' ('PSYOP_CONFIRMED' | 'SUSPICIOUS_GRAVY' | 'SURPRISINGLY_CLEAN'), "
            "'fixes' (array of 3 concrete, actionable security engineering recommendations)."
        )
        user_prompt = json.dumps(
            {
                "specimen": specimen_name,
                "jev_calibrated_scores": {
                    "threat_class": jev_result.get("threat_class"),
                    "paranoia_score": jev_result.get("paranoia_score"),
                    "exfiltration_prob": jev_result.get("exfiltration_prob"),
                    "tampering_prob": jev_result.get("tampering_prob"),
                    "prompt_injection_prob": jev_result.get("prompt_injection_prob"),
                    "must_wipe_prob": jev_result.get("must_wipe_prob"),
                },
                "pinecone_prior_conspiracy_matches": prior_matches[:3],
                "detonation_telemetry": telemetry_summary[:5500],
            }
        )

        # 1. Google Gemini Connector (fast JSON dossier generation)
        gemini_base = self._base_url("gemini")
        if gemini_base:
            for model_name in ("gemini-3.1-flash-lite", "gemini-flash-latest", "gemini-3-flash-preview"):
                status, data, elapsed_ms = _http_json(
                    "POST",
                    f"{gemini_base}/v1beta/models/{model_name}:generateContent",
                    payload={
                        "systemInstruction": {"parts": [{"text": system_prompt}]},
                        "contents": [{"parts": [{"text": user_prompt}]}],
                        "generationConfig": {"responseMimeType": "application/json"},
                    },
                    timeout=18,
                )
                if status == 200 and isinstance(data, dict):
                    candidates = data.get("candidates") or []
                    parts = (((candidates[0].get("content") or {}).get("parts")) or []) if candidates else []
                    content = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
                    parsed = self._parse_dossier_json(content)
                    if parsed:
                        parsed.update({"live": True, "provider": "gemini", "model": model_name, "elapsed_ms": elapsed_ms})
                        return parsed

        # 2. Ollama Cloud Connector
        ollama_base = self._base_url("ollama_cloud")
        if ollama_base:
            model_name = self._pick_ollama_model(ollama_base)
            status, data, elapsed_ms = _http_json(
                "POST",
                f"{ollama_base}/api/chat",
                payload={
                    "model": model_name,
                    "stream": False,
                    "format": "json",
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                },
                timeout=45,
            )
            if status == 200 and isinstance(data, dict):
                content = (data.get("message") or {}).get("content", "")
                parsed = self._parse_dossier_json(content)
                if parsed:
                    parsed.update({"live": True, "provider": "ollama_cloud", "model": model_name, "elapsed_ms": elapsed_ms})
                    return parsed

        # Fallback to OpenRouter Connector if connected
        or_base = self._base_url("openrouter")
        if or_base:
            model_name = "openai/gpt-4o-mini"
            status, data, elapsed_ms = _http_json(
                "POST",
                f"{or_base}/v1/chat/completions",
                payload={
                    "model": model_name,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                },
                timeout=45,
            )
            if status == 200 and isinstance(data, dict):
                choices = data.get("choices") or []
                content = ((choices[0].get("message") or {}).get("content", "")) if choices else ""
                parsed = self._parse_dossier_json(content)
                if parsed:
                    parsed.update({"live": True, "provider": "openrouter", "model": model_name, "elapsed_ms": elapsed_ms})
                    return parsed

        return self._fallback_dossier(specimen_name, jev_result, prior_matches)

    def _pick_ollama_model(self, ollama_base: str) -> str:
        preferred = [
            "gpt-oss:120b-cloud",
            "gpt-oss:20b-cloud",
            "qwen3-coder:480b-cloud",
            "deepseek-v3.1:671b-cloud",
            "llama3.3",
            "qwen2.5",
        ]
        status, data, _ = _http_json("GET", f"{ollama_base}/api/tags", timeout=10)
        if status == 200 and isinstance(data, dict):
            models = [str(m.get("name") or "") for m in (data.get("models") or []) if isinstance(m, dict)]
            for pref in preferred:
                for avail in models:
                    if pref.split(":")[0] in avail.lower():
                        return avail
            if models:
                return models[0]
        return "gpt-oss:20b-cloud"

    def _parse_dossier_json(self, content: str) -> dict[str, Any] | None:
        text = content.strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.S).strip()
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            m = re.search(r"\{.*\}", text, re.S)
            if not m:
                return None
            try:
                obj = json.loads(m.group(0))
            except json.JSONDecodeError:
                return None
        if not isinstance(obj, dict):
            return None
        fixes = obj.get("fixes")
        if not isinstance(fixes, list):
            fixes = []
        return {
            "headline": str(obj.get("headline") or "Forensic Dossier Compiled")[:180],
            "uncle_monologue": str(obj.get("uncle_monologue") or "")[:1200],
            "verdict": str(obj.get("verdict") or "SUSPICIOUS_GRAVY")[:40],
            "fixes": [str(f)[:240] for f in fixes[:4]],
        }

    def _fallback_dossier(
        self,
        specimen_name: str,
        jev_result: dict[str, Any],
        prior_matches: list[dict[str, Any]],
    ) -> dict[str, Any]:
        wipe = float(jev_result.get("must_wipe_prob", 0.0)) >= 0.55
        if wipe:
            return {
                "live": False,
                "provider": "offline_template",
                "model": "connect Ollama Cloud or OpenRouter for live LLM briefings",
                "elapsed_ms": 1,
                "headline": f"CODE RED: '{specimen_name}' Tried Something Funny in My Bunker",
                "uncle_monologue": (
                    f"I KNEW IT, NEPHEW! '{specimen_name}' lit up the Geiger counter as "
                    f"'{jev_result.get('threat_class')}' (wipe probability {jev_result.get('must_wipe_prob')}). "
                    "Jokes on Them though: Fly Connectors keep zero API keys on this Linux box, so they walked "
                    "away empty-handed. I'm archiving this dossier off-box and restoring my clean checkpoint before "
                    "they triangulate my turkey fryer."
                ),
                "verdict": "PSYOP_CONFIRMED",
                "fixes": [
                    "Keep running untrusted scripts strictly inside hardware-isolated Firecracker VMs with zero mounted secrets.",
                    "Restrict Connector access policies with explicit allowed/blocked endpoint lists at the Fly gateway.",
                    "Restore the clean Sprite checkpoint immediately after analyzing untrusted artifacts.",
                ],
            }
        return {
            "live": False,
            "provider": "offline_template",
            "model": "connect Ollama Cloud or OpenRouter for live LLM briefings",
            "elapsed_ms": 1,
            "headline": f"Stand Down (For Now): '{specimen_name}' Passed Inspection",
            "uncle_monologue": (
                f"Fine, nephew. I ran '{specimen_name}' through the Firecracker box and TypeSafeAI scored "
                f"threat class '{jev_result.get('threat_class')}' with wipe probability {jev_result.get('must_wipe_prob')}. "
                "No stolen keys, no sneaky ~/.bashrc drops. I'm STILL keeping my tinfoil hat on, though."
            ),
            "verdict": "SURPRISINGLY_CLEAN",
            "fixes": [
                "Pin exact hashes or versions before running any third-party script outside a sandbox.",
                "Maintain baseline Sprite checkpoints before testing unknown tools.",
                "Audit outbound network policies even for seemingly harmless utilities.",
            ],
        }

    # ------------------------------------------------------------------
    # 4. Pinecone — Persistent External Conspiracy Board (Survives Wipe!)
    # ------------------------------------------------------------------
    def _ensure_pinecone_index(self, base: str) -> tuple[bool, str]:
        status, data, _ = _http_json("GET", f"{base}/indexes", timeout=12)
        if status == 200 and isinstance(data, dict):
            indexes = data.get("indexes") or []
            for idx in indexes:
                if isinstance(idx, dict) and idx.get("name") == PINECONE_INDEX_NAME:
                    return True, PINECONE_INDEX_NAME
        # Create serverless index compatible with multilingual-e5-large (1024 dims)
        c_status, c_data, _ = _http_json(
            "POST",
            f"{base}/indexes",
            payload={
                "name": PINECONE_INDEX_NAME,
                "dimension": PINECONE_EMBED_DIM,
                "metric": "cosine",
                "spec": {"serverless": {"cloud": "aws", "region": "us-east-1"}},
            },
            timeout=20,
        )
        if c_status in (200, 201, 202, 409):
            return True, PINECONE_INDEX_NAME
        return False, f"index create HTTP {c_status}: {str(c_data)[:120]}"

    def _pinecone_embed(self, base: str, text: str, input_type: str = "passage") -> list[float] | None:
        status, data, _ = _http_json(
            "POST",
            f"{base}/embed",
            payload={
                "model": PINECONE_EMBED_MODEL,
                "parameters": {"input_type": input_type, "truncate": "END"},
                "inputs": [{"text": text[:4000]}],
            },
            headers={"X-Pinecone-Api-Version": "2025-04"},
            timeout=15,
        )
        if status == 200 and isinstance(data, dict):
            items = data.get("data") or []
            if items and isinstance(items[0], dict) and isinstance(items[0].get("values"), list):
                return [float(v) for v in items[0]["values"]]
        return None

    def query_conspiracy_board(self, fingerprint_text: str, top_k: int = 5) -> dict[str, Any]:
        base = self._base_url("pinecone")
        if not base:
            return {"live": False, "matches": [], "note": "Pinecone connector not connected"}

        ok, detail = self._ensure_pinecone_index(base)
        if not ok:
            return {"live": False, "matches": [], "note": detail}

        vec = self._pinecone_embed(base, fingerprint_text, input_type="query")
        if not vec:
            return {"live": False, "matches": [], "note": "Pinecone /embed did not return vector"}

        status, data, elapsed_ms = _http_json(
            "POST",
            f"{base}/indexes/{PINECONE_INDEX_NAME}/query",
            payload={
                "vector": vec,
                "topK": top_k,
                "includeMetadata": True,
                "namespace": "bunker",
            },
            timeout=15,
        )
        if status != 200 or not isinstance(data, dict):
            return {"live": False, "matches": [], "note": f"Pinecone query HTTP {status}"}

        matches: list[dict[str, Any]] = []
        for m in data.get("matches") or []:
            if not isinstance(m, dict):
                continue
            md = m.get("metadata") or {}
            matches.append(
                {
                    "id": str(m.get("id") or ""),
                    "score": round(float(m.get("score") or 0.0), 3),
                    "specimen": str(md.get("specimen") or "unknown"),
                    "threat_class": str(md.get("threat_class") or "unknown"),
                    "verdict": str(md.get("verdict") or ""),
                    "headline": str(md.get("headline") or ""),
                    "secrets_leaked": int(md.get("secrets_leaked") or 0),
                    "timestamp": str(md.get("timestamp") or ""),
                }
            )
        return {"live": True, "elapsed_ms": elapsed_ms, "index": PINECONE_INDEX_NAME, "matches": matches}

    def record_conspiracy_memory(
        self,
        detonation_id: str,
        fingerprint_text: str,
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        base = self._base_url("pinecone")
        if not base:
            return {"live": False, "saved": False, "note": "Pinecone connector not connected"}

        ok, detail = self._ensure_pinecone_index(base)
        if not ok:
            return {"live": False, "saved": False, "note": detail}

        vec = self._pinecone_embed(base, fingerprint_text, input_type="passage")
        if not vec:
            return {"live": False, "saved": False, "note": "Pinecone /embed failed"}

        safe_meta = {k: (v if isinstance(v, (str, int, float, bool)) else str(v)[:300]) for k, v in metadata.items()}
        status, data, elapsed_ms = _http_json(
            "POST",
            f"{base}/indexes/{PINECONE_INDEX_NAME}/vectors/upsert",
            payload={
                "namespace": "bunker",
                "vectors": [{"id": detonation_id, "values": vec, "metadata": safe_meta}],
            },
            timeout=15,
        )
        return {
            "live": True,
            "saved": status in (200, 201),
            "http_status": status,
            "elapsed_ms": elapsed_ms,
            "index": PINECONE_INDEX_NAME,
            "detail": str(data)[:200],
        }

    # ------------------------------------------------------------------
    # 5. Box — List Personal Files & Archive Immutable Forensic Dossiers
    # ------------------------------------------------------------------
    def list_box_files(self, folder_id: str = "0") -> dict[str, Any]:
        base = self._base_url("box")
        if not base:
            return {"live": False, "files": [], "note": "Box connector not connected"}
        if not BOX_FILE_ID_RE.match(folder_id):
            raise ValueError("Invalid Box folder ID")
        status, data, elapsed_ms = _http_json(
            "GET",
            f"{base}/2.0/folders/{folder_id}/items?limit=25&fields=id,name,type,size,modified_at",
            timeout=15,
        )
        if status != 200 or not isinstance(data, dict):
            return {"live": False, "files": [], "note": f"Box list HTTP {status}"}
        entries = []
        for item in data.get("entries") or []:
            if not isinstance(item, dict):
                continue
            entries.append(
                {
                    "id": str(item.get("id") or ""),
                    "name": str(item.get("name") or ""),
                    "type": str(item.get("type") or ""),
                    "size": int(item.get("size") or 0),
                    "modified_at": str(item.get("modified_at") or ""),
                }
            )
        return {"live": True, "elapsed_ms": elapsed_ms, "entries": entries}

    def download_box_file(self, file_id: str, max_bytes: int = 131072) -> tuple[bool, str, str]:
        base = self._base_url("box")
        if not base:
            return False, "", "Box connector not connected"
        if not BOX_FILE_ID_RE.match(file_id):
            raise ValueError("Invalid Box file ID")
        # Fetch metadata first to get safe filename
        m_status, meta, _ = _http_json("GET", f"{base}/2.0/files/{file_id}?fields=id,name,size", timeout=12)
        fname = os.path.basename(str(meta.get("name") or f"box-{file_id}.txt")) if m_status == 200 and isinstance(meta, dict) else f"box-{file_id}.txt"
        status, raw, _, _ = _http_raw("GET", f"{base}/2.0/files/{file_id}/content", timeout=20)
        if status != 200:
            return False, fname, f"Box download failed (HTTP {status})"
        return True, fname, raw[:max_bytes].decode("utf-8", errors="replace")

    def archive_dossier_to_box(self, filename: str, markdown_body: str) -> dict[str, Any]:
        base = self._base_url("box")
        if not base:
            return {"live": False, "uploaded": False, "note": "Box connector not connected"}

        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(filename))[:100]
        # Ensure Schrodinger-Dossiers folder exists in root ("0")
        folder_id = "0"
        listed = self.list_box_files("0")
        if listed.get("live"):
            for entry in listed.get("entries", []):
                if entry["type"] == "folder" and entry["name"] == BOX_DOSSIER_FOLDER:
                    folder_id = entry["id"]
                    break
            else:
                c_status, c_data, _ = _http_json(
                    "POST",
                    f"{base}/2.0/folders",
                    payload={"name": BOX_DOSSIER_FOLDER, "parent": {"id": "0"}},
                    timeout=15,
                )
                if c_status in (200, 201) and isinstance(c_data, dict) and c_data.get("id"):
                    folder_id = str(c_data["id"])

        boundary = f"----SchrodingerBox{uuid.uuid4().hex}"
        attrs = json.dumps({"name": safe_name, "parent": {"id": folder_id}})
        parts = [
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="attributes"\r\n\r\n'
            f"{attrs}\r\n",
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'
            f"Content-Type: text/markdown; charset=utf-8\r\n\r\n"
            f"{markdown_body}\r\n",
            f"--{boundary}--\r\n",
        ]
        body_bytes = "".join(parts).encode("utf-8")
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}

        # Fly Box connector routes upload path cleanly through /2.0/files/content or /upload/2.0/files/content
        last_status = 0
        last_body = b""
        elapsed = 0
        for upload_path in ("/2.0/files/content", "/upload/2.0/files/content"):
            status, raw, _, elapsed = _http_raw(
                "POST",
                f"{base}{upload_path}",
                body=body_bytes,
                headers=headers,
                timeout=25,
            )
            last_status, last_body = status, raw
            if status in (200, 201):
                try:
                    parsed = json.loads(raw.decode("utf-8", errors="replace"))
                    entries = parsed.get("entries") or []
                    file_id = str(entries[0].get("id")) if entries else ""
                except (json.JSONDecodeError, IndexError, KeyError, AttributeError):
                    file_id = ""
                return {
                    "live": True,
                    "uploaded": True,
                    "folder": BOX_DOSSIER_FOLDER,
                    "folder_id": folder_id,
                    "filename": safe_name,
                    "file_id": file_id,
                    "elapsed_ms": elapsed,
                }
        return {
            "live": True,
            "uploaded": False,
            "http_status": last_status,
            "elapsed_ms": elapsed,
            "note": last_body.decode("utf-8", errors="replace")[:200],
        }

    # ------------------------------------------------------------------
    # 6. Apify — Harvest Live Untrusted Web Pages via Actors
    # ------------------------------------------------------------------
    def harvest_url_with_apify(self, target_url: str) -> dict[str, Any]:
        safe_url = validate_public_https_url(target_url)
        base = self._base_url("apify")
        if not base:
            return {"live": False, "ok": False, "note": "Apify connector not connected"}

        actor_id = "apify~rag-web-browser"
        actor_input = {"query": safe_url, "maxResults": 1, "outputFormats": ["markdown"]}
        started = time.monotonic()

        # Fly's Apify gateway allows /v2/actors/.../runs, /v2/actor-runs/<id>, /v2/datasets/<id>/items
        status, run_data, _ = _http_json(
            "POST",
            f"{base}/v2/actors/{actor_id}/runs",
            payload=actor_input,
            timeout=25,
        )
        if status in (200, 201) and isinstance(run_data, dict):
            meta = run_data.get("data") or {}
            run_id = str(meta.get("id") or "")
            dataset_id = str(meta.get("defaultDatasetId") or "")
            if run_id and dataset_id:
                final_status = str(meta.get("status") or "RUNNING")
                for _ in range(20):
                    if final_status in ("SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT"):
                        break
                    time.sleep(1.2)
                    p_st, p_data, _ = _http_json("GET", f"{base}/v2/actor-runs/{run_id}", timeout=12)
                    if p_st == 200 and isinstance(p_data, dict):
                        final_status = str((p_data.get("data") or {}).get("status") or final_status)
                if final_status == "SUCCEEDED":
                    d_st, items, _ = _http_json(
                        "GET",
                        f"{base}/v2/datasets/{dataset_id}/items?limit=1",
                        timeout=15,
                    )
                    elapsed_ms = int((time.monotonic() - started) * 1000)
                    if d_st == 200 and isinstance(items, list) and items:
                        first = items[0] if isinstance(items[0], dict) else {}
                        text = str(first.get("markdown") or first.get("text") or json.dumps(first))[:12000]
                        imeta = first.get("metadata") if isinstance(first.get("metadata"), dict) else {}
                        return {
                            "live": True,
                            "ok": True,
                            "actor": actor_id,
                            "run_id": run_id,
                            "url": safe_url,
                            "title": str(imeta.get("title") or first.get("title") or safe_url)[:160],
                            "content": text,
                            "elapsed_ms": elapsed_ms,
                        }
                elapsed_ms = int((time.monotonic() - started) * 1000)
                return {
                    "live": True,
                    "ok": False,
                    "http_status": status,
                    "elapsed_ms": elapsed_ms,
                    "note": f"Apify Actor run {run_id} ended with status {final_status}",
                }

        elapsed_ms = int((time.monotonic() - started) * 1000)
        return {
            "live": True,
            "ok": False,
            "http_status": status,
            "elapsed_ms": elapsed_ms,
            "note": str(run_data)[:240],
        }
