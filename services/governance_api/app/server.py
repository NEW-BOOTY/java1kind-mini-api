#!/usr/bin/env python3
# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# Governance API and dashboard for the Software Production Operating System.
# =============================================================================

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

# ── Qualification dashboard extension (graceful degradation if not installed) ─
try:
    _QUAL_ROOT = Path(__file__).resolve().parents[3] / "tools"
    if str(_QUAL_ROOT) not in sys.path:
        sys.path.insert(0, str(_QUAL_ROOT))
    from qualification.dashboard_api import (
        qualification_summary,
        qualification_detail,
        qualification_latest,
        qualification_resource_usage,
        trigger_requalification,
        publish_qualified_artifact,
    )
    _QUAL_AVAILABLE = True
except Exception as _qual_err:
    _QUAL_AVAILABLE = False
    def qualification_summary(): return {"error": f"qualification module unavailable: {_qual_err}"}
    def qualification_detail(limit=200): return []
    def qualification_latest(n=10): return []
    def qualification_resource_usage(): return {}
    def trigger_requalification(slug): raise RuntimeError(f"qualification module unavailable: {_qual_err}")
    def publish_qualified_artifact(slug): raise RuntimeError(f"qualification module unavailable: {_qual_err}")

# F-005: allowlist for all user-controlled strings passed to the factory subprocess.
# Only module names, identifiers, categories, and similar tokens are permitted.
# Anything not matching is rejected before it reaches subprocess arguments.
_SAFE_ARG_RE = re.compile(r'^[A-Za-z0-9_.\-]{1,128}$')
_SAFE_PRICE_RE = re.compile(r'^[A-Za-z0-9 .$,\-]{1,64}$')
_SAFE_PATH_RE = re.compile(r'^[A-Za-z0-9_.\-/]{1,256}$')


def _validate_arg(value: str, pattern: re.Pattern = _SAFE_ARG_RE, field: str = "argument") -> str:
    """Raise ValueError if value does not match the safety pattern."""
    if not value or not pattern.match(value):
        raise ValueError(f"Invalid {field}: {value!r}. Only safe identifier characters are permitted.")
    return value

ROOT = Path(__file__).resolve().parents[3]
DB_PATH = ROOT / ".factory_state" / "factory.db"
STATIC_DIR = Path(__file__).resolve().parents[1] / "static"
COPYRIGHT_TEXT = "Copyright © Devin B. Royal. All Rights Reserved."
QUARANTINE_CACHE = {"created_at": 0.0, "payload": {"items": []}}

# ── Phase 2: Global exception handler (additive) ─────────────────────────────
import sys as _sys
_RELIABILITY_ROOT = ROOT / "services" / "reliability"
if str(_RELIABILITY_ROOT.parent) not in _sys.path:
    _sys.path.insert(0, str(_RELIABILITY_ROOT.parent))
try:
    from services.reliability.exception_handler import ReliableHandlerMixin as _ReliableHandlerMixin
except ImportError:
    class _ReliableHandlerMixin:  # type: ignore[no-redef]
        """Graceful degradation if reliability module is unavailable."""


# VM REFACTOR (2026-11-24, VM copy only): factory.db access goes through
# the shared dbal data-access layer (tools/dbal.py) — SQLite by default,
# PostgreSQL when FACTORY_DB_BACKEND=postgres. See POSTGRES-CUTOVER-PLAN.md.
_sys.path.insert(0, str(ROOT / "tools"))
import dbal  # noqa: E402


def run_factory(*args: str) -> dict:
    # VM HOSTING ADAPTATION (2026-11-24, VM copy only): the drive original
    # hard-codes timeout=30, which is shorter than real factory actions
    # (generate/test/productize run for minutes: venv creation, pip install,
    # pytest). The timeout is now FACTORY_TIMEOUT_SECONDS (default 1800).
    # Actions are serialized by the factory entry point's flock, so a long
    # action cannot interleave with another one.
    timeout = int(os.getenv("FACTORY_TIMEOUT_SECONDS", "1800"))
    proc = subprocess.run([str(ROOT / "factory"), "--json", *args], cwd=ROOT, text=True, capture_output=True, timeout=timeout)
    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        payload = {"stdout": proc.stdout}
    payload["returncode"] = proc.returncode
    if proc.stderr:
        payload["stderr"] = proc.stderr
    return payload


def conn():
    connection = dbal.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    # ── Phase 3 / Phase 5: WAL mode + busy timeout for concurrent access ──────
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA busy_timeout=5000")
    return connection


def rows(query: str, params=()):
    with conn() as db:
        return [dict(row) for row in db.execute(query, params)]


