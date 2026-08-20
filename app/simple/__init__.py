"""ZamPredict Simple: a second interface for owners who are not comfortable
with technology.

Same database, same services, same entitlements as the advanced UI — only the
presentation differs. The blueprint is mounted at ``/simple`` by the
application factory.
"""

from app.simple.routes import simple_bp

__all__ = ["simple_bp"]
