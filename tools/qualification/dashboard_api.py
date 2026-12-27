#!/usr/bin/env python3
# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# JAVA1KIND™ API Qualification Engine — Dashboard API Extension
# =============================================================================
"""
Provides the qualification-specific data functions used by the governance
dashboard extension routes.  Imported by server.py.

Exposed functions (all return plain dicts, no HTTP logic):
  qualification_summary()        — totals for dashboard header stats
  qualification_detail()         — per-artifact state list
  qualification_latest()         — N most-recent qualification events
  trigger_requalification(slug)  — owner-controlled requalify action
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from qualification.states import (
    ArtifactRecord,
    ArtifactState,
    load_all_records,
    _state_path,
)
from qualification.inventory import get_inventory_summary, get_full_inventory

COPYRIGHT = "Copyright © Devin B. Royal. All Rights Reserved."


def _utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def qualification_summary() -> Dict[str, Any]:
    """
    Fast summary for the dashboard header.
    Returns counts by state, average duration, and pending count.
    """
    records = load_all_records()
    counts: Dict[str, int] = {s.value: 0 for s in ArtifactState}
    durations: List[float] = []

    for rec in records:
        counts[rec.state.value] = counts.get(rec.state.value, 0) + 1
        # Compute duration if we have start and end timestamps
        ev = rec.get_evidence()
        start = ev.get("qualification_started_at")
        end = ev.get("qualification_completed_at")
        if start and end:
            try:
                fmt = "%Y-%m-%dT%H:%M:%SZ"
                s = datetime.strptime(start, fmt).replace(tzinfo=timezone.utc)
                e = datetime.strptime(end, fmt).replace(tzinfo=timezone.utc)
                durations.append((e - s).total_seconds())
            except Exception:
                pass

    avg_duration = round(sum(durations) / len(durations), 1) if durations else 0.0
    inv_summary = get_inventory_summary()

    return {
        "generated_at": _utc(),
        "total_generated": len(records),
        "qualified": counts.get("QUALIFIED", 0),
        "failed": counts.get("FAILED", 0),
        "quarantined": counts.get("QUARANTINED", 0),
        "published": counts.get("PUBLISHED", 0),
        "pending": counts.get("GENERATED", 0) + counts.get("BUILDING", 0)
                   + counts.get("TESTING", 0) + counts.get("RUNNING", 0)
                   + counts.get("VERIFYING", 0),
        "by_state": counts,
        "avg_qualification_duration_sec": avg_duration,
        "inventory_published": inv_summary.get("published", 0),
        "copyright": COPYRIGHT,
    }


def qualification_detail(limit: int = 200) -> List[Dict[str, Any]]:
    """
    Return per-artifact qualification records, most recently updated first.
    Strips large evidence blobs for dashboard display.
    """
    records = load_all_records()
    records.sort(key=lambda r: r.to_dict().get("updated_at", ""), reverse=True)
    result = []
    for rec in records[:limit]:
        d = rec.to_dict()
        # Trim evidence for dashboard bandwidth
        ev = d.get("evidence", {})
        d["evidence_summary"] = {
            k: v for k, v in ev.items()
            if k in ("qualification_started_at", "qualification_completed_at",
                     "failure_message", "failure_at")
        }
        d.pop("evidence", None)
        result.append(d)
    return result


def qualification_latest(n: int = 10) -> List[Dict[str, Any]]:
    """
    Return the N most recent state transition events across all artifacts.
    """
    events = []
    for rec in load_all_records():
        for t in rec.to_dict().get("transitions", []):
            events.append({
                "slug": rec.slug,
                "language": rec.language,
                "from": t.get("from"),
                "to": t.get("to"),
                "at": t.get("at"),
                "note": t.get("note", ""),
            })
    events.sort(key=lambda e: e.get("at", ""), reverse=True)
    return events[:n]


def qualification_resource_usage() -> Dict[str, Any]:
    """Aggregate resource metrics from VERIFYING-step evidence."""
    records = load_all_records()
    mem_samples = []
    for rec in records:
        ev = rec.get_evidence()
        mem = ev.get("step_11_resources", {}).get("memory_mb")
        if mem and mem > 0:
            mem_samples.append(mem)
    return {
        "memory_samples": len(mem_samples),
        "avg_memory_mb": round(sum(mem_samples) / len(mem_samples), 1) if mem_samples else 0.0,
        "max_memory_mb": round(max(mem_samples), 1) if mem_samples else 0.0,
    }


def trigger_requalification(slug: str) -> Dict[str, Any]:
    """
    Owner-controlled action: reset a qualified/failed artifact for re-qualification.
    The actual qualification run must be triggered separately (via qualify_worker).
    Returns the updated record summary.
    """
    path = _state_path(slug)
    if not path.exists():
        raise ValueError(f"No qualification record found for {slug!r}")
    rec = ArtifactRecord(slug)
    if rec.state == ArtifactState.QUARANTINED:
        # Hard-quarantined artifacts require explicit admin override
        rec._data["state"] = ArtifactState.BUILDING.value
        rec._data["failure_class"] = None
        rec._data["retry_count"] = 0
        rec._data["updated_at"] = _utc()
        rec._data["transitions"].append({
            "from": "QUARANTINED",
            "to": "BUILDING",
            "at": _utc(),
            "note": "admin override requalification",
        })
        rec._persist()
    else:
        rec.reset_for_requalification()

    return {
        "slug": slug,
        "new_state": rec.state.value,
        "message": "Artifact reset for re-qualification. Run qualify_worker to execute.",
        "updated_at": _utc(),
    }


def publish_qualified_artifact(slug: str) -> Dict[str, Any]:
    """Owner-controlled publication gate. Delegates to inventory.publish_artifact."""
    from qualification.inventory import publish_artifact
    return publish_artifact(slug)


# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# =============================================================================
