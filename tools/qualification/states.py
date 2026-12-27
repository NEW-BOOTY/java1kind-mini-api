#!/usr/bin/env python3
# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# JAVA1KIND™ API Qualification Engine — Artifact State Machine
# =============================================================================
"""
Defines the canonical artifact lifecycle states and the atomic persistence
layer that survives supervisor restarts.

State transitions (enforced — no backward jumps except via explicit reset):

  GENERATED → BUILDING → TESTING → RUNNING → VERIFYING
           → QUALIFIED | FAILED | QUARANTINED | PUBLISHED
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional

COPYRIGHT = "Copyright © Devin B. Royal. All Rights Reserved."

ROOT = Path(__file__).resolve().parents[2]
STATE_DIR = ROOT / ".factory_state"
QUAL_DIR = STATE_DIR / "qualification"
QUAL_DIR.mkdir(parents=True, exist_ok=True)


class ArtifactState(str, Enum):
    GENERATED = "GENERATED"
    BUILDING = "BUILDING"
    TESTING = "TESTING"
    RUNNING = "RUNNING"
    VERIFYING = "VERIFYING"
    QUALIFIED = "QUALIFIED"
    FAILED = "FAILED"
    QUARANTINED = "QUARANTINED"
    PUBLISHED = "PUBLISHED"


# Forward-only allowed transitions. FAILED/QUARANTINED are terminal unless
# explicitly reset by the owner.
ALLOWED_TRANSITIONS: Dict[ArtifactState, List[ArtifactState]] = {
    ArtifactState.GENERATED:   [ArtifactState.BUILDING, ArtifactState.FAILED, ArtifactState.QUARANTINED],
    ArtifactState.BUILDING:    [ArtifactState.TESTING, ArtifactState.FAILED, ArtifactState.QUARANTINED],
    ArtifactState.TESTING:     [ArtifactState.RUNNING, ArtifactState.FAILED, ArtifactState.QUARANTINED],
    ArtifactState.RUNNING:     [ArtifactState.VERIFYING, ArtifactState.FAILED, ArtifactState.QUARANTINED],
    ArtifactState.VERIFYING:   [ArtifactState.QUALIFIED, ArtifactState.FAILED, ArtifactState.QUARANTINED],
    ArtifactState.QUALIFIED:   [ArtifactState.PUBLISHED, ArtifactState.BUILDING],  # requalify resets to BUILDING
    ArtifactState.FAILED:      [ArtifactState.BUILDING],   # retry after owner reset
    ArtifactState.QUARANTINED: [],                          # immutable without explicit admin override
    ArtifactState.PUBLISHED:   [ArtifactState.BUILDING],   # re-release cycle
}

# Transient failures (ephemeral env issues) may be retried automatically.
# Hard failures (compile error, auth bypass, bad HTTP response) go to QUARANTINED.
TRANSIENT_FAILURE_KEYWORDS = [
    "port already in use",
    "address already in use",
    "connection refused",
    "timeout waiting for readiness",
    "readiness timeout",
    "application never became healthy",
    "process timed out",
    "no space left",
    "pip install",       # dependency resolution transient
    "network error",
]

MAX_AUTO_RETRIES = 3


def _state_path(slug: str) -> Path:
    return QUAL_DIR / f"{slug}.json"


def _utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _lock_path(slug: str) -> Path:
    return QUAL_DIR / f"{slug}.lock"


class ArtifactRecord:
    """
    Thread-safe, crash-safe record for a single artifact's qualification state.
    All writes are atomic (write-to-temp + rename) and protected by a file lock.
    """

    def __init__(self, slug: str, api_dir: Optional[Path] = None, language: Optional[str] = None):
        self.slug = slug
        self.path = _state_path(slug)
        if self.path.exists():
            self._data: Dict[str, Any] = json.loads(self.path.read_text(encoding="utf-8"))
        else:
            if api_dir is None:
                raise FileNotFoundError(f"No qualification record for {slug!r} and no api_dir supplied")
            self._data = {
                "schema": "qualification-record-v1",
                "copyright": COPYRIGHT,
                "slug": slug,
                "api_dir": str(api_dir),
                "language": language or "unknown",
                "state": ArtifactState.GENERATED.value,
                "retry_count": 0,
                "failure_class": None,
                "created_at": _utc(),
                "updated_at": _utc(),
                "transitions": [],
                "diagnostics": [],
                "evidence": {},
                "attestation_path": None,
                "inventory_path": None,
                "published": False,
            }
            self._persist()

    # ── accessors ─────────────────────────────────────────────────────────────

    @property
    def state(self) -> ArtifactState:
        return ArtifactState(self._data["state"])

    @property
    def retry_count(self) -> int:
        return int(self._data.get("retry_count", 0))

    @property
    def language(self) -> str:
        return str(self._data.get("language", "unknown"))

    @property
    def api_dir(self) -> Path:
        return Path(self._data["api_dir"])

    @property
    def published(self) -> bool:
        return bool(self._data.get("published", False))

    @property
    def failure_class(self) -> Optional[str]:
        return self._data.get("failure_class")

    def get_evidence(self) -> Dict[str, Any]:
        return dict(self._data.get("evidence", {}))

    # ── mutations ──────────────────────────────────────────────────────────────

    def transition(self, new_state: ArtifactState, note: str = "", evidence: Optional[Dict[str, Any]] = None) -> None:
        """Atomically move to new_state. Raises ValueError on illegal transition."""
        current = self.state
        allowed = ALLOWED_TRANSITIONS.get(current, [])
        if new_state not in allowed:
            raise ValueError(
                f"Illegal transition {current.value} → {new_state.value} for {self.slug!r}. "
                f"Allowed: {[s.value for s in allowed]}"
            )
        self._data["state"] = new_state.value
        self._data["updated_at"] = _utc()
        self._data["transitions"].append({
            "from": current.value,
            "to": new_state.value,
            "at": _utc(),
            "note": note,
        })
        if evidence:
            self._data["evidence"].update(evidence)
        self._persist()

    def add_diagnostic(self, message: str, level: str = "ERROR") -> None:
        self._data["diagnostics"].append({"level": level, "message": message, "at": _utc()})
        self._data["updated_at"] = _utc()
        self._persist()

    def increment_retry(self) -> int:
        self._data["retry_count"] = self.retry_count + 1
        self._data["updated_at"] = _utc()
        self._persist()
        return self._data["retry_count"]

    def record_attestation(self, path: str) -> None:
        self._data["attestation_path"] = path
        self._data["updated_at"] = _utc()
        self._persist()

    def record_inventory(self, path: str) -> None:
        self._data["inventory_path"] = path
        self._data["updated_at"] = _utc()
        self._persist()

    def mark_published(self) -> None:
        if self.state != ArtifactState.QUALIFIED:
            raise ValueError(f"Cannot publish {self.slug!r}: state is {self.state.value}, must be QUALIFIED")
        self._data["published"] = True
        self.transition(ArtifactState.PUBLISHED, note="owner-approved publication")

    def reset_for_requalification(self, note: str = "owner-requested requalification") -> None:
        """Owner-controlled reset: allows FAILED/QUALIFIED/PUBLISHED → BUILDING."""
        self._data["state"] = ArtifactState.BUILDING.value
        self._data["retry_count"] = 0
        self._data["failure_class"] = None
        self._data["updated_at"] = _utc()
        self._data["evidence"] = {}
        self._data["attestation_path"] = None
        self._data["transitions"].append({
            "from": self.state.value, "to": ArtifactState.BUILDING.value,
            "at": _utc(), "note": note,
        })
        self._persist()

    def classify_failure(self, message: str) -> str:
        """Classify a failure as 'transient' or 'hard' based on message content."""
        lower = message.lower()
        for keyword in TRANSIENT_FAILURE_KEYWORDS:
            if keyword in lower:
                self._data["failure_class"] = "transient"
                self._persist()
                return "transient"
        self._data["failure_class"] = "hard"
        self._persist()
        return "hard"

    def to_dict(self) -> Dict[str, Any]:
        return dict(self._data)

    # ── persistence ───────────────────────────────────────────────────────────

    def _persist(self) -> None:
        """Atomic write: temp file + os.replace (POSIX rename — crash-safe)."""
        lock_file = _lock_path(self.slug)
        tmp = self.path.with_suffix(".tmp")
        with open(lock_file, "w", encoding="utf-8") as lf:
            fcntl.flock(lf, fcntl.LOCK_EX)
            try:
                tmp.write_text(json.dumps(self._data, indent=2) + "\n", encoding="utf-8")
                os.replace(tmp, self.path)
            finally:
                fcntl.flock(lf, fcntl.LOCK_UN)


def load_all_records() -> List[ArtifactRecord]:
    """Load every qualification record from the state directory."""
    records = []
    for p in sorted(QUAL_DIR.glob("*.json")):
        if p.stem in ("acceptance_report", "verify_all_report"):
            continue  # skip non-record files
        try:
            rec = ArtifactRecord.__new__(ArtifactRecord)
            rec.slug = p.stem
            rec.path = p
            rec._data = json.loads(p.read_text(encoding="utf-8"))
            # Must have schema and state to be a valid record
            if rec._data.get("schema") == "qualification-record-v1" and "state" in rec._data:
                records.append(rec)
        except Exception:
            pass
    return records


def get_or_create(slug: str, api_dir: Path, language: str) -> ArtifactRecord:
    """Return an existing record or create a fresh GENERATED one."""
    path = _state_path(slug)
    if path.exists():
        return ArtifactRecord(slug)
    return ArtifactRecord(slug, api_dir=api_dir, language=language)


# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# =============================================================================
