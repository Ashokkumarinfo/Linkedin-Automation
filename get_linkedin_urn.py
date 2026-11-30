"""Resolve the authenticated member's PERSON_URN.

Requires the LinkedIn app to have the ``openid`` and ``profile`` products
granted, plus a user token with those scopes.

Usage:
    python get_linkedin_urn.py            # print the URN
    python get_linkedin_urn.py --write-env  # also write PERSON_URN into .env
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import requests

from config import ENV_FILE, ConfigError, Settings

USERINFO_URL = "https://api.linkedin.com/v2/userinfo"


def fetch_userinfo(token: str, timeout: int = 30) -> dict:
    response = requests.get(
        USERINFO_URL,
        headers={"Authorization": f"Bearer {token}"},
        timeout=timeout,
    )
    if response.status_code == 401:
        raise ConfigError(
            "401 Unauthorized: LINKEDIN_ACCESS_TOKEN is invalid or expired. "
            "Generate a new token with the openid and profile scopes."
        )
    if response.status_code == 403:
        raise ConfigError(
            "403 Forbidden: the app is missing the 'Sign In with LinkedIn using "
            "OpenID Connect' product. Add it in the LinkedIn developer portal."
        )
    if response.status_code != 200:
        raise ConfigError(f"userinfo request failed with HTTP {response.status_code}")
    return response.json()


def write_person_urn(urn: str, env_file: Path = ENV_FILE) -> None:
    """Set PERSON_URN in .env, preserving every other line."""
    if not env_file.exists():
        raise ConfigError(f"{env_file} does not exist; copy .env.example first")

    lines = env_file.read_text(encoding="utf-8").splitlines()
    pattern = re.compile(r"^\s*PERSON_URN\s*=")
    replaced = False
    for index, line in enumerate(lines):
        if pattern.match(line):
            lines[index] = f"PERSON_URN={urn}"
            replaced = True
            break
    if not replaced:
        lines.append(f"PERSON_URN={urn}")
    env_file.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print your LinkedIn PERSON_URN.")
    parser.add_argument("--token", help="Access token (defaults to LINKEDIN_ACCESS_TOKEN)")
    parser.add_argument(
        "--write-env", action="store_true", help="Write PERSON_URN into .env"
    )
    args = parser.parse_args(argv)

    settings = Settings.from_env()
    token = args.token or settings.linkedin_access_token
    if not token:
        print(
            "No access token. Set LINKEDIN_ACCESS_TOKEN in .env or pass --token.",
            file=sys.stderr,
        )
        return 2

    try:
        info = fetch_userinfo(token, settings.linkedin_timeout)
    except (ConfigError, requests.RequestException) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    subject = info.get("sub")
    if not subject:
        print("Error: userinfo response had no 'sub' field.", file=sys.stderr)
        return 1

    urn = f"urn:li:person:{subject}"
    print(f"Name: {info.get('name', '(unknown)')}")
    print(f"PERSON_URN={urn}")

    if args.write_env:
        try:
            write_person_urn(urn)
        except ConfigError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        print(f"Wrote PERSON_URN to {ENV_FILE}")
    else:
        print("Add that value to .env, or re-run with --write-env.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
