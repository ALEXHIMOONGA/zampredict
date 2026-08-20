"""Development entry point.

Production deployments should use a WSGI server against `wsgi:application`:

    gunicorn --workers 4 --bind 0.0.0.0:8000 wsgi:application
"""

from __future__ import annotations

import os
import sys

from app import create_app

app = create_app()


def _banner(host: str, port: int) -> None:
    from app.services.forecasting import PROPHET_AVAILABLE

    url = f"http://{'localhost' if host in {'0.0.0.0', '127.0.0.1'} else host}:{port}"
    width = 68

    def row(label: str, value: str) -> str:
        value = value if len(value) <= 48 else value[:45] + "…"
        return f"│ {label:<18}{value:<48} │"

    line = "─" * width
    print(f"\n┌{line}┐")
    print(f"│ {'ZamPredict · Predictive analytics for Zambian SMEs':<66} │")
    print(f"├{line}┤")
    print(row("Local URL", url))
    print(row("Environment", app.config.get("ENV_NAME", "unknown")))
    print(row("Database", _redact(app.config["SQLALCHEMY_DATABASE_URI"])))
    print(row("Forecast kernel", "Prophet" if PROPHET_AVAILABLE else "Statistical (fallback)"))
    print(f"└{line}┘")
    print("\n  First run?  flask bootstrap      Create tables and reference data, then sign up in the browser")
    print("  Diagnostics flask doctor          Check the environment")
    print("  Email       flask mail-test --to you@example.com\n")


def _redact(uri: str) -> str:
    if "://" not in uri:
        return uri
    scheme, rest = uri.split("://", 1)
    if "@" in rest:
        credentials, host = rest.split("@", 1)
        user = credentials.split(":")[0]
        return f"{scheme}://{user}:***@{host}"
    return uri


if __name__ == "__main__":
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", 5000))
    try:
        _banner(host, port)
        app.run(host=host, port=port, debug=app.config.get("DEBUG", False), use_reloader=app.config.get("DEBUG", False))
    except KeyboardInterrupt:
        print("\nShutting down.")
        sys.exit(0)