def scalar(query: str, params=()) -> int:
    with conn() as db:
        row = db.execute(query, params).fetchone()
        return int(row[0]) if row else 0


def service_rows() -> list[dict]:
    services = []
    pids_dir = ROOT / ".factory_state" / "pids"
    for service in ("api_engineer", "api_regenerator", "governance_api", "api_gateway"):
        pid = None
        status = "stopped"
        pid_file = pids_dir / f"{service}.pid"
        if pid_file.exists():
            try:
                pid = int(pid_file.read_text(encoding="utf-8").strip())
                os.kill(pid, 0)
                status = "running"
            except Exception:
                status = "stale"
        services.append({"service": service, "pid": pid, "status": status})
    return services


def dashboard_status() -> dict:
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "supervisor": service_rows(),
        "modules": scalar("SELECT COUNT(*) FROM modules"),
        "registry_entries": scalar("SELECT COUNT(*) FROM registry_entries"),
        "tenants": scalar("SELECT COUNT(*) FROM tenants"),
        "attestations": scalar("SELECT COUNT(*) FROM attestations"),
        "policy_violations": scalar("SELECT COUNT(*) FROM policy_violations"),
        "quarantine_items": scalar("SELECT COUNT(*) FROM quarantine_decisions"),
        "security_findings": scalar("SELECT COUNT(*) FROM security_findings"),
        "endpoints": scalar("SELECT COUNT(*) FROM endpoint_inventory"),
        "jobs": scalar("SELECT COUNT(*) FROM jobs WHERE status='queued'"),
        "marketplace_items": scalar("SELECT COUNT(*) FROM marketplace_items"),
        "product_packages": scalar("SELECT COUNT(*) FROM product_packages"),
        "legal_documents": scalar("SELECT COUNT(*) FROM legal_documents"),
        "zero_trust_reports": scalar("SELECT COUNT(*) FROM zero_trust_reports"),
    }


def cached_quarantine() -> dict:
    now = time.time()
    if now - float(QUARANTINE_CACHE["created_at"]) < 60:
        return QUARANTINE_CACHE["payload"]
    payload = run_factory("quarantine", "list")
    QUARANTINE_CACHE["created_at"] = now
    QUARANTINE_CACHE["payload"] = payload
    return payload


def verify_api_key(headers) -> tuple[bool, str]:
    # SECURITY: fails-closed — if GOVERNANCE_API_KEY is not set, ALL
    # authenticated requests are rejected. Comparison is constant-time via
    # hmac.compare_digest to prevent timing-based key enumeration.
    import hmac as _hmac
    expected = os.getenv("GOVERNANCE_API_KEY", "")
    if not expected:
        return False, ""
    provided = headers.get("X-API-Key", "")
    if not provided:
        return False, ""
    expected_hash = hashlib.sha256(expected.encode()).hexdigest()
    provided_hash = hashlib.sha256(provided.encode()).hexdigest()
    if not _hmac.compare_digest(expected_hash, provided_hash):
        return False, ""
    return True, "platform"


