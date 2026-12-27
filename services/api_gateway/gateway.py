#!/usr/bin/env python3
# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# Zero-trust API gateway for the Software Production Operating System.
# =============================================================================
# VM PATCH — SaaS Phase 1 (2026-11-24), VM copy only; drive original is
# untouched and preserved beside this file as gateway.py.orig.
# Changes vs original:
#   1. Customer API-key auth: in addition to the bootstrap key, a presented
#      key is SHA-256 hashed and looked up in api_keys (factory.db). Missing
#      or revoked keys are rejected (401). For customer keys the tenant is
#      resolved FROM THE KEY ROW — the X-Tenant-ID header is ignored.
#   2. Metering: each proxied customer-key call writes one usage_events row.
#   3. Upstream translation: for customer-key calls the gateway forwards the
#      internal bootstrap key upstream (the governance API's own auth) plus
#      X-Gateway-Tenant with the resolved tenant.
#   4. sqlite busy_timeout on gateway connections (shared factory.db).
#   5. SaaS Phase 2 fix (2026-11-24): customer fac_ keys are rejected (403)
#      on /api/actions/* — factory actions are operator-level and only the
#      bootstrap (operator) key may reach them. Previously a customer key
#      was translated to the bootstrap key upstream for every path, which
#      would have let any registered customer execute factory actions.
#   6. SaaS Phase 2 fix (2026-11-24): upstream proxy timeout raised from
#      30s to GATEWAY_UPSTREAM_TIMEOUT (default 1800s) so long-running
#      factory actions proxied for the operator are not cut off at 30s.
# WAF blocking, rate limiting and ThreatShield behaviour are unchanged.
# =============================================================================

from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import os
import re
import sqlite3
import sys
import time
import urllib.request
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

COPYRIGHT_TEXT = "Copyright © Devin B. Royal. All Rights Reserved."
ROOT = Path(__file__).resolve().parents[2]

# ── Phase 2: Global exception handler (additive) ─────────────────────────────
try:
    _rel = ROOT / "services" / "reliability"
    if str(_rel.parent) not in sys.path:
        sys.path.insert(0, str(_rel.parent))
    from services.reliability.exception_handler import ReliableHandlerMixin as _ReliableHandlerMixin
except ImportError:
    class _ReliableHandlerMixin:  # type: ignore[no-redef]
        """Graceful degradation if reliability module is unavailable."""
# VM REFACTOR (2026-11-24, VM copy only): factory.db access goes through
# the shared dbal data-access layer (tools/dbal.py) — SQLite by default,
# PostgreSQL when FACTORY_DB_BACKEND=postgres. See POSTGRES-CUTOVER-PLAN.md.
sys.path.insert(0, str(ROOT / "tools"))
import dbal  # noqa: E402

DB_PATH = ROOT / ".factory_state" / "factory.db"
POLICY_PATH = ROOT / ".factory_state" / "gateway" / "zero-trust-default.json"
UPSTREAM_HOST = os.getenv("GATEWAY_UPSTREAM_HOST", "127.0.0.1")
UPSTREAM_PORT = int(os.getenv("GATEWAY_UPSTREAM_PORT", "8765"))
GATEWAY_HOST = os.getenv("GATEWAY_HOST", "0.0.0.0")
GATEWAY_PORT = int(os.getenv("GATEWAY_PORT", "8787"))
_raw_key = os.getenv("GATEWAY_BOOTSTRAP_KEY", os.getenv("GOVERNANCE_API_KEY", ""))
if not _raw_key:
    # SECURITY: refuse to start without an explicit key.
    # 'dev-governance-key' has been removed as a fallback.
    # Set GATEWAY_BOOTSTRAP_KEY or GOVERNANCE_API_KEY environment variable.
    print(
        "FATAL: GATEWAY_BOOTSTRAP_KEY (or GOVERNANCE_API_KEY) environment variable not set. "
        "The gateway cannot start without an authentication key. "
        "Generate one with: openssl rand -base64 32",
        file=sys.stderr,
    )
    sys.exit(1)
