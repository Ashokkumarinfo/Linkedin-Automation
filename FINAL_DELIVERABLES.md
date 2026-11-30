FINAL DELIVERABLES — LinkedIn Daily Build-in-Public Automation

=== PROJECT STRUCTURE ===
linkedin_automation/
│   main.py              CLI + pipeline orchestrator
│   config.py            40+ typed settings from .env
│   privacy_filter.py    crop + OCR + padded word-box blur
│   ai_captioner.py      Gemini REST + Ollama fallback
│   linkedin_poster.py   official REST API client
│   duplicate_checker.py SHA-256 DB + atomic writes
│   get_linkedin_urn.py  resolve & write PERSON_URN into .env
│   logging_config.py    rotating log + credential redaction
│   notifier.py          Windows toast + Telegram messages
│   preview.py           tkinter approval dialog
│   .env.example         configuration template (.gitignored)
│   .gitignore           excludes .env + runtime data
│   requirements.txt     runtime deps
│   requirements-dev.txt + pytest, responses
│   README.md            full docs + install commands
│   setup_task.ps1       Windows Task Scheduler daily 20:30 IST
│   tests/               109 pytest suite

=== KEY FUNCTIONALITY ===

1. INTAKE
   - Watches C:\LinkedIn_Daily_Screenshots
   - Waits for file to finish writing
   - SHA-256 dedupe — never processes same image twice
   - Skips temp / ~$ files

2. PRIVACY FILTER (deterministic, fail-closed)
   - Crops top 60px + bottom 45px (browser chrome, taskbar)
   - Tesseract OCR → detects emails, IPv4 addresses, configurable keywords
   - Padded word-box Gaussian blur + pixelation
   - Blur coverage check: if >60% of frame blurred → manual review
   - OCR confidence threshold: <60% → manual review
   - Missing Tesseract → manual review
   - Planted secrets unreadable after blur; UI text still readable

3. AI CAPTION
   - Primary: Google Gemini gemini-2.5-flash (free tier)
   - Fallback: Ollama llama3.2-vision (local, offline)
   - Prompt: authentic Build-in-Public post, 100-150 words
   - STRICTLY EXCLUDES: company names, URLs, emails, personal info, confidential metrics
   - Ends with 4 relevant technology hashtags
   - 404 on old model name → use newer model name in .env

4. MANUAL APPROVAL (default — recommended)
   - tkinter dialog shows filtered image + editable caption
   - Ctrl+Enter = Publish, Esc / Reject = nothing publishes
   - Auto-reject after 15 min timeout
   - Uncertain privacy → amber warning + mandatory review
   - AUTO_PUBLISH=false by default

5. LINKEDIN POST (official REST API)
   - Workflow: initializeUpload → PUT binary → /rest/posts
   - Upload URL from LinkedIn, not hardcoded
   - HTTP 201 = success
   - 401 = token expired, re-authorize
   - 403 = missing w_member_social permission
   - 429 = rate limit, respect Retry-After
   - Network failures + retries (exponential backoff)
   - Text escaped for LinkedIn reserved characters
   - Never logs access tokens

6. DUPLICATE / ARCHIVE
   - SHA-256 keyed JSON database (atomic writes, lock file)
   - Statuses: pending / posted / failed
   - Posted images → `posted/` folder
   - Failed images → `failed/` folder (retryable)
   - Moved only after HTTP 201 received

7. LOGGING + SECURITY
   - Rotating file: automation.log (2 MB, 5 backups)
   - Two-layer credential redaction: RedactionFilter scrubs secrets from every log line
   - Exception text also redacted — no API keys in traces
   - Never logs screenshot OCR text, only match counts + types
   - Telegram token never in URL/log (API uses it in path)

8. WINDOWS TASK SCHEDULER
   - Daily 20:30 IST local time
   - pythonw.exe (no console window)
   - Interactive logon (approval dialog visible)
   - Wake from sleep, stay on AC
   - --test-notify flag to verify toast/Telegram

=== INSTALLATION (exact commands)

1. Python + venv
   cd "D:\LinkedIn Tool\linkedin_automation"
   & "C:\Users\ashok\AppData\Roaming\uv\python\cpython-3.11.15-windows-x86_64-none\python.exe" -m venv .venv
   .\.venv\Scripts\python.exe -m pip install --upgrade pip
   .\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt

2. Tesseract OCR (if fresh install)
   winget install --id UB-Mannheim.TesseractOCR --accept-package-agreements --accept-source-agreements

3. Configuration
   Copy-Item .env.example .env
   notepad .env
   Fill: GEMINI_API_KEY, LINKEDIN_ACCESS_TOKEN
   Run once: .\.venv\Scripts\python.exe get_linkedin_urn.py --write-env

4. Screenshot folder
   New-Item -ItemType Directory -Force -Path "C:\LinkedIn_Daily_Screenshots"

5. Scheduler (register daily 20:30 run)
   powershell -ExecutionPolicy Bypass -File .\setup_task.ps1

6. Test before relying
   .\.venv\Scripts\python.exe main.py --dry-run   # inspect processed/ and previews/
   .\.venv\Scripts\python.exe main.py --test-notify  # verify toast/Telegram

7. First manual run to inspect
   .\.venv\Scripts\python.exe main.py              # approval dialog appears

=== CREDENTIALS NEEDED

GEMINI_API_KEY → aistudio.google.com/apikey (free tier, ~10 RPM, ~250 TPM)

LINKEDIN_ACCESS_TOKEN → LinkedIn developer app, request:
  - Share on LinkedIn → w_member_social
  - Sign In with LinkedIn using OpenID Connect → openid profile
  - Generate member token with both scopes

Optional (phone notifications):
TELEGRAM_BOT_TOKEN → @BotFather on Telegram → /newbot → copy token
TELEGRAM_CHAT_ID → send any message to new bot, then
  https://api.telegram.org/bot<TOKEN>/getUpdates → copy chat.id

PERSON_URN → auto-written by get_linkedin_urn.py --write-env

=== 109 PYTEST COVERAGE ===

Unit: config validation, privacy filter (crop, OCR, blur, keyword detection), 
      duplicate checker, logging redaction, caption cleanup, Telegram API.

Integration: pipeline end-to-end (mocks Gemini/LinkedIn), privacy fail-closed paths,
             duplicate detection + retry, rejection flow, dry-run, auto-publish guard.

Network-blocked: socket.connect raised in conftest, so no test reaches real API.

=== SECURITY + PRIVACY CHECKLIST ===

[x] Original screenshots never uploaded or modified
[x] Only filtered copy ever leaves the machine
[x] Crop applied before any upload
[x] Emails, IPv4, URLs, keywords detected & blurred (only those regions)
[x] Gaussian + pixelation blur (irreversible)
[x] Fail-closed: missing Tesseract, OCR error, no text, low confidence,
      excessive blur coverage → all force manual review
[x] Manual approval mandatory (default)
[x] Access tokens & API keys redacted from logs + exception text
[x] Keys travel in headers, never in URLs
[x] Only HTTP 201 counts as successful publish
[x] Duplicate images can never be posted twice
[x] Post text scrubbed of emails/IPs as second defence
[x] Failed images retained in failed/, not deleted

[x] LIMITS — read these
  - OCR best-effort, not a guarantee (stylised fonts, low contrast, embedded images)
  - Blurring only hides what OCR found; human review is the real control
  - Keyword list only catches what you put in it
  - Code screenshots may contain secrets in comments — add those words to CONFIDENTIAL_KEYWORDS
  - Nothing protects against a compromised machine, keylogger, or stolen .env

=== RENDU VISHAMAYAM ===

1. LINKEDIN TOKEN 60-DAY LIFETIME
   Refresh tokens need partner approval → manual renewal every ~60 days.
   You'll get a clear 401 in logs, not a silent failure.

2. OCR IS NOT 100% GUARANTEED
   Stylised fonts, low-contrast text, text inside embedded images can be missed.
   The approval dialog is the real control — you should review once before auto-publishing.

3. API VERSION MAY RETIRE
   LINKEDIN_API_VERSION=202601. If you see HTTP 426, bump to a newer YYYYMM.

=== SUPPORT ===

If anything breaks, check automation.log (rotating, 2 MB, 5 backups).
The log contains only redacted messages — no keys, no OCR text.

All source in D:\LinkedIn Tool\linkedin_automation/. Run `.\.venv\Scripts\python.exe -m pytest -q` to re-run the 109-tests suite any time.
