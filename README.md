# LinkedIn Daily Build-in-Public Automation

Turns a daily project screenshot into a reviewed, privacy-filtered LinkedIn post —
fully local on Windows, with free tools, and a mandatory human approval step.

```
screenshot  ->  crop  ->  OCR redaction  ->  AI caption  ->  your approval  ->  LinkedIn
```

---

## 1. What it actually does

1. Watches `C:\LinkedIn_Daily_Screenshots` for the newest `.png` / `.jpg` / `.jpeg`.
2. Waits until the file has stopped growing (so half-written screenshots are never processed).
3. Hashes it with SHA-256 and skips anything already handled.
4. Crops the browser chrome (top 60 px) and taskbar (bottom 45 px).
5. Runs Tesseract OCR and **blurs** emails, IPv4 addresses, URLs and configured
   confidential keywords — only those regions, so the project UI stays readable.
6. Sends the *filtered* image to a model connected through OpenCode Desktop
   (OpenAI primary, Claude fallback), or Gemini/Ollama when configured, for a
   100–150 word Build-in-Public caption.
7. Shows you the filtered image and the editable caption. **Nothing publishes without your click.**
8. Uploads through the official LinkedIn REST API and archives the files.

If anything is uncertain — OCR fails, confidence is low, Tesseract is missing — the
pipeline refuses to auto-publish and forces manual review.

---

## 2. Project layout

```
linkedin_automation/
├── main.py                 entry point + pipeline orchestration
├── config.py               typed settings from .env
├── privacy_filter.py       crop, OCR detection, blurring
├── ai_captioner.py         OpenCode/OpenAI + Claude fallback; Gemini/Ollama optional
├── linkedin_poster.py      official REST API client
├── get_linkedin_urn.py     resolve your PERSON_URN
├── duplicate_checker.py    SHA-256 store, atomic JSON
├── preview.py              tkinter approval dialog
├── notifier.py             Windows toast notifications
├── logging_config.py       rotating log + credential redaction
├── setup_task.ps1          Windows Task Scheduler setup
├── requirements.txt        runtime dependencies
├── requirements-dev.txt    + pytest, responses
├── .env.example            configuration template
├── .gitignore              excludes .env and runtime data
├── automation.log          created on first run
├── README.md
├── screenshots/  processed/  posted/  failed/  previews/  data/
└── tests/                  pytest suite (85 tests)
```

`logging_config.py` is the one file beyond the original brief: log redaction is
security-relevant enough to deserve its own module.

---

## 3. Installation (exact commands)

### 3.1 Python

This machine has a **broken** `py -3.13` install and no `python` on PATH. The project
uses the working uv-managed interpreter instead:

```powershell
cd "D:\TOOLS\LA\Li-Automation-main"
& "C:\Users\ashok\AppData\Roaming\uv\python\cpython-3.11.15-windows-x86_64-none\python.exe" -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

Verify:

```powershell
.\.venv\Scripts\python.exe -c "import cv2, PIL, pytesseract, requests, dotenv; print('deps ok')"
```

### 3.2 Tesseract OCR

Already installed on this machine (v5.4.0, `C:\Program Files\Tesseract-OCR`).
On a fresh machine:

```powershell
winget install --id UB-Mannheim.TesseractOCR --accept-package-agreements --accept-source-agreements
```

The app auto-detects `C:\Program Files\Tesseract-OCR\tesseract.exe`, so a stale
PATH is not a problem. To override:

```dotenv
TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe
```

### 3.3 Configuration

```powershell
Copy-Item .env.example .env
notepad .env
```

The supplied local configuration uses the OpenCode Desktop connection for captions.
Fill in `LINKEDIN_ACCESS_TOKEN` and `PERSON_URN`. `.env` is git-ignored.

### 3.4 Screenshot folder

```powershell
New-Item -ItemType Directory -Force -Path "C:\LinkedIn_Daily_Screenshots"
```

---

## 4. Getting the credentials

### 4.1 Gemini (free tier)

1. Open <https://aistudio.google.com/apikey>.
2. Create an API key, paste it into `GEMINI_API_KEY`.

Free tier has per-minute and per-day request limits. When they are hit, the app logs
`gemini: rate limit ... (429)` and tries Ollama.

### 4.2 LinkedIn

1. Create an app at <https://developer.linkedin.com/> (a LinkedIn Page is required).
2. **Products** tab → request:
   - **Share on LinkedIn** → gives `w_member_social` (needed to post)
   - **Sign In with LinkedIn using OpenID Connect** → gives `openid profile` (needed for the URN)
3. **Auth** tab → generate a member access token with both scopes selected.
4. Put it in `LINKEDIN_ACCESS_TOKEN`, then:

```powershell
.\.venv\Scripts\python.exe get_linkedin_urn.py --write-env
```

That prints your name, writes `PERSON_URN=urn:li:person:...` into `.env`, and exits
non-zero with a clear message if the token or scopes are wrong.

> **Token lifetime is ~60 days.** Refresh tokens require partner approval, so this is
> not a set-and-forget credential. When it expires you get HTTP 401, a clear log line,
> and a failed record — never a silent failure.

### 4.3 Ollama (optional fallback)

Not installed on this machine, deliberately: `llama3.2-vision:11b` needs ~7.8 GB and
this laptop has 4 GB of VRAM, so it would run mostly on CPU. The code path is complete
and health-checked; without Ollama the app logs
`Ollama fallback unavailable` and stops instead of guessing.

To enable later:

```powershell
winget install Ollama.Ollama
ollama pull llama3.2-vision:11b
```

---

## 5. Usage

```powershell
cd "D:\TOOLS\LA\Li-Automation-main"

# Normal run: newest screenshot -> preview dialog -> publish
.\.venv\Scripts\python.exe main.py

# See the caption and filtered image without publishing anything
.\.venv\Scripts\python.exe main.py --dry-run

# Process one specific file
.\.venv\Scripts\python.exe main.py --file "C:\path\to\shot.png"

# Database summary
.\.venv\Scripts\python.exe main.py --status

# Move failed images back into the inbox for another attempt
.\.venv\Scripts\python.exe main.py --retry-failed