BOOTSTRAP_KEY = _raw_key
# ── ThreatShield integration ──────────────────────────────────────────────────
# Set THREATSHIELD_URL to the threatsuite FastAPI service (default :8900).
# Set THREATSHIELD_ENABLED=false to disable without code changes.
THREATSHIELD_URL = os.getenv("THREATSHIELD_URL", "http://127.0.0.1:8900")
_ts_enabled_raw = os.getenv("THREATSHIELD_ENABLED", "true").lower()
THREATSHIELD_ENABLED = _ts_enabled_raw not in {"false", "0", "no", "off"}
# Minimum threat score (0–1) above which the request is blocked.
THREATSHIELD_BLOCK_THRESHOLD = float(os.getenv("THREATSHIELD_BLOCK_THRESHOLD", "0.85"))
RATE_BUCKETS: dict[str, list[float]] = {}
BLOCK_PATTERNS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"(\bunion\b.*\bselect\b|\bor\b\s+1=1)",
        r"<script|javascript:",
        r"\.\./|\.\.\\",
        r"file://|gopher://|dict://",
        r"etc/passwd|cmd=|powershell|/bin/sh",
    )
]


def conn():
    connection = dbal.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=5000")
    return connection


def customer_key_lookup(provided_hash: str):
    """SaaS Phase 1: resolve a customer fac_ key by its SHA-256 hash.

    Returns the api_keys row, or None when the key is unknown or revoked.
    """
    try:
        with conn() as db:
            row = db.execute(
                "SELECT id, tenant_id, revoked_at FROM api_keys WHERE key_hash = ?",
                (provided_hash,),
            ).fetchone()
    except Exception:
        return None
    if row is None or row["revoked_at"]:
        return None
    return row


def record_usage(tenant: str, key_id: str, method: str, path: str, status: int) -> None:
    """SaaS Phase 1: meter one proxied customer-key call in usage_events."""
    created_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    event_id = hashlib.sha256(
        f"usage|{tenant}|{key_id}|{path}|{created_at}|{time.time_ns()}".encode()
    ).hexdigest()[:24]
    metadata = json.dumps(
        {"key_id": key_id, "method": method, "path": path, "status": status},
        sort_keys=True,
    )
    try:
        with conn() as db:
            db.execute(
                "INSERT OR IGNORE INTO usage_events(id, tenant_id, subject, units, metadata, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (event_id, tenant, f"{method} {path}", 1.0, metadata, created_at),
            )
    except Exception:
        pass  # metering must never break the proxied call


def audit(action: str, target: str, metadata: dict) -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    created_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    event_id = hashlib.sha256(f"{action}|{target}|{created_at}|gateway".encode()).hexdigest()[:24]
    payload = json.dumps({"id": event_id, "actor": "api-gateway", "action": action, "target": target, "metadata": metadata, "created_at": created_at}, sort_keys=True, separators=(",", ":"))
    with conn() as db:
        db.execute(
            "INSERT OR IGNORE INTO audit_logs(id, actor, action, target, metadata, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (event_id, "api-gateway", action, target, json.dumps(metadata, sort_keys=True), created_at),
        )
        previous = db.execute("SELECT event_hash FROM audit_chain ORDER BY sequence DESC LIMIT 1").fetchone()
        previous_hash = previous["event_hash"] if previous else "GENESIS"
        event_hash = hashlib.sha256(f"{previous_hash}|{payload}".encode()).hexdigest()
        db.execute(
            "INSERT INTO audit_chain(event_id, previous_hash, event_hash, payload, created_at) VALUES (?, ?, ?, ?, ?)",
            (event_id, previous_hash, event_hash, payload, created_at),
        )


