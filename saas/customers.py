#!/usr/bin/env python3
# =============================================================================
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
# API-mini customer accounts service (SaaS Phase 1): registration, login,
# sessions, fac_ API-key lifecycle and per-tenant usage — built on the real
# SPOS schema/key machinery in tools/spos.py (same factory.db the gateway
# and governance API use). Stdlib only, matching the codebase pattern.
# =============================================================================

from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import re
import secrets
import subprocess
import sys
import tarfile
import time
import urllib.request
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

COPYRIGHT_TEXT = "Copyright © 2026 Devin B. Royal. All Rights Reserved."
API_MINI_ROOT = Path(__file__).resolve().parents[1] / "api-mini"
PLATFORM_ROOT = Path(__file__).resolve().parents[1]
HOSTED_DIR = PLATFORM_ROOT / "hosted"
PACKAGES_DIR = PLATFORM_ROOT / "packages"
sys.path.insert(0, str(API_MINI_ROOT / "tools"))
import spos  # noqa: E402  (real SPOS core: init_db, create_tenant, create_api_key, db)

HOST = os.getenv("CUSTOMERS_HOST", "127.0.0.1")
PORT = int(os.getenv("CUSTOMERS_PORT", "8090"))
SESSION_COOKIE = "apimini_session"
SESSION_TTL_SECONDS = 7 * 24 * 3600
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")
SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,180}$")
PUBLIC_HOST = os.getenv("CUSTOMERS_PUBLIC_HOST", "https://api-mini-customers.java1kind.xyz")
DOWNLOAD_TTL_SECONDS = 15 * 60  # signed download links live at most 15 minutes
WEBHOOK_TOLERANCE_SECONDS = 300

# ── Per-API pricing (approved by Devin 2026-11-24) ───────────────────────────
# $49 one-time per API download + $29/mo hosted per API, scoped ONLY to
# QUALIFIED distinct (v2) APIs in the v2_apis registry. Legacy scaffold
# catalog entries are NOT per-API purchasable. Two generic live Stripe
# products carry the prices; the per-API slug travels in checkout metadata.
# Config lives in saas/pricing.json (product/price IDs are not secrets).
PRICING_PATH = Path(__file__).resolve().parent / "pricing.json"


def load_pricing() -> dict:
    try:
        return json.loads(PRICING_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


PRICING = load_pricing()

# All live Stripe API calls from this service go through the
# custom.stripe-java1kind connector helper (authd surrogate exchange) — the
# live secret never appears in this process's env, argv, files or logs.
# This mirrors sentinel/billing.py and the FIND MY MONEY billing design.
# Resolved from this file's location, not $HOME — the service runs as root,
# whose home is not the workspace owner’s.
STRIPE_HELPER = PLATFORM_ROOT.parent / "custom-connectors/custom.stripe-java1kind/bin/stripe_api.py"


def _helper_env() -> dict:
    """Environment for the Stripe helper subprocess. systemd services do
    not inherit the egress-proxy variables agent shells carry, and direct
    sockets fail on this host — fall back to /etc/environment's proxy
    settings (the FMM ensure-helpers lesson, 2026-11-20)."""
    env = dict(os.environ)
    if not (env.get("HTTPS_PROXY") or env.get("https_proxy")):
        try:
            for line in Path("/etc/environment").read_text(encoding="utf-8").splitlines():
                if "=" in line and not line.strip().startswith("#"):
                    k, v = line.split("=", 1)
                    env.setdefault(k.strip(), v.strip().strip('"'))
        except Exception:
            pass
    return env


def stripe_api(method: str, path: str, **params) -> dict:
    """Call the live Stripe API via the connector helper. Refuses any
    response that is not livemode (this service is live-only, per Devin's
    2026-11-24 authorization of per-API pricing on the live account)."""
    cmd = ["python3", str(STRIPE_HELPER), method.upper(), path] + [f"{k}={v}" for k, v in params.items()]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, env=_helper_env())
    if proc.returncode != 0:
        raise RuntimeError(f"stripe helper failed: {(proc.stderr or proc.stdout)[:300]}")
    data = json.loads(proc.stdout)
    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError(f"stripe error: {str(data['error'])[:300]}")
    if isinstance(data, dict) and "livemode" in data and data["livemode"] is not True:
        raise RuntimeError("refused: Stripe returned a non-livemode object")
    return data


def qualified_apis() -> list:
    """The QUALIFIED distinct (v2) APIs — the only per-API purchasable slugs."""
    try:
        with spos.db() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT slug, name, domain FROM v2_apis WHERE qualification_state='QUALIFIED' ORDER BY slug")]
    except Exception:
        return []


def is_qualified(slug: str) -> bool:
    try:
        with spos.db() as conn:
            row = conn.execute(
                "SELECT slug FROM v2_apis WHERE slug=? AND qualification_state='QUALIFIED'", (slug,)).fetchone()
        return row is not None
    except Exception:
        return False

# No STRIPE_SECRET_KEY is held by this service: outbound Stripe calls go
# through the connector helper (see stripe_api above). Only the webhook
# signing secret is held locally, for inbound signature verification.
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")


def _signing_secret() -> str:
    secret = os.getenv("CUSTOMERS_SIGNING_SECRET", "") or STRIPE_WEBHOOK_SECRET
    if secret:
        return secret
    path = PLATFORM_ROOT / "saas" / ".signing_secret"
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    value = secrets.token_urlsafe(48)
    path.write_text(value, encoding="utf-8")
    os.chmod(path, 0o600)
    return value


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ── Public platform status (Phase 2, 2026-11-25) ─────────────────────────────
# Sanitized, read-only status for the public website's live metrics.
# Exposes ONLY: per-service up/down booleans, aggregate counts derivable
# from the live database/catalog, the on-record test-evidence citation,
# and a check timestamp. No hostnames, ports, tenant data, or internals.
_TEST_EVIDENCE = {
    "total": 622, "passed": 619, "skipped": 3,
    "source": "FINAL_PRODUCTION_QUALIFICATION v1.5.0",
    "date": "2026-10-28",
}
_CATALOG_PATH = Path(__file__).resolve().parents[2] / "api-mini-portal" / "site" / "catalog.json"
_PROBE_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _probe(url: str, timeout: float = 3.0) -> bool:
    try:
        with _PROBE_OPENER.open(url, timeout=timeout) as resp:
            return 200 <= resp.status < 500
    except urllib.error.HTTPError as e:
        return e.code < 500
    except Exception:
        return False


