"""WSGI entry point for production servers (gunicorn, uWSGI, mod_wsgi).

`.env` is loaded before `APP_ENV` is read. Without this the Flask CLI, which
auto-discovers `wsgi.py`, would fall back to the production profile even when
`.env` says `development` — and the production profile sets
`SESSION_COOKIE_SECURE`, which silently breaks sign-in over plain HTTP.
"""

import os

from dotenv import load_dotenv

load_dotenv()

from app import create_app  # noqa: E402  (must follow load_dotenv)

application = create_app(os.environ.get("APP_ENV", "production"))
app = application
