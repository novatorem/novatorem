"""Thin WSGI entrypoint for Vercel, Gunicorn, and `python start.py`."""

from __future__ import annotations

import os

from novatorem.app import app, create_app

__all__ = ["app", "create_app"]

if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    app.run(host="0.0.0.0", debug=True, port=port)