def platform_status() -> dict:
    services = {
        "accounts": True,  # this service is answering
        "gateway": _probe("http://127.0.0.1:8788/health"),
        "governance": _probe("http://127.0.0.1:8765/health"),
        "hosted_runner": _probe("http://127.0.0.1:8091/health"),
        "threatshield_scoring": _probe("http://127.0.0.1:8900/health"),
    }
    core_up = services["gateway"] and services["governance"] and services["accounts"]
    catalog_entries = None
    try:
        with open(_CATALOG_PATH, encoding="utf-8") as fh:
            catalog_entries = len(json.load(fh).get("entries", []))
    except Exception:
        catalog_entries = None
    return {
        "status": "operational" if core_up else "degraded",
        "checked_at": utc_now(),
        "services": services,
        "services_live": sum(1 for v in services.values() if v),
        "services_total": len(services),
        "metrics": {
            "qualified_apis": len(qualified_apis()),
            "catalog_entries": catalog_entries,
            "tests": _TEST_EVIDENCE,
        },
        "evidence_version": "FINAL_PRODUCTION_QUALIFICATION v1.5.0",
        "copyright": COPYRIGHT_TEXT,
    }


def init_sessions() -> None:
    spos.init_db()
    with spos.db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS customer_sessions (
              token_hash TEXT PRIMARY KEY,
              user_id TEXT NOT NULL,
              tenant_id TEXT NOT NULL,
              created_at TEXT NOT NULL,
              expires_at TEXT NOT NULL
            )
            """
        )
        # ── Phase 2+3 (additive): entitlements + Stripe event idempotency ──
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS entitlements (
              id TEXT PRIMARY KEY,
              tenant_id TEXT NOT NULL,
              slug TEXT NOT NULL,
              kind TEXT NOT NULL CHECK (kind IN ('download','hosting')),
              source TEXT NOT NULL DEFAULT 'manual',
              granted_at TEXT NOT NULL,
              expires_at TEXT,
              UNIQUE (tenant_id, slug, kind, source)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS stripe_events (
              event_id TEXT PRIMARY KEY,
              type TEXT NOT NULL,
              payload_hash TEXT NOT NULL,
              processed_at TEXT NOT NULL
            )
            """
        )
        # Additive: hosting entitlements granted from a Stripe subscription
        # carry the subscription id so a later cancellation can revoke them.
        ent_cols = [r[1] for r in conn.execute("PRAGMA table_info(entitlements)")]
        if "stripe_subscription_id" not in ent_cols:
            conn.execute("ALTER TABLE entitlements ADD COLUMN stripe_subscription_id TEXT")


# ── Entitlements (Phase 2+3) ──────────────────────────────────────────────────
def grant_entitlement(tenant_id: str, slug: str, kind: str, source: str = "manual", expires_at: str | None = None,
                      stripe_subscription_id: str | None = None) -> bool:
    """Insert an entitlement; returns True when newly granted."""
    ent_id = hashlib.sha256(f"ent|{tenant_id}|{slug}|{kind}|{source}".encode()).hexdigest()[:24]
    with spos.db() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO entitlements(id, tenant_id, slug, kind, source, granted_at, expires_at, stripe_subscription_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (ent_id, tenant_id, slug, kind, source, utc_now(), expires_at, stripe_subscription_id),
        )
        return cur.rowcount > 0


def revoke_entitlement(tenant_id: str, slug: str, kind: str) -> bool:
    with spos.db() as conn:
        cur = conn.execute("DELETE FROM entitlements WHERE tenant_id=? AND slug=? AND kind=?", (tenant_id, slug, kind))
        return cur.rowcount > 0


def has_entitlement(tenant_id: str, slug: str, kind: str) -> bool:
    with spos.db() as conn:
        row = conn.execute(
            "SELECT id FROM entitlements WHERE tenant_id=? AND slug=? AND kind=? AND (expires_at IS NULL OR expires_at > ?)",
            (tenant_id, slug, kind, utc_now()),
        ).fetchone()
    return row is not None


def list_entitlements(tenant_id: str) -> list:
    with spos.db() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT slug, kind, source, granted_at, expires_at, stripe_subscription_id FROM entitlements WHERE tenant_id=? ORDER BY granted_at DESC",
            (tenant_id,))]


# ── Download packages (Phase 2) ───────────────────────────────────────────────
def package_path_for(slug: str) -> Path:
    return PACKAGES_DIR / f"{slug}.tar.gz"