# Reprocess something already recorded
.\.venv\Scripts\python.exe main.py --force
```

| Flag | Effect |
|---|---|
| `--dry-run` | Everything except approval and publishing. Writes to `previews/`. |
| `--no-approval` | Skips the dialog. **Ignored when the privacy check is uncertain.** |
| `--force` | Ignores the duplicate database for this run. |
| `--file PATH` | Uses a specific image instead of the inbox. |
| `--retry-failed` | Requeues everything in `failed/`. |
| `--status` | Prints counts and exits. |
| `--test-notify` | Sends a test Windows toast and exits. |
| `--verbose` | Debug logging. |
| `--no-console` | File-only logging (used by the scheduled task). |

Exit codes: `0` success/nothing to do, `1` stage failed, `2` configuration problem.

### The approval dialog

- Shows the **filtered** image (never the original) and an editable caption box.
- `Ctrl+Enter` or **Publish to LinkedIn** → publishes.
- `Esc`, **Reject**, or closing the window → nothing is published.
- Auto-rejects after `APPROVAL_TIMEOUT_SECONDS` (default 15 min).
- If the privacy check was uncertain, an amber warning explains why.

### Notifications

A Windows toast pops up for the three events that matter, so you are not glued
to the screen:

| When | Toast |
|---|---|
| A draft needs your review | **LinkedIn post ready** — review and approve |
| The post went live | **Posted to LinkedIn** |
| Anything failed | **LinkedIn automation failed** — check the log |

```powershell
.\.venv\Scripts\python.exe main.py --test-notify   # verify toasts work
```

Turn them off with `NOTIFY_ENABLED=false`. They are best-effort: if PowerShell
or the toast service is unavailable, the run continues and the log records it.

> If nothing appears, check **Settings → System → Notifications** and turn off
> Focus Assist / Do Not Disturb. The toast is shown under PowerShell's app
> identity, so it may be listed as "Windows PowerShell".

### Automatic publishing (off by default)

```dotenv
AUTO_PUBLISH=true
```

Even then, publishing is blocked unless the privacy check is clean **and** credentials
validate. The approval dialog still appears for uncertain results.

---

## 6. Configuration reference

| Variable | Default | Notes |
|---|---|---|
| `GEMINI_API_KEY` | — | Free tier works |
| `GEMINI_MODEL` | `gemini-2.5-flash` | |
| `CAPTION_PROVIDER` | `gemini` | Set to `opencode` for OpenCode Desktop |
| `OPENCODE_MODEL` | `openai/gpt-5.6-sol` | Primary connected model |
| `OPENCODE_FALLBACK_MODEL` | — | Optional second connected model |
| `LINKEDIN_ACCESS_TOKEN` | — | ~60 day lifetime |
| `PERSON_URN` | — | `urn:li:person:...` |
| `LINKEDIN_API_VERSION` | `202601` | `YYYYMM`. **Raise it if you get 426.** |
| `SCREENSHOT_DIR` | `C:\LinkedIn_Daily_Screenshots` | |
| `CROP_TOP` / `CROP_BOTTOM` | `60` / `45` | Pixels removed |
| `BLUR_STRENGTH` | `12` | Higher = more destruction |
| `OCR_CONFIDENCE_THRESHOLD` | `60` | Below → manual review |
| `CONFIDENTIAL_KEYWORDS` | see `.env.example` | Comma separated |
| `DETECT_URLS` | `true` | Blur URLs |
| `DETECT_PHONE_NUMBERS` | `false` | Off: too many false positives |
| `MAX_BLUR_COVERAGE` | `0.60` | Above → manual review |
| `AUTO_PUBLISH` | `false` | Keep it off initially |
| `APPROVAL_TIMEOUT_SECONDS` | `900` | |
| `NOTIFY_ENABLED` | `true` | Windows toast popups |
| `OLLAMA_MODEL` | `llama3.2-vision` | |

---

## 7. Windows Task Scheduler

```powershell
cd "D:\TOOLS\LA\Li-Automation-main"

# Validate without changing anything
powershell -ExecutionPolicy Bypass -File .\setup_task.ps1 -DryRun

# Register the daily 20:30 run
powershell -ExecutionPolicy Bypass -File .\setup_task.ps1

# Run it immediately to test
Start-ScheduledTask -TaskName "LinkedIn Daily BuildInPublic"
Get-ScheduledTaskInfo -TaskName "LinkedIn Daily BuildInPublic"

# Remove it
powershell -ExecutionPolicy Bypass -File .\setup_task.ps1 -Unregister
```

What the script sets up:

| Setting | Value | Why |
|---|---|---|
| Trigger | Daily 20:30 local | Local time; this machine is IST |
| Executable | `.venv\Scripts\pythonw.exe` | No console window |
| Arguments | `main.py --no-console` | File-only logging |
| Logon type | **Interactive** | The approval dialog needs a desktop |
| Start when available | On | Survives a missed wake |
| Wake to run | On | Wakes from sleep (`-NoWake` to disable) |
| Battery | Run and continue | Laptop friendly |
| Multiple instances | Ignore new | No overlapping runs |

> **Important:** because the dialog must be visible, the task runs only while you are
> signed in. A task configured to "run whether user is logged on or not" executes in
> session 0, where the approval window would be invisible and the run would hang.
> If you switch to `AUTO_PUBLISH=true` you could use that mode — but then nobody is
> reviewing the images.

---

## 8. Testing

```powershell
cd "D:\TOOLS\LA\Li-Automation-main"

# Full suite (85 tests, no network access allowed)
.\.venv\Scripts\python.exe -m pytest -v

# Privacy filter only
.\.venv\Scripts\python.exe -m pytest tests/test_privacy_filter.py -v

