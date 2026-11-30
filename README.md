# LinkedIn Build-in-Public Automation

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Tests](https://github.com/Ashokkumarinfo/Linkedin-Automation/actions/workflows/tests.yml/badge.svg)](https://github.com/Ashokkumarinfo/Linkedin-Automation/actions/workflows/tests.yml)
[![LinkedIn API](https://img.shields.io/badge/LinkedIn-REST%20API-0A66C2?logo=linkedin)](https://learn.microsoft.com/linkedin/)
[![OpenCode](https://img.shields.io/badge/AI-OpenCode-111827)](https://opencode.ai/)

A privacy-first Windows automation pipeline that turns a project screenshot into a concise LinkedIn post. It crops desktop chrome, detects and redacts sensitive text, generates a caption through a model connected to OpenCode, and publishes with the official LinkedIn REST API.

> The original screenshot never leaves the machine. Only the processed copy is sent for caption generation and publishing.

## Why this project?

Sharing progress consistently is useful, but screenshots can expose email addresses, internal URLs, IP addresses, credentials, or confidential terms. This project adds a deterministic privacy layer before AI captioning or publishing.

```text
Screenshot inbox
      |
      v
Stability + duplicate check
      |
      v
Crop + Tesseract OCR
      |
      v
Sensitive-region redaction
      |
      v
OpenCode caption generation
      |
      v
LinkedIn image upload + post
      |
      v
Posted / failed archive
```

## Features

- **Privacy-first image processing** — crops browser/taskbar areas and redacts detected emails, IPv4 addresses, URLs, phone numbers (optional), and configurable keywords.
- **Irreversible redaction** — combines Gaussian blur with pixelation instead of applying a cosmetic overlay.
- **Fail-closed automation** — unattended publishing is blocked when OCR is unavailable, confidence is low, no text is detected, or blur coverage is suspiciously high.
- **OpenCode model integration** — uses an OpenAI model as primary and supports a Claude model as fallback.
- **Official LinkedIn API** — initializes an image upload, uploads the binary, and creates a public post through LinkedIn REST endpoints.
- **Duplicate prevention** — SHA-256 tracking prevents the same original image from being published twice.
- **Safe recovery** — failed screenshots are retained and can be requeued.
- **Scheduled publishing** — includes a Windows Task Scheduler setup script.
- **Credential-safe logging** — secrets are redacted from rotating logs and exception messages.
- **Test coverage** — 113 tests cover privacy filtering, captioning, API failures, deduplication, notifications, and end-to-end pipeline behavior.

## Safety model

| Condition | Result |
|---|---|
| Privacy check is clean and `AUTO_PUBLISH=true` | Publish automatically |
| Privacy check is uncertain and auto-publish is enabled | Block publishing and archive to `failed/` |
| Manual mode is enabled | Show an editable approval dialog |
| Caption provider fails | Do not publish |
| LinkedIn returns anything other than HTTP 201 | Record failure; do not mark as posted |
| Image hash is already pending or posted | Skip as duplicate |

OCR is best-effort and cannot guarantee that every secret will be detected. Keep the confidential keyword list current and avoid placing raw credentials in screenshots.

## Requirements

- Windows 10 or Windows 11
- Python 3.11 or newer (Python 3.12 recommended)
- [Tesseract OCR](https://github.com/UB-Mannheim/tesseract/wiki)
- [OpenCode Desktop or CLI](https://opencode.ai/docs/)
- LinkedIn developer application with:
  - `openid`
  - `profile`
  - `w_member_social`

## Quick start

### 1. Clone the repository

```powershell
git clone https://github.com/Ashokkumarinfo/Linkedin-Automation.git
cd LinkedIn-Automation
```

### 2. Create the virtual environment

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

For development and tests:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

### 3. Install Tesseract

```powershell
winget install --id UB-Mannheim.TesseractOCR --accept-package-agreements --accept-source-agreements
```

The application checks `TESSERACT_CMD`, `PATH`, and common Windows installation directories.

### 4. Configure the application

```powershell
Copy-Item .env.example .env
notepad .env
```

Minimum configuration:

```dotenv
SCREENSHOT_DIR=C:\LinkedIn_Daily_Screenshots

CAPTION_PROVIDER=opencode
OPENCODE_MODEL=openai/gpt-5.6-sol
OPENCODE_FALLBACK_MODEL=anthropic/claude-sonnet-5-5

LINKEDIN_ACCESS_TOKEN=
PERSON_URN=

AUTO_PUBLISH=false
```

Never commit `.env`. It is excluded by `.gitignore`.

### 5. Resolve the LinkedIn member URN

After adding the access token:

```powershell
.\.venv\Scripts\python.exe get_linkedin_urn.py --write-env
```

This verifies the authorized LinkedIn account and writes `PERSON_URN` to `.env`.

### 6. Run safely

Start with a dry run:

```powershell
.\.venv\Scripts\python.exe main.py --dry-run
```

The dry run performs image processing and caption generation, saves preview artifacts, and never publishes.

Then run in normal mode:

```powershell
.\.venv\Scripts\python.exe main.py
```

## Command reference

| Command | Purpose |
|---|---|
| `python main.py` | Process the newest unhandled screenshot |
| `python main.py --dry-run` | Process and caption without publishing |
| `python main.py --file PATH` | Process one specific image |
| `python main.py --status` | Show pending, posted, failed, and inbox counts |
| `python main.py --retry-failed` | Return failed originals to the inbox |
| `python main.py --force` | Ignore duplicate history for the selected image |
| `python main.py --test-notify` | Test configured notification channels |
| `python main.py --verbose` | Enable debug-level console logging |

Use the virtual-environment executable on Windows:

```powershell
.\.venv\Scripts\python.exe main.py --status
```

## Automatic daily publishing

Review several dry runs before enabling unattended publishing:

```dotenv
AUTO_PUBLISH=true
```

Register the default daily 20:30 local-time task:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup_task.ps1
```

Useful scheduler commands:

```powershell
Start-ScheduledTask -TaskName "LinkedIn Daily BuildInPublic"
Get-ScheduledTaskInfo -TaskName "LinkedIn Daily BuildInPublic"
powershell -ExecutionPolicy Bypass -File .\setup_task.ps1 -Unregister
```

The task requires an active signed-in Windows session. A locked screen is acceptable; signing out or shutting down is not.

## Project structure

```text
Linkedin-Automation/
|-- main.py                    Pipeline orchestration and CLI
|-- config.py                  Typed environment configuration
|-- privacy_filter.py          Crop, OCR detection, and redaction
|-- ai_captioner.py            OpenCode, Gemini, and Ollama caption providers
|-- linkedin_poster.py         LinkedIn REST API client
|-- duplicate_checker.py       SHA-256 database and atomic locking
|-- preview.py                 Manual approval UI
|-- notifier.py                Windows toast and Telegram notifications
|-- logging_config.py          Rotating logs and secret redaction
|-- get_linkedin_urn.py        LinkedIn identity resolver
|-- setup_task.ps1             Windows scheduler setup
|-- tests/                     Offline unit and integration tests
|-- LinkedIn_Daily_Screenshots/ Local inbox (images are ignored by Git)
|-- processed/                 Privacy-filtered working images
|-- previews/                  Dry-run and approval artifacts
|-- posted/                    Successfully published archive
|-- failed/                    Failed or blocked originals
`-- data/                      Duplicate-history database
```

Runtime images, logs, the database, virtual environment, and credentials are excluded from Git.

## Caption providers

### OpenCode

OpenCode is the recommended provider for this setup:

```dotenv
CAPTION_PROVIDER=opencode
OPENCODE_MODEL=openai/gpt-5.6-sol
OPENCODE_FALLBACK_MODEL=anthropic/claude-sonnet-5-5
OPENCODE_CLI=
```

When `OPENCODE_CLI` is blank, the application checks `PATH` and the standard OpenCode Desktop installation paths.

### Gemini and Ollama

The original Gemini and local Ollama paths remain available:

```dotenv
CAPTION_PROVIDER=gemini
GEMINI_API_KEY=
GEMINI_MODEL=gemini-2.5-flash

OLLAMA_URL=http://127.0.0.1:11434
OLLAMA_MODEL=llama3.2-vision
```

Use `CAPTION_PROVIDER=auto` to try OpenCode before the configured Gemini/Ollama fallbacks.

## Testing

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

The test suite blocks real network connections, uses temporary directories, and mocks external APIs. It cannot publish to a real LinkedIn account.

## Troubleshooting

| Problem | Resolution |
|---|---|
| `tesseract_not_installed` | Install Tesseract or set `TESSERACT_CMD` |
| Privacy check is uncertain | Inspect OCR confidence and update screenshot quality/keywords |
| LinkedIn HTTP 401 | Generate a new access token and update `.env` |
| LinkedIn HTTP 403 | Ensure the token includes `w_member_social` |
| LinkedIn HTTP 426 | Update `LINKEDIN_API_VERSION` |
| OpenCode CLI not found | Set `OPENCODE_CLI` to the executable path |
| Claude fallback reports insufficient credits | Add provider credits or choose another connected model |
| Scheduled task does not run | Confirm the user is signed in and inspect Task Scheduler history |

Logs are written to `automation.log` with automatic rotation and credential redaction.

## Security

- Never commit `.env`, access tokens, API keys, screenshots, or runtime logs.
- Revoke credentials immediately if they appear in a screenshot, terminal recording, issue, or commit.
- Keep `AUTO_PUBLISH=false` until the privacy behavior has been reviewed with representative screenshots.
- Treat OCR as a risk-reduction layer, not a complete data-loss-prevention system.

See [SECURITY.md](SECURITY.md) for responsible disclosure guidance.

## Contributing

Contributions are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md), add tests for behavioral changes, and keep all tests offline.

## Disclaimer

This project is an independent automation utility and is not affiliated with or endorsed by LinkedIn, Microsoft, OpenAI, Anthropic, Google, or OpenCode. You are responsible for complying with platform policies, protecting credentials, and reviewing content before enabling unattended publishing.