def _bundle_filter(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
    """Bundle contents filter: source + evidence only. Runtime artifacts of
    a hosted instance (live SQLite state, runner logs, caches) are never
    shipped in a customer package."""
    name = info.name
    if "__pycache__" in name or ".pytest_cache" in name:
        return None
    if name.endswith("runner.log") or name.endswith("data.db"):
        return None
    return info


def build_package(slug: str) -> Path | None:
    """Build (or reuse) the customer tar.gz for a fetched package and record
    it in product_packages with its SHA-256 checksum. Returns None when the
    package source has not been fetched to this host."""
    archive = package_path_for(slug)
    src = HOSTED_DIR / slug
    if archive.exists():
        return archive
    if not src.exists():
        return None
    PACKAGES_DIR.mkdir(parents=True, exist_ok=True)
    tmp = archive.with_suffix(".tmp")
    with tarfile.open(tmp, "w:gz") as tar:
        tar.add(src, arcname=slug, filter=_bundle_filter)
    tmp.rename(archive)
    checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
    pkg_id = hashlib.sha256(f"{slug}|product|{checksum}".encode()).hexdigest()[:24]
    with spos.db() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO product_packages(id, module, path, checksum, demo_url, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (pkg_id, slug, str(archive), checksum, "", utc_now()),
        )
    return archive


def package_checksum(slug: str) -> str | None:
    with spos.db() as conn:
        row = conn.execute("SELECT checksum FROM product_packages WHERE module=? ORDER BY created_at DESC LIMIT 1", (slug,)).fetchone()
    return row["checksum"] if row else None


# ── Signed download tokens (≤15 min, single purpose) ─────────────────────────
def make_download_token(tenant_id: str, slug: str) -> str:
    exp = int(time.time()) + DOWNLOAD_TTL_SECONDS
    payload = f"{tenant_id}|{slug}|{exp}"
    sig = hmac.new(_signing_secret().encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def check_download_token(token: str, tenant_id: str, slug: str) -> bool:
    try:
        exp_s, sig = token.split(".", 1)
        exp = int(exp_s)
    except Exception:
        return False
    if exp < int(time.time()):
        return False
    payload = f"{tenant_id}|{slug}|{exp}"
    expected = hmac.new(_signing_secret().encode(), payload.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)


# ── Stripe: webhook verification + live per-API checkout ─────────────────────
def verify_stripe_signature(raw_body: bytes, header: str, secret: str) -> bool:
    """stripe_lifecycle-style verification: HMAC-SHA256 over '<t>.<body>',
    300-second timestamp tolerance."""
    if not header or not secret:
        return False
    parts = dict(p.split("=", 1) for p in header.split(",") if "=" in p)
    timestamp, signature = parts.get("t", ""), parts.get("v1", "")
    if not timestamp or not signature:
        return False
    try:
        if abs(int(time.time()) - int(timestamp)) > WEBHOOK_TOLERANCE_SECONDS:
            return False
    except ValueError:
        return False
    signed = f"{timestamp}.".encode() + raw_body
    expected = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def create_checkout_session(tenant_id: str, slug: str, kind: str) -> dict:
    """Create a live Stripe Checkout session for a per-API purchase.

    Pricing approved by Devin 2026-11-24: $49 one-time (download) /
    $29/mo (hosting), scoped ONLY to QUALIFIED distinct (v2) APIs — any
    other slug (legacy scaffold, unknown) is rejected as not_qualified.
    Two generic live products carry the prices (saas/pricing.json); the
    slug/kind/tenant travel in session metadata, and for subscriptions
    also in subscription metadata so cancellation events can revoke.
    Stripe is called via the connector helper (see stripe_api) — no
    secret key is held by this service.
    """
    if not is_qualified(slug):
        return {"error": "not_qualified",
                "detail": f"{slug} is not a QUALIFIED distinct API; per-API purchase is available only for QUALIFIED APIs"}
    price_id = ((PRICING.get(kind) or {}).get("price")) or ""
    if not price_id:
        return {"error": "pricing_not_configured", "detail": f"no approved price configured for kind={kind}"}
    # Customer-visible display text naming the specific API being bought
    # (added 2026-11-24): the two Stripe products are generic, so without
    # this the checkout page showed only "JAVA1KIND Factory API". These
    # are display/description fields ONLY — price, price ID and all
    # metadata keys (which the webhook depends on) are unchanged.
    api_name = slug
    try:
        for q in qualified_apis():
            if q.get("slug") == slug:
                api_name = q.get("name") or slug
                break
    except Exception:
        pass
    kind_label = "Download" if kind == "download" else "Hosting"
    display_label = f"JAVA1KIND Factory API — {kind_label} — {api_name} ({slug})"
    params = {
        "mode": "payment" if kind == "download" else "subscription",
        "line_items[0][price]": price_id,
        "line_items[0][quantity]": "1",
        "success_url": "https://api-mini.java1kind.xyz/thank-you/",
        "cancel_url": "https://api-mini.java1kind.xyz/app/?checkout=cancelled",
        "client_reference_id": tenant_id,
        "metadata[tenant_id]": tenant_id,
        "metadata[slug]": slug,
        "metadata[kind]": kind,
        "custom_text[submit][message]": f"You are purchasing: {display_label}.",
    }
    if kind == "download":
        params["payment_intent_data[description]"] = display_label
    if kind == "hosting":
        params["subscription_data[description]"] = display_label
        params["subscription_data[metadata][tenant_id]"] = tenant_id
        params["subscription_data[metadata][slug]"] = slug
        params["subscription_data[metadata][kind]"] = kind
    try:
        session = stripe_api("POST", "/v1/checkout/sessions", **params)
    except Exception as exc:
        return {"error": "stripe_error", "detail": str(exc)[:300]}
    return {"id": session.get("id"), "url": session.get("url")}


# ── Passwords: scrypt with per-user salt ─────────────────────────────────────
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1, dklen=32)
        return hmac.compare_digest(digest.hex(), digest_hex)
    except Exception:
        return False


# ── Sessions ──────────────────────────────────────────────────────────────────
def create_session(user_id: str, tenant_id: str) -> str:
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    expires = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + SESSION_TTL_SECONDS))
    with spos.db() as conn:
        conn.execute(
            "INSERT INTO customer_sessions(token_hash, user_id, tenant_id, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
            (token_hash, user_id, tenant_id, utc_now(), expires),
        )
    return token


