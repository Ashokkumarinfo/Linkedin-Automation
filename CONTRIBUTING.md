# Contributing

Thank you for improving LinkedIn Build-in-Public Automation.

## Development setup

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

## Run the tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Tests must not contact real services. The suite blocks network connections and external APIs must be mocked.

## Pull requests

1. Keep changes focused.
2. Add or update tests for behavioral changes.
3. Preserve fail-closed privacy behavior.
4. Do not commit `.env`, tokens, API keys, screenshots, logs, or runtime databases.
5. Update documentation when configuration or command behavior changes.
6. Confirm the complete test suite passes.

## Coding guidelines

- Follow the existing Python style and type annotations.
- Raise specific application exceptions for expected failures.
- Never include secret values or OCR text in logs.
- Keep network retries bounded.
- Treat any uncertain privacy result as unsafe for unattended publishing.

## Commit messages

Use short imperative messages, for example:

```text
Add timeout handling for OpenCode captions
Block auto-publish when OCR confidence is low
Document LinkedIn token renewal
```
