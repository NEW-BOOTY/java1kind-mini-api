#!/usr/bin/env python3
# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# JAVA1KIND™ API Qualification Engine — Customer-Requested Generation
# =============================================================================
"""
Separate generation mode that accepts explicit customer API requirements
and generates against them rather than randomly selecting functionality.

SECURITY GATE: This module is NOT exposed publicly. It requires:
  - Owner API key (OWNER_API_KEY env var)
  - Per-customer quota enforcement
  - Input validation against an allowlist of safe domain/entity/verb values
  - Billing authorization (quota check before generation)
  - Abuse detection (rate limit per customer token)

Do not wire this to any public HTTP endpoint without implementing
authentication, quotas, abuse controls, and billing authorization first.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
STATE_DIR = ROOT / ".factory_state"
CUSTOMER_REQUESTS_DIR = STATE_DIR / "customer_requests"
CUSTOMER_REQUESTS_DIR.mkdir(parents=True, exist_ok=True)
QUOTA_DB_PATH = STATE_DIR / "customer_quotas.json"

COPYRIGHT = "Copyright © Devin B. Royal. All Rights Reserved."

# ── Allowlists (mirrors API_DESIGNER.SH vocabulary) ──────────────────────────
ALLOWED_DOMAINS = {
    "Payments", "Invoicing", "Billing", "Subscriptions", "Revenue",
    "Logistics", "Shipping", "Fulfillment", "Inventory", "Warehouse",
    "Analytics", "Reporting", "Metrics", "Telemetry", "Insights",
    "Identity", "Authentication", "Authorization", "Access", "Credentials",
    "Compliance", "Audit", "Governance", "Risk", "Policy",
    "Notifications", "Messaging", "Alerts", "Events", "Webhooks",
    "Documents", "Contracts", "Records", "Archive", "Signatures",
    "Healthcare", "Banking", "Commerce", "HR", "Insurance",
    "Cybersecurity", "IoT", "Media", "Travel", "Education",
}

ALLOWED_ENTITIES = {
    "Account", "Asset", "Batch", "Bundle", "Case", "Certificate",
    "Claim", "Client", "Contract", "Credential", "Dataset", "Device",
    "Document", "Endpoint", "Entity", "Event", "File", "Flow",
    "Identity", "Invoice", "Job", "Key", "Ledger", "License",
    "Member", "Metric", "Order", "Package", "Payment", "Permission",
    "Pipeline", "Policy", "Profile", "Queue", "Record", "Report",
    "Request", "Resource", "Role", "Rule", "Schedule", "Session",
    "Statement", "Submission", "Subscription", "Task", "Token",
    "Transaction", "Transfer", "User", "Vendor", "Workflow",
}

ALLOWED_VERBS = {
    "Management", "Processing", "Orchestration", "Validation", "Tracking",
    "Monitoring", "Provisioning", "Routing", "Synchronization", "Aggregation",
    "Distribution", "Reconciliation", "Authorization", "Enforcement",
    "Classification", "Discovery", "Resolution", "Scheduling",
}

ALLOWED_LANGUAGES = {"python", "java"}

# ── Quota defaults ────────────────────────────────────────────────────────────
DEFAULT_QUOTA = 10        # APIs per customer per billing period
RATE_LIMIT_PER_HOUR = 5  # requests per customer per hour


class CustomerGenerationError(Exception):
    pass


class AuthError(CustomerGenerationError):
    pass


class QuotaError(CustomerGenerationError):
    pass


class ValidationError(CustomerGenerationError):
    pass


# ── Auth ──────────────────────────────────────────────────────────────────────

def _verify_owner_key(provided_key: str) -> bool:
    """Verify the owner key against OWNER_API_KEY env var."""
    expected = os.environ.get("OWNER_API_KEY", "")
    if not expected:
        raise AuthError("OWNER_API_KEY not configured — customer generation is disabled")
    import hmac as _hmac
    return _hmac.compare_digest(
        hashlib.sha256(provided_key.encode()).hexdigest(),
        hashlib.sha256(expected.encode()).hexdigest(),
    )


def _customer_token(customer_id: str) -> str:
    return hashlib.sha256(f"customer:{customer_id}".encode()).hexdigest()[:32]


# ── Quota ─────────────────────────────────────────────────────────────────────

def _load_quotas() -> Dict[str, Any]:
    if QUOTA_DB_PATH.exists():
        try:
            return json.loads(QUOTA_DB_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"customers": {}}


def _save_quotas(quotas: Dict[str, Any]) -> None:
    tmp = QUOTA_DB_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(quotas, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, QUOTA_DB_PATH)


def _check_and_consume_quota(customer_id: str) -> None:
    quotas = _load_quotas()
    now = time.time()
    cust = quotas["customers"].get(customer_id, {
        "quota_limit": DEFAULT_QUOTA,
        "quota_used": 0,
        "rate_limit_window": now,
        "rate_limit_count": 0,
        "requests": [],
    })

    # Rate limit check (per-hour)
    window_start = now - 3600
    recent = [t for t in cust.get("requests", []) if t >= window_start]
    if len(recent) >= RATE_LIMIT_PER_HOUR:
        raise QuotaError(
            f"Rate limit exceeded: {RATE_LIMIT_PER_HOUR} requests/hour for customer {customer_id!r}"
        )

    # Quota check
    if cust.get("quota_used", 0) >= cust.get("quota_limit", DEFAULT_QUOTA):
        raise QuotaError(
            f"Quota exhausted: {customer_id!r} has used all {cust['quota_limit']} allotted APIs"
        )

    # Consume
    cust["quota_used"] = cust.get("quota_used", 0) + 1
    cust["requests"] = recent + [now]
    quotas["customers"][customer_id] = cust
    _save_quotas(quotas)


# ── Input validation ──────────────────────────────────────────────────────────

_SAFE_ID_RE = re.compile(r'^[A-Za-z0-9_\-]{1,80}$')


def validate_requirements(req: Dict[str, Any]) -> Dict[str, Any]:
    """
    Validate and sanitize customer generation requirements.
    Returns cleaned requirements dict. Raises ValidationError on bad input.
    """
    domain = str(req.get("domain", "")).strip()
    entity = str(req.get("entity", "")).strip()
    verb = str(req.get("verb", "")).strip()
    language = str(req.get("language", "python")).strip().lower()
    prefix = str(req.get("prefix", "Custom")).strip()
    customer_id = str(req.get("customer_id", "")).strip()

    errors = []
    if domain not in ALLOWED_DOMAINS:
        errors.append(f"domain {domain!r} not in allowed list")
    if entity not in ALLOWED_ENTITIES:
        errors.append(f"entity {entity!r} not in allowed list")
    if verb not in ALLOWED_VERBS:
        errors.append(f"verb {verb!r} not in allowed list")
    if language not in ALLOWED_LANGUAGES:
        errors.append(f"language {language!r} not supported")
    if not _SAFE_ID_RE.match(prefix):
        errors.append(f"prefix {prefix!r} contains unsafe characters")
    if not customer_id or not _SAFE_ID_RE.match(customer_id):
        errors.append(f"customer_id {customer_id!r} is invalid")
    if errors:
        raise ValidationError("; ".join(errors))

    return {
        "domain": domain,
        "entity": entity,
        "verb": verb,
        "language": language,
        "prefix": prefix,
        "customer_id": customer_id,
    }


# ── Generation ────────────────────────────────────────────────────────────────

def generate_customer_api(
    requirements: Dict[str, Any],
    owner_api_key: str,
) -> Dict[str, Any]:
    """
    Generate an API from explicit customer requirements.

    Args:
        requirements: dict with keys: domain, entity, verb, language, prefix, customer_id
        owner_api_key: must match OWNER_API_KEY env var

    Returns:
        dict with: slug, api_dir, language, request_id, generated_at

    Raises:
        AuthError, QuotaError, ValidationError, CustomerGenerationError
    """
    # Auth
    if not _verify_owner_key(owner_api_key):
        raise AuthError("Invalid owner API key")

    # Validate
    clean = validate_requirements(requirements)

    # Quota/rate-limit check
    _check_and_consume_quota(clean["customer_id"])

    # Record the request
    req_id = hashlib.sha256(
        f"{clean['customer_id']}:{clean['domain']}:{clean['entity']}:{time.time()}".encode()
    ).hexdigest()[:16]

    request_record = {
        "request_id": req_id,
        "customer_id": clean["customer_id"],
        "requirements": clean,
        "status": "generating",
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "copyright": COPYRIGHT,
    }
    req_file = CUSTOMER_REQUESTS_DIR / f"{req_id}.json"
    req_file.write_text(json.dumps(request_record, indent=2) + "\n", encoding="utf-8")

    # Write a spec file and invoke the engineer
    import secrets, re as _re, time as _time
    from pathlib import Path as _Path

    def slugify(v: str) -> str:
        v = v.lower().strip()
        v = _re.sub(r"[^a-z0-9]+", "-", v)
        return v.strip("-")

    ts = int(_time.time())
    token = secrets.token_hex(3)
    name = f"{clean['prefix']} {clean['domain']} {clean['entity']} {clean['verb']} API"
    slug = slugify(f"{clean['prefix']}-{clean['domain']}-{clean['entity']}-{clean['verb']}-{ts}-{token}")

    spec = {
        "copyright": COPYRIGHT,
        "api": {
            "name": name,
            "slug": slug,
            "version": "1.0.0",
            "business_domain": clean["domain"],
            "entity": clean["entity"],
            "verb": clean["verb"],
            "prefix": clean["prefix"],
            "language": clean["language"],
            "description": (
                f"Customer-specified {clean['domain']} {clean['entity']} {clean['verb']} API "
                f"for {clean['prefix']} enterprise deployments."
            ),
            "base_path": f"/api/v1/{slugify(clean['prefix'] + '-' + clean['domain'] + '-' + clean['entity'])}",
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "customer_id": clean["customer_id"],
            "request_id": req_id,
        },
        "security": {
            "api_key_header": "X-API-Key",
            "rate_limit_per_minute": 120,
            "cors_origins": ["http://localhost:3000"],
        },
        "resources": [{
            "name": clean["entity"],
            "route": slugify(clean["entity"]) + "s",
            "description": f"{clean['domain']} {clean['entity']} resource.",
            "fields": [
                {"name": "id", "type": "string", "required": True},
                {"name": "name", "type": "string", "required": True},
                {"name": "status", "type": "string", "required": True},
                {"name": "tenant_id", "type": "string", "required": True},
                {"name": "created_at", "type": "string", "required": True},
            ],
        }],
    }

    specs_dir = STATE_DIR / "specs"
    specs_dir.mkdir(parents=True, exist_ok=True)
    spec_file = specs_dir / f"{slug}.json"
    spec_file.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")

    # Run the engineer to build the API from this spec
    result = subprocess.run(
        ["bash", str(ROOT / "api_engineer.sh")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "API_FACTORY_ONCE": "1"},
    )

    # Locate the generated API dir
    gen_dir = ROOT / "generated_apis" / slug
    api_dir = None
    for lang_dir in [gen_dir / clean["language"], gen_dir]:
        if lang_dir.exists():
            api_dir = lang_dir
            break

    # Update request record
    request_record["status"] = "generated" if api_dir else "failed"
    request_record["slug"] = slug
    request_record["api_dir"] = str(api_dir) if api_dir else None
    request_record["engineer_returncode"] = result.returncode
    req_file.write_text(json.dumps(request_record, indent=2) + "\n", encoding="utf-8")

    if not api_dir:
        raise CustomerGenerationError(
            f"Engineer failed to generate API for request {req_id}: {result.stderr[-500:]}"
        )

    return {
        "request_id": req_id,
        "slug": slug,
        "api_dir": str(api_dir),
        "language": clean["language"],
        "generated_at": request_record["created_at"],
        "customer_id": clean["customer_id"],
    }


def list_customer_requests(customer_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """List customer generation requests, optionally filtered by customer_id."""
    requests = []
    for f in sorted(CUSTOMER_REQUESTS_DIR.glob("*.json")):
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
            if customer_id is None or rec.get("customer_id") == customer_id:
                requests.append(rec)
        except Exception:
            pass
    return requests


# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# =============================================================================