def session_user(token: str):
    if not token:
        return None
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with spos.db() as conn:
        row = conn.execute(
            "SELECT s.tenant_id AS tenant_id, u.id AS user_id, u.email AS email, u.role AS role "
            "FROM customer_sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash = ? AND s.expires_at > ?",
            (token_hash, utc_now()),
        ).fetchone()
    return dict(row) if row else None


def drop_session(token: str) -> None:
    if not token:
        return
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with spos.db() as conn:
        conn.execute("DELETE FROM customer_sessions WHERE token_hash = ?", (token_hash,))


# ── Pages ─────────────────────────────────────────────────────────────────────
CSS = """
:root{--bg:#05070f;--surface:#0d1120;--accent:#6378ff;--cyan:#00e5ff;--green:#00e096;--red:#ff4f7b;--ink:#e8eaf6;--muted:#7b8abf;--border:rgba(99,120,255,.18);--radius:14px}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font-family:Inter,system-ui,Segoe UI,Arial,sans-serif}
.wrap{max-width:880px;margin:0 auto;padding:32px 20px 64px}
.brand{font-weight:800;letter-spacing:.06em;color:var(--ink)} .brand span{color:var(--cyan)}
.card{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:22px;margin:18px 0}
h1{font-size:26px;margin:8px 0 4px} h2{font-size:17px;margin:0 0 12px;color:var(--cyan)}
p,td,th{font-size:14px;line-height:1.55} .muted{color:var(--muted)}
a{color:var(--cyan)} table{width:100%;border-collapse:collapse} th,td{border-bottom:1px solid var(--border);padding:8px 6px;text-align:left;vertical-align:top}
input[type=email],input[type=password],input[type=text]{width:100%;padding:10px 12px;border-radius:10px;border:1px solid var(--border);background:#080b18;color:var(--ink);margin:6px 0 12px}
button,.btn{background:var(--accent);color:#fff;border:0;border-radius:10px;padding:10px 16px;font-weight:600;cursor:pointer;text-decoration:none;display:inline-block}
button.danger{background:transparent;border:1px solid var(--red);color:var(--red);padding:5px 10px}
button.ghost{background:transparent;border:1px solid var(--border);color:var(--ink);padding:5px 10px}
code{background:#080b18;border:1px solid var(--border);border-radius:8px;padding:2px 7px;word-break:break-all}
.keybox{background:#07130d;border:1px solid var(--green);border-radius:10px;padding:14px;margin-top:12px;display:none}
.err{background:#1c0a12;border:1px solid var(--red);border-radius:10px;padding:12px;margin:12px 0}
.tag{font-size:11px;border:1px solid var(--border);border-radius:99px;padding:2px 8px;color:var(--muted)}
.tag.live{color:var(--green);border-color:var(--green)} .tag.revoked{color:var(--red);border-color:var(--red)}
footer{color:var(--muted);font-size:12px;margin-top:36px}
"""


def page(title: str, body: str) -> bytes:
    doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)} — API-mini · JAVA1KIND™</title><style>{CSS}</style></head>
<body><div class="wrap"><div class="brand">JAVA1KIND™ <span>API-mini</span></div>{body}
<footer>{COPYRIGHT_TEXT}</footer></div></body></html>"""
    return doc.encode("utf-8")


def auth_page(kind: str, error: str = "") -> bytes:
    is_reg = kind == "register"
    err = f'<div class="err">{html.escape(error)}</div>' if error else ""
    body = f"""
<h1>{'Create your account' if is_reg else 'Sign in'}</h1>
<p class="muted">{'Register to get a real API key instantly and call the production gateway.' if is_reg else 'Access your dashboard, API keys and usage.'}</p>
{err}
<div class="card"><form method="post" action="/auth/{kind}">
<label>Email<br><input type="email" name="email" required autocomplete="email"></label>
<label>Password<br><input type="password" name="password" required minlength="10" autocomplete="{'new-password' if is_reg else 'current-password'}"></label>
<button type="submit">{'Register' if is_reg else 'Sign in'}</button></form>
<p class="muted">{'Already registered?' if is_reg else 'New customer?'} <a href="/auth/{'login' if is_reg else 'register'}">{'Sign in' if is_reg else 'Create an account'}</a> · <a href="/marketplace/">Browse the API catalog</a></p></div>"""
    return page("Register" if is_reg else "Sign in", body)


def dashboard_page(user: dict, keys: list, usage: list, entitlements: list | None = None, qualified: list | None = None) -> bytes:
    key_rows = "".join(
        f"<tr><td>{html.escape(k['name'])}</td><td><code>{html.escape(k['id'][:12])}…</code></td>"
        f"<td>{html.escape(k['scopes'])}</td><td>{html.escape(k['created_at'])}</td>"
        f"<td>{'<span class=\"tag revoked\">revoked</span>' if k['revoked_at'] else '<span class=\"tag live\">active</span>'}</td>"
        f"<td>{'' if k['revoked_at'] else f'<button class=\"danger\" onclick=\"revokeKey(\'{k['id']}\')\">Revoke</button>'}</td></tr>"
        for k in keys
    ) or '<tr><td colspan="6" class="muted">No keys yet — create your first key below.</td></tr>'
    usage_rows = "".join(
        f"<tr><td>{html.escape(u['created_at'])}</td><td>{html.escape(u['subject'])}</td><td>{u['units']:g}</td>"
        f"<td class=\"muted\">{html.escape(u['metadata'])[:120]}</td></tr>"
        for u in usage
    ) or '<tr><td colspan="4" class="muted">No gateway calls yet. Create a key, then call <code>https://api-mini.java1kind.xyz/api/status</code> with it.</td></tr>'
    ent_rows = "".join(
        f"<tr><td><code>{html.escape(e['slug'])}</code></td><td>{html.escape(e['kind'])}</td><td>{html.escape(e['source'])}</td>"
        f"<td>{html.escape(e['granted_at'])}</td><td>"
        + (f'<a class="btn" style="padding:5px 10px" href="/app/download/{html.escape(e["slug"])}">Download package</a>' if e["kind"] == "download" else
           f'<code>https://api-mini.java1kind.xyz/apis/{html.escape(e["slug"])}/…</code>')
        + "</td></tr>"
        for e in (entitlements or [])
    ) or '<tr><td colspan="5" class="muted">No APIs yet. The QUALIFIED distinct APIs below can be purchased per API — download or hosted.</td></tr>'
    owned = {(e["slug"], e["kind"]) for e in (entitlements or [])}
    dl_label = (PRICING.get("download") or {}).get("label", "$49 one-time")
    host_label = (PRICING.get("hosting") or {}).get("label", "$29/mo")
    qual_rows = "".join(
        f"<tr><td><code>{html.escape(q['slug'])}</code></td><td>{html.escape(q['name'])}</td><td class=\"muted\">{html.escape(q['domain'])}</td>"
        f"<td>{'<span class=\"tag live\">owned</span>' if (q['slug'], 'download') in owned else f'<button class=\"ghost\" onclick=\"buyApi(\'{q['slug']}\',\'download\')\">Buy — {html.escape(dl_label)}</button>'}</td>"
        f"<td>{'<span class=\"tag live\">owned</span>' if (q['slug'], 'hosting') in owned else f'<button class=\"ghost\" onclick=\"buyApi(\'{q['slug']}\',\'hosting\')\">Subscribe — {html.escape(host_label)}</button>'}</td></tr>"
        for q in (qualified or [])
    ) or '<tr><td colspan="5" class="muted">No QUALIFIED APIs are currently listed.</td></tr>'
    body = f"""