def hash_value(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def threatshield_score(path: str, method: str, body: bytes, headers: dict) -> float:
    """Call ThreatShield and return a threat score 0–1.

    Returns 0.0 (safe) on any connectivity error so the gateway degrades
    gracefully when the ThreatShield service is offline.
    """
    if not THREATSHIELD_ENABLED:
        return 0.0
    payload = json.dumps({
        "module": "threatsuite.models.nlp.phish_classifier",
        "params": {
            "path": path,
            "method": method,
            "body": body[:2048].decode("utf-8", errors="ignore"),
            "user_agent": headers.get("user-agent", ""),
        },
    }).encode("utf-8")
    try:
        req = urllib.request.Request(
            f"{THREATSHIELD_URL}/run",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=0.5) as resp:
            result = json.loads(resp.read())
        # ThreatShield /run returns {"success": true, "result": {...}}
        # Try to extract a numeric threat score from the result dict.
        inner = result.get("result") or {}
        if isinstance(inner, dict):
            score = float(inner.get("threat_score", inner.get("score", 0.0)))
        else:
            score = 0.0
        return max(0.0, min(1.0, score))
    except Exception:
        # Degrade gracefully — never block traffic because ThreatShield is down.
        return 0.0


def blocked_payload(path: str, body: bytes) -> str:
    text = path + "\n" + body[:8192].decode("utf-8", errors="ignore")
    for pattern in BLOCK_PATTERNS:
        if pattern.search(text):
            return pattern.pattern
    return ""


def allow_request(handler: BaseHTTPRequestHandler, body: bytes) -> tuple[bool, int, str]:
    if handler.path == "/health":
        return True, 200, "ok"
    pattern = blocked_payload(handler.path, body)
    if pattern:
        audit("gateway-block", handler.path, {"tenant": handler.headers.get("X-Tenant-ID", "platform"), "reason": "waf", "pattern": pattern})
        return False, 403, "Forbidden"
    provided = handler.headers.get("Authorization", "").replace("Bearer ", "", 1) or handler.headers.get("X-API-Key", "")
    if not provided:
        return False, 401, "Unauthorized"
    # SaaS Phase 1: bootstrap key (operator) OR customer fac_ key (api_keys).
    tenant = handler.headers.get("X-Tenant-ID", "platform")
    key_id = ""
    if hmac.compare_digest(hash_value(provided), hash_value(BOOTSTRAP_KEY)):
        auth_kind = "bootstrap"
    else:
        row = customer_key_lookup(hash_value(provided))
        if row is None:
            return False, 401, "Unauthorized"
        auth_kind = "customer"
        tenant = row["tenant_id"]  # tenant comes from the key, never a header
        key_id = row["id"]
    handler._auth_kind = auth_kind
    handler._tenant = tenant
    handler._key_id = key_id
    # SaaS Phase 2: factory actions are operator-only. A customer key must
    # never reach /api/actions/* — upstream it would be translated to the
    # bootstrap key and governance would execute the action.
    if auth_kind == "customer" and urlparse(handler.path).path.startswith("/api/actions/"):
        audit("gateway-block", handler.path, {"tenant": tenant, "reason": "operator-action", "key_id": key_id})
        return False, 403, "Forbidden"
    client = f"{tenant}:{handler.client_address[0]}"
    now = time.time()
    bucket = [item for item in RATE_BUCKETS.get(client, []) if item > now - 60]
    if len(bucket) >= 120:
        return False, 429, "Rate limited"
    bucket.append(now)
    RATE_BUCKETS[client] = bucket
    if handler.command in {"POST", "PUT", "PATCH"} and body:
        content_type = handler.headers.get("Content-Type", "")
        if "application/json" in content_type:
            try:
                json.loads(body.decode("utf-8"))
            except json.JSONDecodeError:
                return False, 400, "Invalid request"
    # ── ThreatShield scoring ──────────────────────────────────────────────────
    headers_dict = {k.lower(): v for k, v in handler.headers.items()}
    ts_score = threatshield_score(handler.path, handler.command, body, headers_dict)
    if ts_score >= THREATSHIELD_BLOCK_THRESHOLD:
        audit("gateway-block", handler.path, {
            "tenant": tenant,
            "reason": "threatshield",
            "threat_score": ts_score,
        })
        return False, 403, "Forbidden"
    return True, 200, "ok"


# =============================================================================
# VM PATCH — SaaS Phase 2 (2026-11-24), appended block; all Phase 1 behaviour
# above is preserved. Hosted execution routing:
#   GET/POST /apis/<slug>/* with a valid CUSTOMER fac_ key + a 'hosting'
#   entitlement for <slug> (entitlements table in factory.db) is proxied to
#   the on-demand runner (127.0.0.1:8091), which starts the entitled API's
#   own FastAPI scaffold on an internal port. The scaffold validates
#   X-API-Key itself; because it holds exactly one env key, the gateway
#   translates the (already validated) customer key to the per-instance key
#   the runner issued for that scaffold — the same translation pattern
#   Phase 1 uses for the governance upstream. No entitlement -> 403,
#   unknown slug -> 404 (from the runner), non-Python package -> 422.
# =============================================================================
RUNNER_HOST = os.getenv("RUNNER_HOST", "127.0.0.1")
RUNNER_PORT = int(os.getenv("RUNNER_PORT", "8091"))


def hosting_entitlement(tenant: str, slug: str) -> bool:
    try:
        with conn() as db:
            row = db.execute(
                "SELECT id FROM entitlements WHERE tenant_id = ? AND slug = ? AND kind = 'hosting' "
                "AND (expires_at IS NULL OR expires_at > ?)",
                (tenant, slug, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())),
            ).fetchone()
    except Exception:
        return False
    return row is not None


