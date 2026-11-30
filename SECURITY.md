# Security Policy

## Supported version

Security fixes are applied to the latest version on the `main` branch.

## Reporting a vulnerability

Do not open a public issue for vulnerabilities involving credentials, private screenshots, authentication, redaction bypasses, or unintended publishing.

Report the issue privately through GitHub's **Security** tab using a private vulnerability report. Include:

- A clear description of the problem
- Reproduction steps using synthetic data
- The affected files or functions
- Expected and actual behavior
- A suggested mitigation, if available

Do not include real LinkedIn tokens, API keys, personal data, client information, or confidential screenshots.

## Credential exposure

If a credential is exposed:

1. Revoke it immediately at the provider.
2. Generate a replacement.
3. Update the local `.env`.
4. Review Git history, logs, screenshots, and automation output for additional exposure.
5. Remove leaked material from every public location.

Deleting a secret from the latest commit does not remove it from Git history. Rotate the credential even if the commit is rewritten.

## Security boundaries

The project reduces accidental disclosure but does not provide a complete data-loss-prevention guarantee:

- OCR may miss stylized, low-contrast, rotated, or embedded text.
- Redaction only covers detected regions.
- Connected AI providers receive the processed image.
- A compromised workstation can access local credentials and screenshots.
- Automatic publishing increases the impact of incorrect detection.

Use representative dry runs before enabling `AUTO_PUBLISH`.
