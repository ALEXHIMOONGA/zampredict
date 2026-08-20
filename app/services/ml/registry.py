"""Model registry: on-disk persistence and lifecycle for fitted estimators."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
from flask import current_app

from app.models import ModelRun


class ModelRegistry:
    """Stores fitted sklearn pipelines under ``var/models/<business>/<purpose>``."""

    def __init__(self, root: Path | str | None = None):
        self.root = Path(root or current_app.config["MODEL_REGISTRY_DIR"])
        self.root.mkdir(parents=True, exist_ok=True)

    # -- paths -------------------------------------------------------------
    def _dir(self, business_id: int, purpose: str) -> Path:
        path = self.root / f"business_{business_id}" / purpose
        path.mkdir(parents=True, exist_ok=True)
        return path

    def artifact_path(self, business_id: int, purpose: str, version: int) -> Path:
        return self._dir(business_id, purpose) / f"v{version:04d}.joblib"

    # -- io ----------------------------------------------------------------
    def save(
        self,
        estimator: Any,
        *,
        business_id: int,
        purpose: str,
        version: int,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        path = self.artifact_path(business_id, purpose, version)
        payload = {
            "estimator": estimator,
            "metadata": metadata or {},
            "saved_at": datetime.now(timezone.utc).isoformat(),
        }
        joblib.dump(payload, path, compress=3)
        sidecar = path.with_suffix(".json")
        sidecar.write_text(
            json.dumps(
                {
                    "business_id": business_id,
                    "purpose": purpose,
                    "version": version,
                    "saved_at": payload["saved_at"],
                    "metadata": metadata or {},
                },
                indent=2,
                default=str,
            ),
            encoding="utf-8",
        )
        return str(path)

    def load(self, run: ModelRun) -> tuple[Any, dict[str, Any]] | None:
        if not run.artifact_path:
            return None
        path = Path(run.artifact_path)
        if not path.exists():
            current_app.logger.warning("Model artefact missing: %s", path)
            return None
        payload = joblib.load(path)
        return payload["estimator"], payload.get("metadata", {})

    def delete(self, run: ModelRun) -> bool:
        if not run.artifact_path:
            return False
        path = Path(run.artifact_path)
        removed = False
        for candidate in (path, path.with_suffix(".json")):
            if candidate.exists():
                candidate.unlink()
                removed = True
        return removed

    def prune(self, business_id: int, purpose: str, keep: int = 5) -> int:
        directory = self._dir(business_id, purpose)
        artefacts = sorted(directory.glob("v*.joblib"), reverse=True)
        removed = 0
        for stale in artefacts[keep:]:
            stale.unlink(missing_ok=True)
            stale.with_suffix(".json").unlink(missing_ok=True)
            removed += 1
        return removed

    def disk_usage(self) -> dict[str, Any]:
        total = 0
        count = 0
        for artefact in self.root.rglob("*.joblib"):
            total += artefact.stat().st_size
            count += 1
        return {"artefacts": count, "bytes": total}
