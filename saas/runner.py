#!/usr/bin/env python3
# =============================================================================
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
# API-mini hosted-execution runner (SaaS Phase 2): on-demand, single-instance
# hosting of entitled Python catalog API scaffolds. Starts a package's
# FastAPI app (app/main.py) on an allocated internal port with a per-instance
# API key, health-checks it, and idle-stops it. Java packages are
# download-only on this VM (no JDK) and are refused here.
# Stdlib only; the scaffolds themselves run in the shared runner venv.
# =============================================================================

from __future__ import annotations

import hashlib
import http.client
import json
import os
import secrets
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

COPYRIGHT_TEXT = "Copyright © 2026 Devin B. Royal. All Rights Reserved."
PLATFORM = Path(__file__).resolve().parents[1]
HOSTED = PLATFORM / "hosted"
CATALOG = PLATFORM.parent / "api-mini-portal" / "site" / "catalog.json"
VENV_PY = PLATFORM / "runner-venv/bin/python"
HOST = os.getenv("RUNNER_HOST", "127.0.0.1")
PORT = int(os.getenv("RUNNER_PORT", "8091"))
PORT_BASE = int(os.getenv("RUNNER_PORT_BASE", "18100"))
PORT_COUNT = int(os.getenv("RUNNER_PORT_COUNT", "40"))
IDLE_TIMEOUT = int(os.getenv("RUNNER_IDLE_SECONDS", "90"))
SLUG_RE = __import__("re").compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,180}$")

_lock = threading.Lock()
_instances: dict[str, dict] = {}  # slug -> {port, key, proc, last_used, started_at}


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def catalog_entry(slug: str):
    try:
        data = json.loads(CATALOG.read_text(encoding="utf-8"))
    except Exception:
        return None
    for folder, source in data.get("entries", []):
        if folder == slug:
            return {"folder": folder, "source": source}
    # Generator-v2 registry (additive): spec-built distinct APIs registered
    # in v2-apis.json alongside the platform dir; the legacy catalog.json is
    # never modified for v2.
    try:
        v2 = json.loads((PLATFORM / "v2-apis.json").read_text(encoding="utf-8"))
        if slug in v2:
            return {"folder": slug, "source": "v2"}
    except Exception:
        pass
    return None


def package_info(slug: str):
    """Language + local package dir for a fetched package, else None."""
    manifest_path = HOSTED / slug / "manifest.json"
    if not manifest_path.exists():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    pkg = HOSTED / slug / "python"
    if manifest.get("language") == "python" and (pkg / "app/main.py").exists():
        return {"language": "python", "dir": pkg}
    return {"language": manifest.get("language", "unknown"), "dir": pkg}


def health_ok(port: int, timeout: float = 2.0) -> bool:
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        conn.request("GET", "/health")
        resp = conn.getresponse()
        resp.read()
        conn.close()
        return resp.status == 200
    except Exception:
        return False


def alloc_port() -> int:
    used = {inst["port"] for inst in _instances.values()}
    for port in range(PORT_BASE, PORT_BASE + PORT_COUNT):
        if port not in used:
            return port
    raise RuntimeError("no free runner ports")


def stop_instance(slug: str, reason: str) -> bool:
    inst = _instances.pop(slug, None)
    if not inst:
        return False
    proc = inst["proc"]
    try:
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
    except Exception:
        pass
    print(f"runner stop slug={slug} reason={reason} port={inst['port']}", flush=True)
    return True


def ensure_instance(slug: str) -> dict:
    if not SLUG_RE.match(slug):
        return {"error": "invalid slug", "status": 400}
    entry = catalog_entry(slug)
    if entry is None:
        return {"error": "unknown slug", "status": 404}
    info = package_info(slug)
    if info is None:
        return {"error": "package not fetched to this host yet", "status": 404}
    if info["language"] != "python":
        return {"error": f"hosting not available for language '{info['language']}': downloads only (no runtime on this VM)", "status": 422}
    with _lock:
        inst = _instances.get(slug)
        if inst and inst["proc"].poll() is None and health_ok(inst["port"]):
            inst["last_used"] = time.time()
            return {"slug": slug, "port": inst["port"], "instance_key": inst["key"], "status": "running", "started_at": inst["started_at"]}
        if inst:
            stop_instance(slug, "stale")
        port = alloc_port()
        key = "run_" + secrets.token_urlsafe(32)
        env = dict(os.environ)
        env["API_KEY"] = key  # the scaffold validates X-API-Key against this
        env["PYTHONUNBUFFERED"] = "1"
        log_path = HOSTED / slug / "runner.log"
        log = open(log_path, "ab")
        proc = subprocess.Popen(
            [str(VENV_PY), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=str(info["dir"]), env=env, stdout=log, stderr=subprocess.STDOUT,
        )
        _instances[slug] = {"port": port, "key": key, "proc": proc, "last_used": time.time(), "started_at": utc_now()}
    deadline = time.time() + 30
    while time.time() < deadline:
        if proc.poll() is not None:
            with _lock:
                _instances.pop(slug, None)
            return {"error": f"scaffold exited during startup (see {log_path})", "status": 502}
        if health_ok(port):
            print(f"runner start slug={slug} port={port}", flush=True)
            return {"slug": slug, "port": port, "instance_key": key, "status": "started", "started_at": _instances[slug]["started_at"]}
        time.sleep(0.4)
    with _lock:
        stop_instance(slug, "health-timeout")
    return {"error": "scaffold did not become healthy in 30s", "status": 502}


def reaper() -> None:
    while True:
        time.sleep(10)
        now = time.time()
        with _lock:
            idle = [s for s, i in _instances.items() if now - i["last_used"] > IDLE_TIMEOUT]
            for slug in idle:
                stop_instance(slug, f"idle>{IDLE_TIMEOUT}s")


class Handler(BaseHTTPRequestHandler):
    server_version = "SPOSRunner/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def send_json(self, status: int, payload: dict):
        data = json.dumps(payload, sort_keys=True).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/health":
            with _lock:
                running = {s: {"port": i["port"], "started_at": i["started_at"]} for s, i in _instances.items()}
            self.send_json(200, {"status": "ok", "service": "runner", "idle_timeout_seconds": IDLE_TIMEOUT, "running": running, "copyright": COPYRIGHT_TEXT})
        else:
            self.send_json(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length", "0"))
        try:
            data = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            data = {}
        slug = (data.get("slug") or "").strip()
        if path == "/ensure":
            result = ensure_instance(slug)
            if "error" in result:
                self.send_json(int(result.pop("status", 500)), result)
            else:
                self.send_json(200, result)
        elif path == "/touch":
            with _lock:
                inst = _instances.get(slug)
                if inst:
                    inst["last_used"] = time.time()
            self.send_json(200 if inst else 404, {"ok": bool(inst), "slug": slug})
        elif path == "/stop":
            with _lock:
                stopped = stop_instance(slug, "api")
            self.send_json(200, {"ok": stopped, "slug": slug})
        else:
            self.send_json(404, {"error": "not found"})


def main() -> int:
    HOSTED.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=reaper, daemon=True).start()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"runner=http://{HOST}:{PORT} idle_timeout={IDLE_TIMEOUT}s")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# =============================================================================
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
# =============================================================================
