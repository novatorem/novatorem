#!/usr/bin/env python3
"""
Local Spotify OAuth helper for obtaining a SPOTIFY_REFRESH_TOKEN in one step.

Usage:
    python scripts/setup_spotify.py

Make sure `http://127.0.0.1:8888/callback` is added to your Spotify App's
Redirect URIs in the Spotify Developer Dashboard before running.
"""

from __future__ import annotations

import base64
import getpass
import json
import os
import secrets
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

REDIRECT_URI = "http://127.0.0.1:8888/callback"
SCOPES = "user-read-currently-playing user-read-recently-played"
AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"


def _exchange_code(client_id: str, client_secret: str, code: str) -> dict[str, object]:
    creds = base64.b64encode(f"{client_id}:{client_secret}".encode("utf-8")).decode("ascii")
    body = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT_URI,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        TOKEN_URL,
        data=body,
        headers={
            "Authorization": f"Basic {creds}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> None:
    client_id = os.getenv("SPOTIFY_CLIENT_ID") or input("Spotify Client ID: ").strip()
    client_secret = (
        os.getenv("SPOTIFY_CLIENT_SECRET")
        or os.getenv("SPOTIFY_SECRET_ID")
        or getpass.getpass("Spotify Client Secret: ").strip()
    )
    if not client_id or not client_secret:
        raise SystemExit("Both Client ID and Client Secret are required.")

    state = secrets.token_urlsafe(16)
    auth_params = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": REDIRECT_URI,
            "scope": SCOPES,
            "state": state,
        }
    )
    authorize_url = f"{AUTH_URL}?{auth_params}"
    result: dict[str, str] = {}

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            qs = urllib.parse.parse_qs(parsed.query)
            if qs.get("state", [""])[0] != state:
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"State mismatch. Please retry.")
                return
            result["code"] = qs.get("code", [""])[0]
            result["error"] = qs.get("error", [""])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(
                b"<h2>Authorization complete!</h2><p>You can close this tab and return to your terminal.</p>"
            )

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 8888), CallbackHandler)
    print(
        f"\nOpening Spotify authorization in your browser...\nIf it does not open, visit:\n{authorize_url}\n"
    )
    webbrowser.open(authorize_url)

    while "code" not in result and "error" not in result:
        server.handle_request()
    server.server_close()

    if result.get("error"):
        raise SystemExit(f"Spotify authorization error: {result['error']}")

    tokens = _exchange_code(client_id, client_secret, result["code"])
    refresh_token = tokens.get("refresh_token", "")
    print("\nAdd these to your .env file:\n")
    print(f"SPOTIFY_CLIENT_ID={client_id}")
    print(f"SPOTIFY_CLIENT_SECRET={client_secret}")
    print(f"SPOTIFY_REFRESH_TOKEN={refresh_token}")


if __name__ == "__main__":
    main()