def runner_ensure(slug: str) -> tuple[int, dict]:
    payload = json.dumps({"slug": slug}).encode()
    conn_r = http.client.HTTPConnection(RUNNER_HOST, RUNNER_PORT, timeout=40)
    try:
        conn_r.request("POST", "/ensure", body=payload, headers={"Content-Type": "application/json"})
        resp = conn_r.getresponse()
        data = json.loads(resp.read() or b"{}")
        return resp.status, data
    except Exception as exc:
        return 502, {"error": f"runner unreachable: {exc}"}
    finally:
        conn_r.close()


def runner_touch(slug: str) -> None:
    try:
        conn_r = http.client.HTTPConnection(RUNNER_HOST, RUNNER_PORT, timeout=5)
        conn_r.request("POST", "/touch", body=json.dumps({"slug": slug}).encode(),
                       headers={"Content-Type": "application/json"})
        conn_r.getresponse().read()
        conn_r.close()
    except Exception:
        pass


class Gateway(_ReliableHandlerMixin, BaseHTTPRequestHandler):
    server_version = "SPOSZeroTrustGateway/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def send_masked(self, status: int, message: str) -> None:
        payload = json.dumps({"error": message, "copyright": COPYRIGHT_TEXT}).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(payload)

    def send_json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def proxy(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length else b""
        ok, status, message = allow_request(self, body)
        if not ok:
            self.send_masked(status, message)
            return
        if self.path == "/health":
            # ── Phase 6: Deep health check — verify upstream reachability ─────
            upstream_ok = False
            upstream_error = ""
            import http.client as _hc
            try:
                _up = _hc.HTTPConnection(UPSTREAM_HOST, UPSTREAM_PORT, timeout=3)
                _up.request("GET", "/health")
                _resp = _up.getresponse()
                upstream_ok = _resp.status < 500
                _resp.read()
                _up.close()
            except Exception as exc:
                upstream_error = str(exc)[:200]
            self.send_json(200 if upstream_ok else 503, {
                "status": "ok" if upstream_ok else "degraded",
                "service": "api_gateway",
                "gateway": "zero-trust",
                "upstream": f"http://{UPSTREAM_HOST}:{UPSTREAM_PORT}",
                "upstream_reachable": upstream_ok,
                "upstream_error": upstream_error if not upstream_ok else None,
                "copyright": COPYRIGHT_TEXT,
            })
            return
        parsed = urlparse(self.path)
        if parsed.path.startswith("/apis/"):
            self.proxy_hosted(body, parsed)
            return
        headers = {key: value for key, value in self.headers.items() if key.lower() not in {"host", "content-length", "connection"}}
        headers.setdefault("X-Gateway-Enforced", "zero-trust")
        if getattr(self, "_auth_kind", "") == "customer":
            # SaaS Phase 1: translate the customer key to the internal service
            # key for the upstream's own auth; carry the resolved tenant.
            # Drop every case-variant of the credential headers first: proxies
            # (cloudflared) re-case header names ("X-Api-Key"), which would
            # otherwise leave the customer's key as a duplicate first header
            # that the upstream reads instead of the translated one.
            headers = {k: v for k, v in headers.items() if k.lower() not in {"x-api-key", "authorization"}}
            headers["X-API-Key"] = BOOTSTRAP_KEY
            headers["Authorization"] = f"Bearer {BOOTSTRAP_KEY}"
            headers["X-Tenant-ID"] = self._tenant
            headers["X-Gateway-Tenant"] = self._tenant
        upstream = http.client.HTTPConnection(UPSTREAM_HOST, UPSTREAM_PORT, timeout=int(os.getenv("GATEWAY_UPSTREAM_TIMEOUT", "1800")))
        try:
            upstream.request(self.command, parsed.path + (("?" + parsed.query) if parsed.query else ""), body=body, headers=headers)
            response = upstream.getresponse()
            data = response.read()
        except Exception:
            audit("gateway-error", self.path, {"method": self.command})
            self.send_masked(502, "Internal Error")
            return
        self.send_response(response.status)
        for key, value in response.getheaders():
            if key.lower() not in {"transfer-encoding", "connection", "server"}:
                self.send_header(key, value)
        self.send_header("X-Gateway-Enforced", "zero-trust")
        self.end_headers()
        self.wfile.write(data)
        audit("gateway-proxy", self.path, {"method": self.command, "status": response.status, "tenant": getattr(self, "_tenant", self.headers.get("X-Tenant-ID", "platform"))})
        if getattr(self, "_auth_kind", "") == "customer":
            record_usage(self._tenant, self._key_id, self.command, parsed.path, response.status)

    def proxy_hosted(self, body: bytes, parsed) -> None:
        """SaaS Phase 2: /apis/<slug>/* -> the tenant's entitled hosted API."""
        rest = parsed.path[len("/apis/"):]
        slug, _, tail = rest.partition("/")
        target_path = "/" + tail if tail else "/"
        if getattr(self, "_auth_kind", "") != "customer":
            self.send_masked(403, "Forbidden")
            return
        tenant = self._tenant
        if not hosting_entitlement(tenant, slug):
            audit("gateway-block", self.path, {"tenant": tenant, "reason": "no-hosting-entitlement", "slug": slug})
            self.send_masked(403, "Forbidden")
            return
        status, info = runner_ensure(slug)
        if status != 200:
            self.send_json(status, {"error": info.get("error", "runner error"), "slug": slug, "copyright": COPYRIGHT_TEXT})
            return
        headers = {k: v for k, v in self.headers.items()
                   if k.lower() not in {"host", "content-length", "connection", "x-api-key", "authorization"}}
        headers["X-API-Key"] = info["instance_key"]
        headers["X-Tenant-ID"] = tenant
        headers["X-Gateway-Tenant"] = tenant
        upstream = http.client.HTTPConnection("127.0.0.1", int(info["port"]), timeout=30)
        try:
            upstream.request(self.command, target_path + (("?" + parsed.query) if parsed.query else ""), body=body, headers=headers)
            response = upstream.getresponse()
            data = response.read()
        except Exception:
            audit("gateway-error", self.path, {"method": self.command, "slug": slug})
            self.send_masked(502, "Internal Error")
            return
        self.send_response(response.status)
        for key, value in response.getheaders():
            if key.lower() not in {"transfer-encoding", "connection", "server"}:
                self.send_header(key, value)
        self.send_header("X-Gateway-Enforced", "zero-trust")
        self.end_headers()
        self.wfile.write(data)
        runner_touch(slug)
        audit("gateway-hosted", self.path, {"method": self.command, "status": response.status, "tenant": tenant, "slug": slug})
        record_usage(tenant, self._key_id, self.command, parsed.path, response.status)

    def do_GET(self): self.proxy()
    def do_POST(self): self.proxy()
    def do_PUT(self): self.proxy()
    def do_PATCH(self): self.proxy()
    def do_DELETE(self): self.proxy()


def main() -> int:
    POLICY_PATH.parent.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((GATEWAY_HOST, GATEWAY_PORT), Gateway)
    # ── Phase 8: Graceful shutdown — drain in-flight requests on SIGTERM ──────
    try:
        import sys as _sys
        _reliability = ROOT / "services" / "reliability"
        if str(_reliability.parent) not in _sys.path:
            _sys.path.insert(0, str(_reliability.parent))
        from services.reliability.graceful_shutdown import install_shutdown_handler
        install_shutdown_handler(server, service_name="api_gateway", db_path=DB_PATH)
    except ImportError:
        pass
    print(f"api_gateway=http://{GATEWAY_HOST}:{GATEWAY_PORT} upstream=http://{UPSTREAM_HOST}:{UPSTREAM_PORT}")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# =============================================================================