<h1>Dashboard</h1>
<p class="muted">Signed in as <strong>{html.escape(user['email'])}</strong> · tenant <code>{html.escape(user['tenant_id'])}</code>
· <a href="/marketplace/">API catalog</a> · <a href="/pricing/">Pricing</a> · <a href="#" onclick="logout(event)">Sign out</a></p>

<div class="card"><h2>Create an API key</h2>
<p class="muted">Keys are issued instantly as <code>fac_…</code> keys. The raw key is shown <strong>exactly once</strong> — copy it now. Only its SHA-256 hash is stored.</p>
<form onsubmit="createKey(event)"><input type="text" id="keyname" placeholder="Key name (e.g. production)" maxlength="80" required>
<button type="submit" id="createbtn">Create key</button></form>
<div class="err" id="keyerror" style="display:none"></div>
<div class="keybox" id="keybox"><p style="margin:0 0 8px;color:var(--green)"><strong>Your new API key — shown once:</strong></p>
<code id="rawkey"></code><p><button class="ghost" onclick="testKey()">Test this key against the live gateway</button>
<span id="testresult" class="muted"></span></p></div></div>

<div class="card"><h2>Your API keys</h2><table><thead><tr><th>Name</th><th>Key ID</th><th>Scopes</th><th>Created</th><th>Status</th><th></th></tr></thead><tbody id="keys-body">{key_rows}</tbody></table></div>

<div class="card"><h2>My APIs (entitlements)</h2><table><tr><th>API</th><th>Kind</th><th>Source</th><th>Granted</th><th>Action</th></tr>{ent_rows}</table>
<p class="muted">Downloads are delivered as checksummed <code>.tar.gz</code> packages through signed links that expire after 15 minutes. Hosted APIs run on demand behind the gateway — call them with your <code>fac_</code> key at <code>/apis/&lt;slug&gt;/…</code>.</p></div>

<div class="card"><h2>QUALIFIED distinct APIs — purchase per API</h2>
<p class="muted">These are the platform's spec-built, test-verified, QUALIFIED APIs — the only APIs sold per API. Download: <strong>{html.escape(dl_label)}</strong> per API (yours to run anywhere). Hosted: <strong>{html.escape(host_label)}</strong> per API (runs behind the gateway, metered to your usage above; cancel any time — access ends when the subscription ends). The legacy catalog's scaffold entries are not sold per API; they are covered by the Diagnostic / PoC platform offers. Checkout is handled by Stripe on the live JAVA1KIND™ account.</p>
<table><tr><th>API</th><th>Name</th><th>Domain</th><th>Download</th><th>Hosted</th></tr>{qual_rows}</table>
<div class="err" id="buyerror" style="display:none"></div></div>

<div class="card"><h2>Usage (metered gateway calls)</h2><table><thead><tr><th>Time (UTC)</th><th>Call</th><th>Units</th><th>Detail</th></tr></thead><tbody id="usage-body">{usage_rows}</tbody></table></div>

<div class="card"><h2>Call the API</h2>
<p class="muted">Send your key as <code>X-API-Key</code> to any gateway route, e.g.<br>
<code>curl -H "X-API-Key: fac_…" https://api-mini.java1kind.xyz/api/status</code><br>
The gateway validates the key, resolves your tenant from it, proxies to the platform API and meters the call here.</p></div>