class Handler(_ReliableHandlerMixin, BaseHTTPRequestHandler):
    server_version = "SPOSGovernanceAPI/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def send_json(self, payload: dict, status: int = 200):
        data = json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def send_static(self, name: str = "index.html"):
        path = (STATIC_DIR / name).resolve()
        if not str(path).startswith(str(STATIC_DIR.resolve())) or not path.exists():
            self.send_json({"error": "not found"}, 404)
            return
        data = path.read_bytes()
        content_type = "text/html; charset=utf-8" if path.suffix == ".html" else "text/plain; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def require_auth(self) -> bool:
        ok, tenant = verify_api_key(self.headers)
        if not ok:
            self.send_json({"error": "unauthorized"}, 401)
            return False
        self.tenant = tenant
        return True

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path in {"/", "/dashboard"}:
            self.send_static("index.html")
            return
        if path == "/health":
            # ── Phase 6: Deep health check — probe actual DB connectivity ─────
            db_ok = False
            db_error = ""
            try:
                with conn() as db:
                    db.execute("SELECT COUNT(*) FROM modules").fetchone()
                db_ok = True
            except Exception as exc:
                db_error = str(exc)[:200]
            health_payload: dict = {
                "status": "ok" if db_ok else "degraded",
                "service": "governance_api",
                "database": "ok" if db_ok else f"error: {db_error}",
                "copyright": COPYRIGHT_TEXT,
            }
            self.send_json(health_payload, 200 if db_ok else 503)
            return
        if not self.require_auth():
            return
        if path == "/api/status":
            self.send_json(dashboard_status())
        elif path == "/api/modules":
            self.send_json({"modules": rows("SELECT * FROM modules ORDER BY name")})
        elif path == "/api/registry":
            self.send_json({"registry": rows("SELECT * FROM registry_entries ORDER BY name")})
        elif path == "/api/tenants":
            self.send_json({"tenants": rows("SELECT * FROM tenants ORDER BY id")})
        elif path == "/api/attestations":
            self.send_json({"attestations": rows("SELECT * FROM attestations ORDER BY created_at DESC LIMIT 200")})
        elif path == "/api/policy":
            self.send_json({"violations": rows("SELECT * FROM policy_violations ORDER BY created_at DESC LIMIT 500")})
        elif path == "/api/quarantine":
            self.send_json(cached_quarantine())
        elif path == "/api/billing":
            self.send_json({"billing": rows("SELECT * FROM billing_events ORDER BY created_at DESC LIMIT 200")})
        elif path == "/api/metering":
            self.send_json({"metering": rows("SELECT * FROM usage_events ORDER BY created_at DESC LIMIT 200")})
        elif path == "/api/compliance":
            files = sorted((ROOT / ".factory_state" / "compliance").glob("*.json"), reverse=True)
            self.send_json({"exports": [str(path.relative_to(ROOT)) for path in files[:200]]})
        elif path == "/api/security":
            self.send_json({"findings": rows("SELECT * FROM security_findings ORDER BY created_at DESC LIMIT 500")})
        elif path == "/api/endpoints":
            self.send_json({"endpoints": rows("SELECT * FROM endpoint_inventory ORDER BY module, route LIMIT 1000")})
        elif path == "/api/jobs":
            self.send_json({"jobs": rows("SELECT * FROM jobs ORDER BY created_at DESC LIMIT 200")})
        elif path == "/api/marketplace":
            self.send_json({"items": rows("SELECT * FROM marketplace_items ORDER BY module LIMIT 500")})
        elif path == "/api/releases":
            self.send_json({"releases": rows("SELECT * FROM releases ORDER BY created_at DESC LIMIT 200"), "products": rows("SELECT * FROM product_packages ORDER BY created_at DESC LIMIT 200")})
        elif path == "/api/invoices":
            self.send_json({"invoices": rows("SELECT * FROM invoices ORDER BY created_at DESC LIMIT 200")})
        elif path == "/api/verification":
            self.send_json({"events": rows("SELECT * FROM verification_events ORDER BY created_at DESC LIMIT 200")})
        elif path == "/api/legal":
            self.send_json({"documents": rows("SELECT * FROM legal_documents ORDER BY name, version DESC LIMIT 200")})
        elif path == "/api/zero-trust":
            self.send_json({"reports": rows("SELECT * FROM zero_trust_reports ORDER BY created_at DESC LIMIT 200"), "gateway_policies": rows("SELECT * FROM gateway_policies ORDER BY created_at DESC LIMIT 50")})
        elif path == "/api/audit-chain":
            self.send_json(run_factory("audit", "verify"))
        # ── Qualification dashboard routes ────────────────────────────────
        elif path == "/api/qualification/summary":
            self.send_json(qualification_summary())
        elif path == "/api/qualification/detail":
            self.send_json({"records": qualification_detail()})
        elif path == "/api/qualification/latest":
            self.send_json({"events": qualification_latest()})
        elif path == "/api/qualification/resources":
            self.send_json(qualification_resource_usage())
        # ── Phase 7: Platform health report (additive) ────────────────────
        elif path == "/api/platform-health":
            import os as _os
            health_path = ROOT / ".factory_state" / "reliability" / "platform_health.json"
            if health_path.exists():
                try:
                    self.send_json(json.loads(health_path.read_text(encoding="utf-8")))
                except Exception:
                    self.send_json({"error": "health report unreadable"}, 500)
            else:
                self.send_json({"status": "no_report", "message": "Health monitor not running. Start with: python3 services/reliability/health_monitor.py"}, 404)
        # ── Phase 7: Crash history (additive) ────────────────────────────
        elif path == "/api/crash-history":
            crash_path = ROOT / ".factory_state" / "reliability" / "crash_history.json"
            if crash_path.exists():
                try:
                    self.send_json(json.loads(crash_path.read_text(encoding="utf-8")))
                except Exception:
                    self.send_json({"error": "crash history unreadable"}, 500)
            else:
                self.send_json({"services": {}, "message": "No crashes recorded yet."})
        else:
            self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if not self.require_auth():
            return
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length).decode("utf-8") if length else ""
        try:
            data = json.loads(body or "{}")
        except json.JSONDecodeError:
            self.send_json({"error": "invalid JSON body"}, 400)
            return

        # F-005: Validate all user-controlled fields before they touch subprocess args.
        try:
            module = _validate_arg(data.get("module", "unknown"), field="module") if data.get("module") else "unknown"
            job_type = _validate_arg(data.get("job_type", "security"), field="job_type") if data.get("job_type") else "security"
            tenant = _validate_arg(data.get("tenant", "platform"), field="tenant") if data.get("tenant") else "platform"
            category = _validate_arg(data.get("category", "api"), field="category") if data.get("category") else "api"
            price = _validate_arg(data.get("price", "Contact-sales"), _SAFE_PRICE_RE, "price") if data.get("price") else "Contact-sales"
            name = _validate_arg(data.get("name", "Generated-API"), field="name") if data.get("name") else "Generated-API"
            language = _validate_arg(data.get("language", "python"), field="language") if data.get("language") else "python"
            artifact_path = _validate_arg(data.get("path", ""), _SAFE_PATH_RE, "path") if data.get("path") else ""
        except ValueError as exc:
            self.send_json({"error": str(exc)}, 400)
            return

        if path == "/api/actions/heal":
            self.send_json(run_factory("heal"))
        elif path == "/api/actions/build":
            self.send_json(run_factory("build", "module", module))
        elif path == "/api/actions/test":
            self.send_json(run_factory("test", "module", module))
        elif path == "/api/actions/deploy":
            self.send_json(run_factory("deploy", "module", module))
        elif path == "/api/actions/attest":
            self.send_json(run_factory("attest", "module", module))
        elif path == "/api/actions/release":
            self.send_json(run_factory("release", module))
        elif path == "/api/actions/productize":
            self.send_json(run_factory("productize", module))
        elif path == "/api/actions/compliance":
            self.send_json(run_factory("compliance", "export", module))
        elif path == "/api/actions/security-scan":
            self.send_json(run_factory("security", "scan", module))
        elif path == "/api/actions/zero-trust":
            self.send_json(run_factory("zero-trust", "check", module))
        elif path == "/api/actions/legal-generate":
            self.send_json(run_factory("legal", "generate"))
        elif path == "/api/actions/gateway-policy":
            self.send_json(run_factory("gateway", "policy"))
        elif path == "/api/actions/discover-endpoints":
            self.send_json(run_factory("endpoints", "discover", module))
        elif path == "/api/actions/queue":
            self.send_json(run_factory("queue", "submit", job_type, module))
        elif path == "/api/actions/queue-run-once":
            self.send_json(run_factory("queue", "run-once"))
        elif path == "/api/actions/verify":
            if not artifact_path:
                self.send_json({"error": "path is required for verify"}, 400)
                return
            self.send_json(run_factory("verify", "artifact", artifact_path))
        elif path == "/api/actions/publish":
            self.send_json(run_factory("marketplace", "publish", module, "--category", category, "--price", price))
        elif path == "/api/actions/invoice":
            self.send_json(run_factory("billing", "invoice", tenant))
        elif path == "/api/actions/generate":
            self.send_json(run_factory("generate", "api", name, "--language", language, "--tenant", tenant))
        # ── Qualification POST actions ─────────────────────────────────────
        elif path == "/api/actions/requalify":
            slug = _validate_arg(data.get("slug", ""), field="slug") if data.get("slug") else ""
            if not slug:
                self.send_json({"error": "slug is required"}, 400)
                return
            try:
                result = trigger_requalification(slug)
                self.send_json(result)
            except ValueError as exc:
                self.send_json({"error": str(exc)}, 404)
            except Exception as exc:
                self.send_json({"error": str(exc)}, 500)
        elif path == "/api/actions/publish-qualified":
            slug = _validate_arg(data.get("slug", ""), field="slug") if data.get("slug") else ""
            if not slug:
                self.send_json({"error": "slug is required"}, 400)
                return
            try:
                result = publish_qualified_artifact(slug)
                self.send_json(result)
            except ValueError as exc:
                self.send_json({"error": str(exc)}, 400)
            except Exception as exc:
                self.send_json({"error": str(exc)}, 500)
        else:
            self.send_json({"error": "not found"}, 404)


def main():
    run_factory("registry", "sync")
    host = os.getenv("GOVERNANCE_HOST", "0.0.0.0")
    port = int(os.getenv("GOVERNANCE_PORT", "8765"))
    server = ThreadingHTTPServer((host, port), Handler)
    # ── Phase 8: Graceful shutdown — drain in-flight requests on SIGTERM ──────
    try:
        from services.reliability.graceful_shutdown import install_shutdown_handler
        install_shutdown_handler(server, service_name="governance_api", db_path=DB_PATH)
    except ImportError:
        pass  # graceful degradation if reliability module not installed
    print(f"governance_api=http://{host}:{port}")
    server.serve_forever()


if __name__ == "__main__":
    main()

# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# =============================================================================
