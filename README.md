# Schrödinger's Linux Box

> **Uncle Schrödinger's Paranoid Firecracker Detonation Lab** — built for **Fly.io Hacksgiving 2026**.
>
> **Live Public Sprite Demo:** https://schrodingers-box-bgrcr.sprites.app
>
> **Narrated Video Demo (`demo_final.mp4`):** [Watch on Google Drive](https://drive.google.com/file/d/1pSidLtHUlTzTu9RKz5fkhhnhTPKpAOaR/view) · [GitHub Release v1.0](https://github.com/ashukirtania/schrodingers-linux-box/releases/tag/v1.0)

An overly suspicious personal security agent that lives inside a hardware-isolated **Fly.io Sprite** and assumes every script, URL, or file attachment is a psyop. Drop in a sketchy file or URL: Uncle Schrödinger detonates and traces it (`strace` + filesystem diff) inside the real Firecracker Linux VM, proves **0 API keys leak** via **Fly Sprites Connectors**, scores the behavior in milliseconds using **TypeSafeAI (`Jev`)**, compiles a paranoid forensic dossier via **Google Gemini** *(or Ollama Cloud / OpenRouter)*, pins the threat fingerprint off-box to **Pinecone** *(and optionally archives to **Box**)*, and **wipes his own OS disk back to a clean Sprite checkpoint** (`sprite-env checkpoints restore`) *"so They can't track him"* — while Pinecone remembers every conspiracy across wipes.

---

## Why This Only Works on Fly.io Sprites

| Sprite Primitive | How Schrödinger's Linux Box Uses It |
| :--- | :--- |
| **Firecracker Hardware Isolation** | Safely executes untrusted Python/postinstall specimens (`strace`, `rlimit`, sandbox dir) inside a real Linux VM. |
| **Zero-Secret Connectors + Auto-Discovery** | Calls `GET https://api.sprites.dev/v1/gateway/list` at runtime. Zero API keys or OAuth tokens exist in `os.environ` or on disk. The **Gravy Heist** specimen actively tries to steal them and gets **0 leaked secrets**. |
| **Copy-on-Write Checkpoints & `/.sprite/checkpoints/`** | Diffs live post-detonation filesystem state directly against the read-only mounted clean baseline snapshot, then triggers a real **`sprite-env checkpoints restore`** to vaporize dropped malware & reset local SQLite. |
| **Persistent Off-Box Memory vs. Ephemeral Disk** | Local SQLite ledger resets when the Sprite wipes its overlay; **Pinecone** (Red-String Conspiracy Board) & **Box** (Forensic Dossiers) survive off-box through Connectors. |
| **Sprite Services & Wake-on-HTTP URL** | Zero-dependency pure Python 3 stdlib server registered via `sprite-env services create --http-port 8080`. Wakes on HTTP request, sleeps to $0 compute when idle. |

---

## Zero-Key Partner Connectors Supported

Auto-discovered via `GET https://api.sprites.dev/v1/gateway/list` (no `.env` file, no secrets on disk):

1. **TypeSafeAI (`Jev`)** — `POST /v1/systemone` calibrated `choice`, `score`, and `noul` probabilities (`threat_class`, `paranoia_level`, `exfiltration_attempt`, `filesystem_tampering`, `prompt_injection`, `must_wipe_brain`).
2. **Google Gemini** *(plus **Ollama Cloud** / **OpenRouter** auto-fallback)* — writes Uncle Schrödinger's deadpan paranoid forensic dossier & 3 concrete security remediation fixes.
3. **Pinecone** — embeds detonation telemetry (`/embed` with `multilingual-e5-large`) and queries/upserts the `schrodinger-conspiracy` index so memory physically survives VM checkpoint wipes.
4. **Apify** — runs `apify~rag-web-browser` via `/v2/actors/.../runs`, polls `/v2/actor-runs/<id>`, and reads `/v2/datasets/<id>/items` to safely harvest live untrusted URLs for prompt-injection & script inspection.
5. **Box** *(optional auto-discovered vault)* — lists & detonates real files from your Box account and archives signed Markdown forensic dossiers into `Schrodinger-Dossiers/`.

---

## Deploy to Your Own Fly.io Sprite

```bash
# 1. Authenticate Fly Sprites CLI
sprite login

# 2. Deploy app, start port-8080 Sprite service, create clean-baseline checkpoint, expose URL
./deploy_sprite.sh schrodingers-box

# 3. Grant Connector access in https://fly.io/dashboard -> Org -> Sprites -> Connectors
#    Authorize `schrodingers-box` for TypeSafeAI, Ollama Cloud, Pinecone, Box, Apify (or any subset).
```

## Local Development & Verification

```bash
# Run unit + security test suite on 127.0.0.1
python3 -m unittest discover -s tests -v

# Start local dev server (binds 127.0.0.1:8080 by default)
python3 server.py
```

## Security Verification Summary
- **Strict HTTP Headers:** `Content-Security-Policy` (`default-src 'self'`, zero `unsafe-inline`/`unsafe-eval`), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`, `Permissions-Policy`.
- **XSS-Safe Frontend:** Strictly `document.createElement`, `textContent`, and `replaceChildren` (zero `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `alert`).
- **Input & SSRF Controls:** HTTP method allow-list (`GET`/`POST`), 64KB request body cap, per-IP sliding-window rate limiting, global-IP SSRF checks on Apify URLs, strict regex validation on checkpoint & Box file IDs, `realpath` boundary checks on static paths, parameterized SQLite queries.
- **Public Demo Safety:** Unauthenticated arbitrary code execution is disabled by default (`ENABLE_CUSTOM_EXEC=0`); public visitors can detonate curated specimens, harvest public URLs via Apify, inspect Box files, run static/Jev/Ollama prompt-injection tests, and trigger real checkpoint restores.