<script>
function escHtml(s){{return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');}}
async function refreshKeys(){{try{{
  const r=await fetch('/api/keys'); if(!r.ok) return;
  const d=await r.json(); const tb=document.getElementById('keys-body'); if(!tb) return;
  if(!d.keys||!d.keys.length){{tb.innerHTML='<tr><td colspan="6" class="muted">No keys yet — create your first key below.</td></tr>'; return;}}
  tb.innerHTML=d.keys.map(function(k){{
    var status=k.revoked_at?'<span class="tag revoked">revoked</span>':'<span class="tag live">active</span>';
    var btn=k.revoked_at?'':'<button class="danger" onclick="revokeKey(\\''+k.id+'\\')">Revoke</button>';
    return '<tr><td>'+escHtml(k.name)+'</td><td><code>'+escHtml(String(k.id).slice(0,12))+'…</code></td><td>'+escHtml(k.scopes)+'</td><td>'+escHtml(k.created_at)+'</td><td>'+status+'</td><td>'+btn+'</td></tr>';
  }}).join('');
}}catch(e){{/* keep the server-rendered table */}}}}
async function refreshUsage(){{try{{
  const r=await fetch('/api/usage'); if(!r.ok) return;
  const d=await r.json(); const tb=document.getElementById('usage-body'); if(!tb) return;
  if(!d.usage||!d.usage.length){{tb.innerHTML='<tr><td colspan="4" class="muted">No gateway calls yet. Create a key, then call the gateway with it.</td></tr>'; return;}}
  tb.innerHTML=d.usage.map(function(u){{
    return '<tr><td>'+escHtml(u.created_at)+'</td><td>'+escHtml(u.subject)+'</td><td>'+escHtml(String(u.units))+'</td><td class="muted">'+escHtml(String(u.metadata||'').slice(0,120))+'</td></tr>';
  }}).join('');
}}catch(e){{/* keep the server-rendered table */}}}}
async function createKey(e){{e.preventDefault();
  const btn=document.getElementById('createbtn'); const err=document.getElementById('keyerror');
  err.style.display='none'; btn.disabled=true; btn.textContent='Creating…';
  try{{
    const r=await fetch('/api/keys',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{name:document.getElementById('keyname').value}})}});
    const d=await r.json();
    if(!r.ok||!d.api_key){{throw new Error(d.detail||d.error||('HTTP '+r.status));}}
    document.getElementById('rawkey').textContent=d.api_key;
    document.getElementById('testresult').textContent='';
    const box=document.getElementById('keybox'); box.style.display='block';
    if(box.scrollIntoView) box.scrollIntoView({{behavior:'smooth',block:'center'}});
    refreshKeys();
  }}catch(ex){{
    err.textContent='Key creation failed: '+ex.message+' If a new row appears in the table below, the key was created but its one-time value was lost — revoke it and create a fresh one.';
    err.style.display='block'; refreshKeys();
  }}finally{{btn.disabled=false; btn.textContent='Create key';}}}}
async function revokeKey(id){{if(!confirm('Revoke this key? Calls with it will be rejected immediately.'))return;
  const r=await fetch('/api/keys/'+id,{{method:'DELETE'}}); if(r.ok){{refreshKeys();}} else alert('revoke failed');}}
async function testKey(){{const k=document.getElementById('rawkey').textContent; const el=document.getElementById('testresult');
  el.textContent=' calling…'; try{{const r=await fetch('/api/status',{{headers:{{'X-API-Key':k}}}}); const d=await r.json();
  el.textContent=' gateway answered HTTP '+r.status+' — tenant resolved, call metered (see Usage below).'; refreshUsage();}}catch(err){{el.textContent=' call failed: '+err;}}}}
async function logout(e){{e.preventDefault(); await fetch('/auth/logout',{{method:'POST'}}); location.href='/auth/login';}}
async function buyApi(slug,kind){{const err=document.getElementById('buyerror'); err.style.display='none';
  try{{
    const r=await fetch('/api/checkout',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{slug:slug,kind:kind}})}});
    const d=await r.json();
    if(!r.ok||!d.url){{throw new Error(d.detail||d.error||('HTTP '+r.status));}}
    location.href=d.url;
  }}catch(ex){{
    err.textContent='Checkout could not be started: '+ex.message+' — no charge was made. If this persists, contact Java1kind@programmer.net.';
    err.style.display='block'; if(err.scrollIntoView) err.scrollIntoView({{behavior:'smooth',block:'center'}});
  }}}}
