#!/usr/bin/env python3
# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# JAVA1KIND™ API Qualification Engine — Extended Attestation
# =============================================================================
"""
Extends the existing factory_platform.py attestation mechanism to produce a
full qualification evidence envelope that includes:

  - artifact identifier and source-code digest
  - build-environment identity (Python/Java/Maven versions)
  - dependency checksums (requirements.txt hash or pom.xml hash)
  - test results (passed/failed/errors counts)
  - HTTP verification results (status codes, response bodies)
  - security verification results (auth tests, negative tests)
  - execution timestamps
  - qualification policy version
  - HMAC-SHA256 signature over the canonical JSON payload

The attestation DISTINGUISHES between:
  FACTORY_GENERATED  — source was produced by the factory, no qual yet
  FACTORY_QUALIFIED  — passed all 12 qualification steps
  INDEPENDENTLY_AUDITED — would require external review (future gate)

A signature proves origin and integrity of the EVIDENCE, not the
absence of software vulnerabilities.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import platform
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
STATE_DIR = ROOT / ".factory_state"
ATTESTATIONS_DIR = STATE_DIR / "attestations"
ATTESTATIONS_DIR.mkdir(parents=True, exist_ok=True)

COPYRIGHT = "Copyright © Devin B. Royal. All Rights Reserved."
SCHEMA_VERSION = "qualification-attestation-v1"
POLICY_VERSION = "1.0.0"

# Attestation tiers
TIER_FACTORY_GENERATED   = "FACTORY_GENERATED"
TIER_FACTORY_QUALIFIED   = "FACTORY_QUALIFIED"
TIER_INDEPENDENTLY_AUDITED = "INDEPENDENTLY_AUDITED"  # reserved


def _utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _git_value(*args: str) -> str:
    try:
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True,
                                        stderr=subprocess.DEVNULL).strip()
    except Exception:
        return "unknown"


def _runtime_identity() -> Dict[str, str]:
    """Capture build-environment identity for the attestation."""
    py_ver = platform.python_version()
    java_ver = "unknown"
    mvn_ver = "unknown"

    try:
        out = subprocess.check_output(["java", "-version"], stderr=subprocess.STDOUT,
                                       text=True, timeout=5)
        m = re.search(r'version "([^"]+)"', out)
        if m:
            java_ver = m.group(1)
    except Exception:
        pass

    try:
        out = subprocess.check_output(
            [os.path.expanduser("~/.sdkman/candidates/maven/current/bin/mvn"), "--version"],
            text=True, timeout=5)
        m = re.search(r"Apache Maven ([^\s]+)", out)
        if m:
            mvn_ver = m.group(1)
    except Exception:
        pass

    return {
        "python_version": py_ver,
        "java_version": java_ver,
        "maven_version": mvn_ver,
        "os": platform.platform(),
        "hostname_hash": hashlib.sha256(platform.node().encode()).hexdigest()[:16],
    }


def _dep_digest(api_dir: Path, language: str) -> str:
    """Hash the dependency manifest to detect supply-chain changes."""
    if language == "python":
        req = api_dir / "requirements.txt"
        if req.exists():
            return hashlib.sha256(req.read_bytes()).hexdigest()
    elif language == "java":
        pom = api_dir / "pom.xml"
        if pom.exists():
            return hashlib.sha256(pom.read_bytes()).hexdigest()
    return "unknown"


def _source_digest(api_dir: Path) -> str:
    """Deterministic SHA-256 over all non-generated source files."""
    h = hashlib.sha256()
    skip = {".venv", "__pycache__", "target", ".git", "node_modules"}
    for p in sorted(api_dir.rglob("*")):
        if p.is_file() and not any(s in p.parts for s in skip):
            rel = p.relative_to(api_dir).as_posix()
            fh = hashlib.sha256(p.read_bytes()).hexdigest()
            h.update(rel.encode() + b"\0" + fh.encode() + b"\0")
    return h.hexdigest()


def _extract_evidence_summary(evidence: Dict[str, Any]) -> Dict[str, Any]:
    """Pull the key verification data points out of the qualification evidence dict."""
    def _get(key: str) -> Any:
        return evidence.get(key, {})

    return {
        "http_health_status": _get("step_07_http_health").get("status_code"),
        "http_health_passed": _get("step_07_http_health").get("passed"),
        "compliance_passed": _get("step_08_compliance_validation").get("passed"),
        "auth_no_key_status": _get("step_09_auth").get("no_key_status"),
        "auth_valid_key_status": _get("step_09_auth").get("valid_key_status"),
        "auth_passed": _get("step_09_auth").get("passed"),
        "negative_tests_passed": _get("step_10_negative_security").get("passed"),
        "unit_test_summary": _get("step_04_unit_tests").get("test_summary"),
        "resource_memory_mb": _get("step_11_resources").get("memory_mb"),
        "shutdown_clean": _get("step_12_shutdown").get("passed"),
    }


def create_qualification_attestation(
    slug: str,
    api_dir: Path,
    language: str,
    qualification_record: Dict[str, Any],
) -> Path:
    """
    Build and persist a full qualification attestation record.
    Returns the path to the written attestation JSON.
    """
    evidence = qualification_record.get("evidence", {})
    tier = (
        TIER_FACTORY_QUALIFIED
        if qualification_record.get("state") == "QUALIFIED"
        else TIER_FACTORY_GENERATED
    )

    record: Dict[str, Any] = {
        "schema": SCHEMA_VERSION,
        "copyright": COPYRIGHT,
        "artifact_id": slug,
        "artifact_tier": tier,
        "qualification_policy_version": POLICY_VERSION,

        # Source integrity
        "source_digest": _source_digest(api_dir),
        "dependency_digest": _dep_digest(api_dir, language),
        "language": language,

        # Build environment
        "build_environment": _runtime_identity(),

        # Source provenance
        "source_commit": _git_value("rev-parse", "HEAD"),
        "source_status": _git_value("status", "--short"),

        # Timing
        "qualification_started_at": evidence.get("qualification_started_at", "unknown"),
        "qualification_completed_at": evidence.get("qualification_completed_at", _utc()),
        "attested_at": _utc(),

        # Test results
        "unit_test_results": qualification_record.get("evidence", {}).get("step_04_unit_tests", {}).get("test_summary"),

        # HTTP verification
        "http_verification": _extract_evidence_summary(evidence),

        # Security verification
        "auth_enforcement_verified": evidence.get("step_09_auth", {}).get("passed", False),
        "negative_tests_passed": evidence.get("step_10_negative_security", {}).get("passed", False),

        # Lifecycle
        "state": qualification_record.get("state"),
        "retry_count": qualification_record.get("retry_count", 0),
        "diagnostics_count": len(qualification_record.get("diagnostics", [])),

        # Disclaimer
        "security_disclaimer": (
            "This attestation proves the origin and integrity of qualification evidence. "
            "It does not certify the absence of software vulnerabilities. "
            "Independent security review is recommended before production deployment."
        ),
    }

    # Signature: HMAC-SHA256 over canonical JSON of data fields only (not sig fields)
    key = os.getenv("FACTORY_ATTESTATION_KEY", "")
    data_only = {k: v for k, v in record.items()
                 if k not in ("signature", "signature_algorithm", "signature_status")}
    payload = json.dumps(data_only, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if key:
        sig = hmac.new(key.encode("utf-8"), payload, hashlib.sha256).hexdigest()
        record["signature"] = sig
        record["signature_algorithm"] = "hmac-sha256"
        record["signature_status"] = "signed"
    else:
        record["signature"] = None
        record["signature_algorithm"] = "none"
        record["signature_status"] = "unsigned — set FACTORY_ATTESTATION_KEY for production"

    # Write
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    safe_slug = re.sub(r"[^A-Za-z0-9_.\-]+", "-", slug).strip("-")
    out_path = ATTESTATIONS_DIR / f"{ts}-qual-{safe_slug}.json"
    out_path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return out_path


def verify_attestation(attestation_path: Path, key: str = "") -> Dict[str, Any]:
    """
    Verify an attestation file. Checks HMAC if key is provided.
    Returns dict with 'valid', 'reason', 'record'.
    """
    try:
        record = json.loads(attestation_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"valid": False, "reason": f"parse error: {exc}", "record": {}}

    sig_status = record.get("signature_status", "")
    if "unsigned" in sig_status:
        return {"valid": True, "reason": "unsigned — integrity not verified", "record": record}

    if not key:
        return {"valid": True, "reason": "no key provided — signature not checked", "record": record}

    # Extract and remove the three signature fields before hashing
    stored_sig = record.pop("signature", None)
    record.pop("signature_algorithm", None)
    record.pop("signature_status", None)

    payload = json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")
    expected = hmac.new(key.encode("utf-8"), payload, hashlib.sha256).hexdigest()

    # Restore
    record["signature"] = stored_sig
    record["signature_algorithm"] = "hmac-sha256"
    record["signature_status"] = "signed"

    if hmac.compare_digest(stored_sig or "", expected):
        return {"valid": True, "reason": "signature verified", "record": record}
    return {"valid": False, "reason": "signature mismatch — record may have been tampered", "record": record}


# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# =============================================================================
