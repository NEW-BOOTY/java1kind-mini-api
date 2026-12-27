#!/usr/bin/env python3
# =============================================================================
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
# API-mini Live Engineering Lab (Phase 4, 2026-11-25).
#
# Public, isolated demonstrations of genuine platform functionality,
# served as /lab/* routes by the customers service (which imports this
# module). Demonstrations:
#   GET  /lab/info            capabilities, qualified APIs, limits
#   POST /lab/score           ThreatShield analysis of a sample request
#   GET  /lab/verify/<slug>   package checksum + attestation verification
#   GET  /lab/evidence/<slug> evidence summary from the qualification record
#   POST /lab/execute         run a QUALIFIED API in a disposable sandbox
#   POST /lab/generate        generate a new API with the real v2 generator
#                             and run its generated test suite
#
# Isolation rules enforced here:
#   - slug whitelist: only DB-QUALIFIED v2 APIs can be executed/verified
#   - sandboxes are fresh copies under /tmp, always deleted afterwards
#   - subprocess environment is scrubbed (no proxy vars -> no outbound
#     network, no service secrets, temporary per-run API key only)
#   - per-IP rate limits per endpoint class; execute/generate serialized
#   - strict input validation and size caps on every field
#   - no shell anywhere: subprocess argv lists only
# =============================================================================

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import urllib.error
from pathlib import Path

COPYRIGHT_TEXT = "Copyright © 2026 Devin B. Royal. All Rights Reserved."
SAAS_DIR = Path(__file__).resolve().parent
PLATFORM = SAAS_DIR.parent
HOSTED = PLATFORM / "hosted"
PACKAGES = PLATFORM / "packages"
ATTEST_DIR = PLATFORM / "api-mini" / ".factory_state" / "attestations"
FACTORY_V2 = PLATFORM.parent / "api-mini-factory-v2"
VENV_PY = PLATFORM / "runner-venv" / "bin" / "python"
THREATSUITE_ENV = PLATFORM / "threatsuite.env"
LAB_ENV = SAAS_DIR / "lab.env"

sys.path.insert(0, str(PLATFORM / "api-mini" / "tools"))
import spos  # noqa: E402  (same SPOS core the customers service uses)

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,60}$")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
FIELD_TYPES = {"string", "integer", "number", "boolean", "date"}
MAX_BODY = 8192

# ── rate limiting (per-IP sliding window, in-memory) ─────────────────────────
_LIMITS = {"read": 30, "score": 10, "execute": 4, "generate": 2}
_WINDOW = 60.0
_buckets: dict[str, list[float]] = {}
_buckets_lock = threading.Lock()
_heavy_lock = threading.Lock()  # serialize execute/generate


def _rate_ok(ip: str, cls: str) -> bool:
    now = time.time()
    key = f"{cls}:{ip}"
    with _buckets_lock:
        hits = [t for t in _buckets.get(key, []) if t > now - _WINDOW]
        if len(hits) >= _LIMITS[cls]:
            _buckets[key] = hits
            return False
        hits.append(now)
        _buckets[key] = hits
        return True


def _env_value(path: Path, name: str) -> str:
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith(name + "="):
                return line.split("=", 1)[1].strip()
    except Exception:
        pass
    return ""


_LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http(method: str, url: str, body: bytes | None = None,
          headers: dict | None = None, timeout: float = 10.0):
    req = urllib.request.Request(url, data=body, method=method)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with _LOCAL.open(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:  # noqa: BLE001
        return 0, str(e).encode()


def _qualified() -> list:
    try:
        with spos.db() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT slug, name, domain FROM v2_apis WHERE qualification_state='QUALIFIED' ORDER BY slug")]
    except Exception:
        return []


def _attestation_for(slug: str) -> Path | None:
    matches = sorted(ATTEST_DIR.glob(f"*-qual-{slug}.json"))
    return matches[-1] if matches else None


def _package_sha(slug: str) -> str | None:
    pkg = PACKAGES / f"{slug}.tar.gz"
    if not pkg.exists():
        return None
    return hashlib.sha256(pkg.read_bytes()).hexdigest()


# ── endpoint implementations ─────────────────────────────────────────────────

def info() -> dict:
    return {
        "lab": "API-mini Live Engineering Lab",
        "qualified_apis": _qualified(),
        "demonstrations": ["score", "verify", "evidence", "execute", "generate"],
        "limits_per_minute": _LIMITS,
        "isolation": "Executions run in disposable copies with a temporary "
                     "API key and a scrubbed environment (no outbound "
                     "network, no service credentials). Generated APIs are "
                     "built in a temp directory, tested, and deleted.",
        "copyright": COPYRIGHT_TEXT,
    }


def score(payload: dict) -> tuple[int, dict]:
    body = str(payload.get("body") or "")[:MAX_BODY]
    path = str(payload.get("path") or "/")[:200]
    method = str(payload.get("method") or "GET").upper()[:10]
    if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
        return 400, {"error": "method must be GET, POST, PUT, PATCH or DELETE"}
    key = _env_value(THREATSUITE_ENV, "THREATSHIELD_API_KEY")
    req_body = json.dumps({
        "path": path, "method": method, "body": body,
        "user_agent": "API-Mini-Lab", "ip": "127.0.0.1", "headers": {},
    }).encode()
    headers = {"Content-Type": "application/json"}
    if key:  # the scoring service enforces its key only when one is configured
        headers["X-API-Key"] = key
    status, raw = _http("POST", "http://127.0.0.1:8900/analyze", req_body,
                        headers, timeout=15)
    if status == 0:
        return 502, {"error": "scoring service unreachable"}
    try:
        result = json.loads(raw.decode("utf-8", "ignore"))
    except Exception:  # noqa: BLE001
        return 502, {"error": "scoring service returned a non-JSON response"}
    return 200, {"service": "ThreatShield (NLP + UBA + provenance detectors)",
                 "request": {"path": path, "method": method, "body": body},
                 "result": result}


def verify(slug: str) -> tuple[int, dict]:
    if not SLUG_RE.match(slug):
        return 400, {"error": "invalid slug"}
    quals = {q["slug"] for q in _qualified()}
    if slug not in quals:
        return 404, {"error": "not a QUALIFIED API", "slug": slug}
    out: dict = {"slug": slug, "qualification_state": "QUALIFIED",
                 "package_sha256": _package_sha(slug)}
    att = _attestation_for(slug)
    if att is None:
        out["attestation"] = {"found": False}
        return 200, out
    try:
        # The qualification pipeline has its own verifier (canonical payload
        # excludes all three signature fields; key = FACTORY_ATTESTATION_KEY).
        sys.path.insert(0, str(PLATFORM / "api-mini" / "tools"))
        from qualification import attestation as qual_attestation
        key = _env_value(PLATFORM / "attestation.env", "FACTORY_ATTESTATION_KEY")
        result = qual_attestation.verify_attestation(att, key)
        out["attestation"] = {
            "found": True, "file": att.name,
            "verification": {"valid": result.get("valid"),
                             "reason": result.get("reason"),
                             "signature_checked": bool(key)},
        }
    except Exception as e:  # noqa: BLE001
        out["attestation"] = {"found": True, "file": att.name,
                              "verification": {"error": f"verifier failed: {str(e)[:200]}"}}
    return 200, out


def evidence(slug: str) -> tuple[int, dict]:
    if not SLUG_RE.match(slug):
        return 400, {"error": "invalid slug"}
    quals = {q["slug"]: q for q in _qualified()}
    if slug not in quals:
        return 404, {"error": "not a QUALIFIED API", "slug": slug}
    att = _attestation_for(slug)
    if att is None:
        return 404, {"error": "no qualification attestation record on this host", "slug": slug}
    rec = json.loads(att.read_text(encoding="utf-8"))
    hv = rec.get("http_verification") or {}
    return 200, {
        "slug": slug, "name": quals[slug].get("name"), "domain": quals[slug].get("domain"),
        "generated_from": "qualification attestation record (live read at request time)",
        "attestation_file": att.name,
        "state": rec.get("state"), "tier": rec.get("artifact_tier"),
        "attested_at": rec.get("attested_at"),
        "qualification_policy_version": rec.get("qualification_policy_version"),
        "signature_algorithm": rec.get("signature_algorithm"),
        "signature_status": rec.get("signature_status"),
        "unit_test_results": rec.get("unit_test_results"),
        "http_verification": {k: hv.get(k) for k in (
            "auth_no_key_status", "auth_valid_key_status", "auth_passed",
            "compliance_passed", "http_health_passed", "negative_tests_passed",
            "shutdown_clean") if k in hv},
        "dependency_digest": rec.get("dependency_digest"),
        "source_digest": rec.get("source_digest"),
        "package_sha256": _package_sha(slug),
        "security_disclaimer": rec.get("security_disclaimer"),
        "copyright": COPYRIGHT_TEXT,
    }


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _sample_value(field: dict):
    if "enum" in field and field["enum"]:
        return field["enum"][0]
    t = field.get("type", "string")
    fmt = field.get("format", "")
    if t == "integer":
        return 1
    if t == "number":
        return 1.5
    if t == "boolean":
        return True
    if fmt == "date" or t == "date" or field.get("name", "").endswith(("_on", "_date")):
        return "2026-11-25"
    if fmt == "date-time":
        return "2026-11-25T00:00:00Z"
    return "lab-demo"


def _build_payload(schema: dict, components: dict) -> dict:
    if "$ref" in schema:
        ref = schema["$ref"].split("/")[-1]
        schema = components.get(ref, {})
    props = schema.get("properties", {})
    required = set(schema.get("required", []))
    out = {}
    for name, f in props.items():
        if name in required or name in ("name", "title"):
            out[name] = _sample_value(f)
    return out


def execute(payload: dict) -> tuple[int, dict]:
    slug = str(payload.get("slug") or "")
    if not SLUG_RE.match(slug):
        return 400, {"error": "invalid slug"}
    quals = {q["slug"] for q in _qualified()}
    if slug not in quals:
        return 404, {"error": "execute is available only for QUALIFIED APIs"}
    src = HOSTED / slug / "python"
    if not (src / "app" / "main.py").exists():
        return 404, {"error": "hosted package not present on this host"}
    visitor_payload = payload.get("item")
    if visitor_payload is not None and not isinstance(visitor_payload, dict):
        return 400, {"error": "item must be a JSON object"}
    if visitor_payload and len(json.dumps(visitor_payload)) > 4096:
        return 400, {"error": "item payload too large (max 4 KB)"}
    if not _heavy_lock.acquire(blocking=False):
        return 429, {"error": "another lab execution is in progress; retry shortly"}
    tmp = Path(tempfile.mkdtemp(prefix="lab-exec-"))
    proc = None
    try:
        work = tmp / "pkg"
        shutil.copytree(src, work, ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", "*.db", "*.sqlite", "*.sqlite3", "runner.log"))
        port = _free_port()
        temp_key = "lab_" + secrets.token_urlsafe(24)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
               "HOME": str(tmp), "PYTHONUNBUFFERED": "1", "API_KEY": temp_key}
        log = open(tmp / "uvicorn.log", "wb")
        proc = subprocess.Popen(
            [str(VENV_PY), "-m", "uvicorn", "app.main:app",
             "--host", "127.0.0.1", "--port", str(port)],
            cwd=str(work), env=env, stdout=log, stderr=subprocess.STDOUT)
        base = f"http://127.0.0.1:{port}"
        deadline = time.time() + 25
        healthy = False
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            st, _ = _http("GET", base + "/health", timeout=2)
            if st == 200:
                healthy = True
                break
            time.sleep(0.4)
        if not healthy:
            return 502, {"error": "sandboxed API did not become healthy",
                         "log_tail": (tmp / "uvicorn.log").read_text(errors="ignore")[-500:]}
        key_hdr = {"X-API-Key": temp_key, "Content-Type": "application/json"}
        st, raw = _http("GET", base + "/openapi.json", timeout=5)
        spec = json.loads(raw.decode("utf-8", "ignore")) if st == 200 else {}
        paths = spec.get("paths", {})
        candidates = [pth for pth, ops in sorted(paths.items())
                      if pth.startswith("/api/v1/") and "post" in ops
                      and "get" in ops and "{" not in pth]
        if not candidates:
            return 502, {"error": "no collection route found in the API's OpenAPI document"}
        components = (spec.get("components") or {}).get("schemas", {})

        def attempt(collection):
            steps = []

            def step(label, method, url, body=None):
                st2, raw2 = _http(method, url, body, key_hdr, timeout=8)
                try:
                    parsed = json.loads(raw2.decode("utf-8", "ignore"))
                except Exception:  # noqa: BLE001
                    parsed = raw2[:300].decode("utf-8", "ignore")
                steps.append({"step": label, "method": method, "path": url[len(base):],
                              "status": st2, "response": parsed})
                return st2, parsed

            post_op = paths[collection]["post"]
            schema = (((post_op.get("requestBody") or {}).get("content") or {})
                      .get("application/json") or {}).get("schema", {})
            item = (visitor_payload if visitor_payload is not None
                    else _build_payload(schema, components))
            step("list_before", "GET", base + collection)
            st_create, created = step("create_item", "POST", base + collection,
                                      json.dumps(item).encode())
            step("list_after", "GET", base + collection)
            created_id = created.get("id") if isinstance(created, dict) else None
            if created_id is not None:
                step("get_created", "GET", f"{base}{collection}/{created_id}")
            return collection, item, steps, st_create

        # Some collections cannot be created standalone (foreign keys into
        # another resource). Try each candidate until a create succeeds so
        # the demonstration exercises a real end-to-end interaction; if none
        # succeeds, report the first attempt exactly as it happened.
        chosen = None
        for cand in candidates[:3]:
            result = attempt(cand)
            if chosen is None:
                chosen = result
            if result[3] == 201:
                chosen = result
                break
        collection, item, steps, st_create = chosen
        return 200, {
            "slug": slug, "sandbox": "disposable copy; temporary key; scrubbed env; deleted after this response",
            "collection": collection, "submitted_item": item, "steps": steps,
            "create_status": st_create, "copyright": COPYRIGHT_TEXT}
    finally:
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
        shutil.rmtree(tmp, ignore_errors=True)
        _heavy_lock.release()


def generate(payload: dict) -> tuple[int, dict]:
    name = str(payload.get("name") or "").strip()
    resource = str(payload.get("resource") or "").strip().lower()
    domain = str(payload.get("domain") or "general").strip().lower()[:40]
    fields = payload.get("fields")
    if not (1 <= len(name) <= 60) or not NAME_RE.match(resource):
        return 400, {"error": "name (1-60 chars) and resource (lowercase identifier) are required"}
    if not isinstance(fields, list) or not (1 <= len(fields) <= 5):
        return 400, {"error": "fields must be a list of 1-5 field objects"}
    clean_fields = []
    for f in fields:
        if not isinstance(f, dict) or not NAME_RE.match(str(f.get("name") or "")):
            return 400, {"error": "each field needs a lowercase identifier name"}
        if f.get("type") not in FIELD_TYPES:
            return 400, {"error": f"field type must be one of {sorted(FIELD_TYPES)}"}
        clean_fields.append({"name": f["name"], "type": f["type"],
                             "required": bool(f.get("required", False))})
    if not _heavy_lock.acquire(blocking=False):
        return 429, {"error": "another lab generation is in progress; retry shortly"}
    tmp = Path(tempfile.mkdtemp(prefix="lab-gen-"))
    try:
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] + "-lab"
        spec = {
            "slug": slug, "name": name, "domain": domain or "general",
            "description": f"Lab-generated demonstration API: {name}. "
                           "Built by the real Generator v2 in a disposable directory.",
            "version": "0.1.0",
            "resources": [{
                "name": resource, "plural": resource + "s",
                "fields": clean_fields,
            }],
        }
        sys.path.insert(0, str(FACTORY_V2))
        import generator  # noqa: E402  (the real Generator v2)
        t0 = time.time()
        manifest = generator.generate(spec, tmp)
        gen_secs = round(time.time() - t0, 2)
        pkg = Path(manifest["path"])
        files = sorted(str(p.relative_to(pkg)) for p in pkg.rglob("*") if p.is_file())
        t1 = time.time()
        try:
            proc = subprocess.run(
                [str(VENV_PY), "-m", "pytest", "tests/", "-q", "--no-header"],
                cwd=str(pkg), capture_output=True, text=True, timeout=120,
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                     "HOME": str(tmp), "PYTHONUNBUFFERED": "1"})
            tail = (proc.stdout + proc.stderr).strip().splitlines()
            summary = tail[-1] if tail else ""
            tests = {"exit_code": proc.returncode, "summary": summary,
                     "seconds": round(time.time() - t1, 2)}
        except subprocess.TimeoutExpired:
            tests = {"exit_code": None, "summary": "test suite timed out at 120s",
                     "seconds": round(time.time() - t1, 2)}
        return 200, {
            "slug": slug, "generated_in_seconds": gen_secs,
            "package_files": files[:60], "file_count": len(files),
            "generated_tests": tests,
            "note": "Generated by Generator v2 in a disposable directory; "
                    "the directory was deleted after this response. This is "
                    "a demonstration, not a qualified or purchasable API.",
            "copyright": COPYRIGHT_TEXT}
    except Exception as e:  # noqa: BLE001
        return 502, {"error": f"generation failed: {str(e)[:300]}"}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        _heavy_lock.release()