</script>"""
    return page("Dashboard", body)


# ── HTTP handler ──────────────────────────────────────────────────────────────
class Handler(BaseHTTPRequestHandler):
    server_version = "SPOSCustomers/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # plumbing ------------------------------------------------------------
    def send_bytes(self, status: int, data: bytes, ctype: str, extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, status: int, payload: dict, extra: dict | None = None):
        self.send_bytes(status, json.dumps(payload, sort_keys=True).encode(), "application/json", extra)

    def read_payload(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b""
        ctype = self.headers.get("Content-Type", "")
        if "application/json" in ctype:
            try:
                return json.loads(raw.decode("utf-8") or "{}")
            except json.JSONDecodeError:
                return {}
        return {k: v[0] for k, v in parse_qs(raw.decode("utf-8", "ignore")).items()}

    def wants_json(self) -> bool:
        return "application/json" in self.headers.get("Content-Type", "") or "application/json" in self.headers.get("Accept", "")

    def token(self) -> str:
        header = self.headers.get("X-Session-Token", "")
        if header:
            return header
        for part in self.headers.get("Cookie", "").split(";"):
            part = part.strip()
            if part.startswith(SESSION_COOKIE + "="):
                return part.split("=", 1)[1]
        return ""

    def current_user(self):
        return session_user(self.token())

    def cookie_header(self, token: str) -> dict:
        return {"Set-Cookie": f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age={SESSION_TTL_SECONDS}"}

    # routes ---------------------------------------------------------------
    def do_GET(self):
        path = urlparse(self.path).path
        if path.startswith("/lab/"):
            from lab import handle as _lab_handle
            return _lab_handle(self)
        if path == "/health":
            self.send_json(200, {"status": "ok", "service": "customers", "copyright": COPYRIGHT_TEXT})
        elif path == "/api/platform-status":
            self.send_json(200, platform_status(), {"Cache-Control": "public, max-age=30"})
        elif path == "/auth/register":
            self.send_bytes(200, auth_page("register"), "text/html; charset=utf-8")
        elif path == "/auth/login":
            self.send_bytes(200, auth_page("login"), "text/html; charset=utf-8")
        elif path in {"/app", "/app/", "/app/dashboard"}:
            user = self.current_user()
            if not user:
                self.send_bytes(302, b"", "text/html", {"Location": "/auth/login"})
                return
            with spos.db() as conn:
                keys = [dict(r) for r in conn.execute(
                    "SELECT id, name, scopes, created_at, revoked_at FROM api_keys WHERE tenant_id=? ORDER BY created_at DESC", (user["tenant_id"],))]
                usage = [dict(r) for r in conn.execute(
                    "SELECT created_at, subject, units, metadata FROM usage_events WHERE tenant_id=? ORDER BY created_at DESC LIMIT 100", (user["tenant_id"],))]
            self.send_bytes(200, dashboard_page(user, keys, usage, list_entitlements(user["tenant_id"]), qualified_apis()), "text/html; charset=utf-8")
        elif path == "/api/entitlements":
            user = self.current_user()
            if not user:
                return self.send_json(401, {"error": "unauthorized"})
            self.send_json(200, {"entitlements": list_entitlements(user["tenant_id"])})
        elif path.startswith("/app/download/"):
            # Session-bound step 1: verify login + entitlement, then hand out
            # a signed, expiring URL on this service's own public hostname
            # (the site proxy is text-based, so the binary streams from here).
            slug = path[len("/app/download/"):]
            user = self.current_user()
            if not user:
                self.send_bytes(302, b"", "text/html", {"Location": "/auth/login"})
                return
            if not SLUG_RE.match(slug):
                return self.send_json(400, {"error": "invalid slug"})
            if not has_entitlement(user["tenant_id"], slug, "download"):
                return self.send_json(403, {"error": "no download entitlement for this API"})
            if build_package(slug) is None:
                return self.send_json(404, {"error": "package not available on this host yet"})
            token = make_download_token(user["tenant_id"], slug)
            self.send_bytes(302, b"", "text/html",
                            {"Location": f"{PUBLIC_HOST}/dl/{slug}?t={token}&tenant={user['tenant_id']}"})
        elif path.startswith("/dl/"):
            # Step 2: signed URL — no session needed, the HMAC token (bound to
            # tenant + slug, ≤15 min) is the credential. Streams the package.
            slug = path[len("/dl/"):]
            params = parse_qs(urlparse(self.path).query)
            token = (params.get("t") or [""])[0]
            tenant = (params.get("tenant") or [""])[0]
            if not SLUG_RE.match(slug) or not tenant or not check_download_token(token, tenant, slug):
                return self.send_json(403, {"error": "invalid or expired download link"})
            if not has_entitlement(tenant, slug, "download"):
                return self.send_json(403, {"error": "entitlement no longer active"})
            archive = build_package(slug)
            if archive is None:
                return self.send_json(404, {"error": "package not available on this host yet"})
            data = archive.read_bytes()
            checksum = hashlib.sha256(data).hexdigest()
            with spos.db() as conn:
                conn.execute(
                    "INSERT INTO usage_events(id, tenant_id, subject, units, metadata, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (hashlib.sha256(f"dl|{tenant}|{slug}|{utc_now()}|{secrets.token_hex(4)}".encode()).hexdigest()[:24],
                     tenant, f"DOWNLOAD {slug}", 1.0,
                     json.dumps({"sha256": checksum, "bytes": len(data)}, sort_keys=True), utc_now()))
            spos.audit("package-download", tenant, {"slug": slug, "sha256": checksum}, actor="customers-service")
            self.send_bytes(200, data, "application/gzip",
                            {"Content-Disposition": f'attachment; filename="{slug}.tar.gz"',
                             "X-Package-SHA256": checksum})
        elif path == "/api/keys":
            user = self.current_user()
            if not user:
                return self.send_json(401, {"error": "unauthorized"})
            with spos.db() as conn:
                keys = [dict(r) for r in conn.execute(
                    "SELECT id, name, scopes, created_at, revoked_at FROM api_keys WHERE tenant_id=? ORDER BY created_at DESC", (user["tenant_id"],))]
            self.send_json(200, {"keys": keys})
        elif path == "/api/usage":
            user = self.current_user()
            if not user:
                return self.send_json(401, {"error": "unauthorized"})
            with spos.db() as conn:
                usage = [dict(r) for r in conn.execute(
                    "SELECT id, subject, units, metadata, created_at FROM usage_events WHERE tenant_id=? ORDER BY created_at DESC LIMIT 200", (user["tenant_id"],))]
            self.send_json(200, {"usage": usage})
        else:
            self.send_json(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        if path.startswith("/lab/"):
            from lab import handle as _lab_handle
            return _lab_handle(self)
        if path in {"/auth/register", "/auth/login"}:
            data = self.read_payload()
            email = (data.get("email") or "").strip().lower()
            password = data.get("password") or ""
            kind = "register" if path.endswith("register") else "login"
            if not EMAIL_RE.match(email) or len(password) < 10:
                if self.wants_json():
                    return self.send_json(400, {"error": "valid email and a password of at least 10 characters are required"})
                return self.send_bytes(400, auth_page(kind, "Valid email and a password of at least 10 characters are required."), "text/html; charset=utf-8")
            if kind == "register":
                with spos.db() as conn:
                    existing = conn.execute("SELECT id FROM users WHERE lower(email)=?", (email,)).fetchone()
                if existing:
                    if self.wants_json():
                        return self.send_json(409, {"error": "email already registered"})
                    return self.send_bytes(409, auth_page(kind, "That email is already registered — sign in instead."), "text/html; charset=utf-8")
                tenant = spos.create_tenant(email, "starter")["tenant"]
                user_id = "usr_" + hashlib.sha256(f"{email}|{utc_now()}|{secrets.token_hex(4)}".encode()).hexdigest()[:20]
                with spos.db() as conn:
                    conn.execute(
                        "INSERT INTO users(id, tenant_id, email, role, password_hash, created_at) VALUES (?, ?, ?, 'owner', ?, ?)",
                        (user_id, tenant, email, hash_password(password), utc_now()),
                    )
                spos.audit("customer-register", tenant, {"email": email}, actor="customers-service")
                token = create_session(user_id, tenant)
                if self.wants_json():
                    return self.send_json(201, {"ok": True, "tenant": tenant, "email": email}, self.cookie_header(token))
                return self.send_bytes(302, b"", "text/html", {**self.cookie_header(token), "Location": "/app/"})
            # login
            with spos.db() as conn:
                row = conn.execute("SELECT * FROM users WHERE lower(email)=?", (email,)).fetchone()
            if not row or not row["password_hash"] or not verify_password(password, row["password_hash"]):
                if self.wants_json():
                    return self.send_json(401, {"error": "invalid email or password"})
                return self.send_bytes(401, auth_page(kind, "Invalid email or password."), "text/html; charset=utf-8")
            token = create_session(row["id"], row["tenant_id"])
            if self.wants_json():
                return self.send_json(200, {"ok": True, "tenant": row["tenant_id"], "email": email}, self.cookie_header(token))
            return self.send_bytes(302, b"", "text/html", {**self.cookie_header(token), "Location": "/app/"})
        elif path == "/auth/logout":
            drop_session(self.token())
            self.send_json(200, {"ok": True}, {"Set-Cookie": f"{SESSION_COOKIE}=; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=0"})
        elif path == "/webhooks/stripe":
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length else b""
            if not STRIPE_WEBHOOK_SECRET:
                return self.send_json(503, {"error": "webhook_not_configured"})
            if not verify_stripe_signature(raw, self.headers.get("Stripe-Signature", ""), STRIPE_WEBHOOK_SECRET):
                return self.send_json(400, {"error": "invalid signature"})
            try:
                event = json.loads(raw.decode("utf-8"))
            except Exception:
                return self.send_json(400, {"error": "invalid payload"})
            event_id = event.get("id", "")
            event_type = event.get("type", "")
            payload_hash = hashlib.sha256(raw).hexdigest()
            with spos.db() as conn:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO stripe_events(event_id, type, payload_hash, processed_at) VALUES (?, ?, ?, ?)",
                    (event_id, event_type, payload_hash, utc_now()))
                duplicate = cur.rowcount == 0
            if duplicate:
                return self.send_json(200, {"received": True, "duplicate": True})
            granted = []
            obj = (event.get("data") or {}).get("object") or {}
            meta = obj.get("metadata") or {}
            tenant_id, slug, kind = meta.get("tenant_id", ""), meta.get("slug", ""), meta.get("kind", "")
            if event_type == "checkout.session.completed" and tenant_id and SLUG_RE.match(slug or "x") and slug and kind in ("download", "hosting"):
                sub_id = obj.get("subscription") if kind == "hosting" else None
                if grant_entitlement(tenant_id, slug, kind, source="stripe", stripe_subscription_id=sub_id):
                    granted.append({"slug": slug, "kind": kind})
                spos.audit("stripe-entitlement-grant", tenant_id, {"slug": slug, "kind": kind, "event": event_id, "subscription": sub_id}, actor="customers-service")
            elif event_type in ("customer.subscription.deleted", "charge.refunded") and tenant_id and slug and kind in ("download", "hosting"):
                revoke_entitlement(tenant_id, slug, kind)
                spos.audit("stripe-entitlement-revoke", tenant_id, {"slug": slug, "kind": kind, "event": event_id}, actor="customers-service")
            self.send_json(200, {"received": True, "granted": granted})
        elif path == "/api/checkout":
            user = self.current_user()
            if not user:
                return self.send_json(401, {"error": "unauthorized"})
            data = self.read_payload()
            slug = (data.get("slug") or "").strip()
            kind = (data.get("kind") or "").strip()
            if not SLUG_RE.match(slug) or kind not in ("download", "hosting"):
                return self.send_json(400, {"error": "slug and kind (download|hosting) are required"})
            result = create_checkout_session(user["tenant_id"], slug, kind)
            if "error" in result:
                status = 402 if result["error"] == "pricing_not_configured" else 403 if result["error"] == "not_qualified" else 503
                return self.send_json(status, result)
            self.send_json(200, result)
        elif path == "/api/keys":
            user = self.current_user()
            if not user:
                return self.send_json(401, {"error": "unauthorized"})
            data = self.read_payload()
            name = (data.get("name") or "default").strip()[:80] or "default"
            result = spos.create_api_key(user["tenant_id"], name)
            self.send_json(201, {"key_id": result["key_id"], "api_key": result["api_key"], "store_once": True,
                                 "note": "This raw key is shown exactly once. Only its SHA-256 hash is stored."})
        else:
            self.send_json(404, {"error": "not found"})

    def do_DELETE(self):
        path = urlparse(self.path).path
        match = re.fullmatch(r"/api/keys/([A-Za-z0-9_-]+)", path)
        if not match:
            return self.send_json(404, {"error": "not found"})
        user = self.current_user()
        if not user:
            return self.send_json(401, {"error": "unauthorized"})
        with spos.db() as conn:
            cur = conn.execute(
                "UPDATE api_keys SET revoked_at=? WHERE id=? AND tenant_id=? AND revoked_at IS NULL",
                (utc_now(), match.group(1), user["tenant_id"]),
            )
            changed = cur.rowcount
        if not changed:
            return self.send_json(404, {"error": "key not found or already revoked"})
        spos.audit("apikey-revoke", user["tenant_id"], {"key_id": match.group(1)}, actor="customers-service")
        self.send_json(200, {"ok": True, "key_id": match.group(1), "revoked": True})


def main() -> int:
    init_sessions()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"customers=http://{HOST}:{PORT}")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# =============================================================================
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
# =============================================================================