# LinkedIn client only
.\.venv\Scripts\python.exe -m pytest tests/test_linkedin_poster.py -v
```

Safety properties of the suite:

- `tests/conftest.py` patches `socket.connect` to raise, so **no test can reach a real API**.
- Every LinkedIn response is mocked with `responses`; the real account is never touched.
- Every test uses a `tmp_path` sandbox, so your real database and folders are untouched.

Covered scenarios: empty folder, cropping, email/IPv4/keyword detection, multi-word
keywords, blur locality, missing Tesseract, low OCR confidence, duplicate detection,
retry of failed records, Gemini failure, Ollama fallback, both providers failing,
401/403/429/5xx, upload failure, non-201 post response, archive movement, rejection,
dry run, and credential redaction in logs.

---

## 9. Security and privacy checklist

**Implemented**

- [x] Original screenshots are never uploaded or modified — only the filtered copy.
- [x] Crop values are applied before any upload.
- [x] Emails, IPv4 addresses, URLs and keywords are detected and blurred.
- [x] Blur is Gaussian + pixelation, not a reversible effect.
- [x] Fail-closed: missing Tesseract, OCR error, no text found, low confidence,
      or excessive blur coverage all force manual review.
- [x] Manual approval is mandatory by default.
- [x] Access tokens and API keys are redacted from logs, including exception text.
- [x] API keys travel in headers, never in URLs.
- [x] `.env` is git-ignored; no credential is hardcoded.
- [x] Only HTTP 201 counts as a successful publish.
- [x] Duplicate images can never be posted twice.
- [x] Post text is scrubbed of emails/IPs as a second line of defence.
- [x] Failed images are retained in `failed/`, not deleted.

**Limits — read these**

- OCR is **best-effort, not a guarantee**. Stylised fonts, low-contrast text, and text
  inside embedded images or screenshots-within-screenshots can be missed.
- Blurring only hides what OCR found. A human reviewing the dialog is the real control.
- The keyword list only catches what you put in it.
- Screenshots of code may contain secrets in comments — add those words to
  `CONFIDENTIAL_KEYWORDS`, and review before approving.
- Nothing here protects against a compromised machine, keylogger, or stolen `.env`.

**Recommended workflow:** run `--dry-run` on a few screenshots first and inspect
`processed/` before enabling the scheduled task.

---

## 10. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `No new screenshots found.` | Empty inbox or unsupported extension | Check `SCREENSHOT_DIR`; use PNG/JPG/JPEG |
| `tesseract_not_installed` in the log | Binary not found | Install it, or set `TESSERACT_CMD` |
| Caption dialog shows `PRIVACY CHECK UNCERTAIN` | OCR failed or low confidence | Inspect the image manually; approve only if safe |
| `HTTP 401` | Token expired | Re-authorize, update `LINKEDIN_ACCESS_TOKEN` |
| `HTTP 403` | Missing `w_member_social` | Request "Share on LinkedIn" on the app |
| `HTTP 426` / version error | API version retired | Set `LINKEDIN_API_VERSION` to a newer `YYYYMM` |
| `HTTP 429` | Rate limited | Wait; the client retries and reports `Retry-After` |
| `gemini: rate limit ... (429)` | Free-tier quota | Wait, or enable Ollama |
| Task never runs | Not signed in / asleep | Check `Get-ScheduledTaskInfo`; keep the laptop on AC |
| Dialog never appears | Task set to run in session 0 | Re-register with `setup_task.ps1` (Interactive) |

Logs: `automation.log` (rotates at 2 MB, 5 backups). Crash dumps: `crash-*.log`.

---

## 11. Maintenance

- **Every ~60 days:** renew the LinkedIn token.
- **Every few months:** if publishing starts returning 426, bump `LINKEDIN_API_VERSION`.
- **Log rotation** is automatic; nothing to clean up.
- **Database:** `data/processed_images.json`. Back it up if you care about dedupe history.
  Deleting it does not re-post anything, but it forgets what was already published.