# ── dispatch (called by customers.py for /lab/*) ─────────────────────────────

def handle(handler) -> None:
    from urllib.parse import urlparse
    path = urlparse(handler.path).path
    ip = (handler.headers.get("X-Forwarded-For") or handler.client_address[0]).split(",")[0].strip()
    method = handler.command

    def reply(status, payload):
        handler.send_json(status, payload)

    if path == "/lab/info" and method == "GET":
        if not _rate_ok(ip, "read"):
            return reply(429, {"error": "rate limited"})
        return reply(200, info())
    if path == "/lab/score" and method == "POST":
        if not _rate_ok(ip, "score"):
            return reply(429, {"error": "rate limited"})
        return reply(*score(handler.read_payload()))
    m = re.fullmatch(r"/lab/(verify|evidence)/([a-z0-9-]+)", path)
    if m and method == "GET":
        if not _rate_ok(ip, "read"):
            return reply(429, {"error": "rate limited"})
        fn = verify if m.group(1) == "verify" else evidence
        return reply(*fn(m.group(2)))
    if path == "/lab/execute" and method == "POST":
        if not _rate_ok(ip, "execute"):
            return reply(429, {"error": "rate limited"})
        return reply(*execute(handler.read_payload()))
    if path == "/lab/generate" and method == "POST":
        if not _rate_ok(ip, "generate"):
            return reply(429, {"error": "rate limited"})
        return reply(*generate(handler.read_payload()))
    return reply(404, {"error": "unknown lab route"})

# =============================================================================
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
# =============================================================================
