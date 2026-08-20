"""HTTP security headers and a per-request nonce-based CSP."""

from __future__ import annotations

import secrets

from flask import Flask, g, request

CSP_DIRECTIVES = {
    "default-src": ["'self'"],
    "base-uri": ["'self'"],
    "object-src": ["'none'"],
    "frame-ancestors": ["'none'"],
    "form-action": ["'self'"],
    "img-src": ["'self'", "data:", "blob:"],
    "font-src": ["'self'", "data:"],
    "style-src": ["'self'", "'unsafe-inline'"],
    "connect-src": ["'self'"],
    "worker-src": ["'self'", "blob:"],
}


def _build_csp(nonce: str) -> str:
    directives = {k: list(v) for k, v in CSP_DIRECTIVES.items()}
    # Plotly is bundled locally and evaluates generated functions for its
    # WebGL renderers, so the script policy allows nonce + wasm/eval.
    directives["script-src"] = ["'self'", f"'nonce-{nonce}'", "'unsafe-eval'"]
    return "; ".join(f"{key} {' '.join(values)}" for key, values in directives.items())


def register_security_headers(app: Flask) -> None:
    @app.before_request
    def _assign_nonce() -> None:
        g.csp_nonce = secrets.token_urlsafe(16)

    @app.after_request
    def _apply_headers(response):
        nonce = getattr(g, "csp_nonce", "")
        response.headers.setdefault("Content-Security-Policy", _build_csp(nonce))
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy",
            "geolocation=(), microphone=(), camera=(), payment=(), usb=()",
        )
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        response.headers.setdefault("X-XSS-Protection", "0")
        if app.config.get("PREFERRED_URL_SCHEME") == "https":
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        if request.path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "public, max-age=604800")
        elif request.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.context_processor
    def _inject_nonce():
        return {"csp_nonce": getattr(g, "csp_nonce", "")}
