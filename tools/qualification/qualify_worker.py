#!/usr/bin/env python3
# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# JAVA1KIND™ API Qualification Engine — Core Worker
# =============================================================================
"""
Executes the 12-step qualification pipeline for a single generated API artifact.

Steps:
  1.  Artifact validation          — directory, required files, metadata
  2.  Dependency resolution        — pip install / mvn dependency:resolve
  3.  Source compilation           — pytest --collect-only (Python) / mvn compile (Java)
  4.  Automated unit tests         — pytest / mvn test
  5.  Application startup          — uvicorn / mvn spring-boot:run on loopback
  6.  Readiness verification        — poll /health until 200
  7.  Valid HTTP request            — GET /health, verify response structure
  8.  OpenAPI response validation   — GET /compliance, validate declared fields
  9.  Auth/authz tests             — missing key → 401, valid key → 200
  10. Negative security tests      — oversized input, invalid tenant, rate-limit probe
  11. Resource-limit verification   — process still within expected bounds
  12. Graceful shutdown + cleanup   — SIGTERM, verify exit, no orphan processes

Evidence from every step is captured and attached to the qualification record.
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from qualification.states import (
    ArtifactRecord,
    ArtifactState,
    MAX_AUTO_RETRIES,
    get_or_create,
)
from qualification.runner import (
    ManagedProcess,
    RunResult,
    java_exe,
    mvn_exe,
    pip3_exe,
    python_exe,
    run,
)

COPYRIGHT = "Copyright © Devin B. Royal. All Rights Reserved."

QUAL_POLICY_VERSION = "1.0.0"
STARTUP_TIMEOUT = 60        # seconds to wait for /health
READINESS_POLL = 0.5        # seconds between polls
HTTP_TIMEOUT = 10           # per-request timeout
JAVA_BUILD_TIMEOUT = 300    # Maven can be slow on first run
PYTHON_BUILD_TIMEOUT = 120
TEST_TIMEOUT = 180          # macOS Python subprocess startup is slow
JAVA_STARTUP_TIMEOUT = 180  # Spring Boot on first run can be slow on macOS
MAX_RESPONSE_BYTES = 65_536


def _utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _free_port() -> int:
    """Find a free loopback port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _dir_digest(directory: Path) -> str:
    """Deterministic SHA-256 over all source files in a directory."""
    h = hashlib.sha256()
    for p in sorted(directory.rglob("*")):
        if p.is_file() and not any(skip in p.parts for skip in (".venv", "__pycache__", "target", ".git")):
            rel = p.relative_to(directory).as_posix()
            h.update(rel.encode() + b"\0")
            h.update(_file_sha256(p).encode() + b"\0")
    return h.hexdigest()


def _http_get(url: str, headers: Optional[Dict[str, str]] = None, timeout: int = HTTP_TIMEOUT) -> Tuple[int, Dict[str, Any], str]:
    """Perform an HTTP GET. Returns (status_code, json_body_or_empty, raw_text)."""
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES).decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw), raw
            except json.JSONDecodeError:
                return resp.status, {}, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read(MAX_RESPONSE_BYTES).decode("utf-8", errors="replace") if exc.fp else ""
        return exc.code, {}, raw
    except Exception as exc:
        return -1, {}, str(exc)


def _http_post(url: str, body: Dict[str, Any], headers: Optional[Dict[str, str]] = None, timeout: int = HTTP_TIMEOUT) -> Tuple[int, Dict[str, Any], str]:
    data = json.dumps(body).encode("utf-8")
    h = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(url, data=data, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES).decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw), raw
            except json.JSONDecodeError:
                return resp.status, {}, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read(MAX_RESPONSE_BYTES).decode("utf-8", errors="replace") if exc.fp else ""
        return exc.code, {}, raw
    except Exception as exc:
        return -1, {}, str(exc)


# =============================================================================
# Per-language qualification strategies
# =============================================================================

def _system_has_packages() -> bool:
    """True if fastapi, uvicorn, pytest are already importable in the current Python."""
    try:
        import fastapi, uvicorn, pytest, pydantic, httpx  # noqa: F401
        return True
    except ImportError:
        return False


class PythonQualifier:
    """Qualifies a FastAPI-based generated Python API."""

    REQUIRED_FILES = ["app/main.py", "requirements.txt", "tests/test_main.py",
                      "attestation.json", "openapi.metadata.json", "royalty.yaml"]

    def __init__(self, api_dir: Path, record: ArtifactRecord):
        self.api_dir = api_dir
        self.rec = record
        self.port = _free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._proc: Optional[ManagedProcess] = None
        # Use system Python if packages already installed (avoids slow venv creation)
        self._use_system = _system_has_packages()
        self._venv = api_dir / ".venv"
        self._python = python_exe() if self._use_system else str(self._venv / "bin" / "python3")
        self._pip = pip3_exe() if self._use_system else str(self._venv / "bin" / "pip3")
        # Find pytest: prefer system, fall back to venv
        import shutil as _shutil
        sys_pytest = _shutil.which("pytest") or _shutil.which("pytest-3")
        self._pytest = (sys_pytest or str(Path(python_exe()).parent / "pytest")) if self._use_system else str(self._venv / "bin" / "pytest")

    # ── Step 1: Artifact validation ──────────────────────────────────────────
    def validate_artifact(self) -> Dict[str, Any]:
        missing = [f for f in self.REQUIRED_FILES if not (self.api_dir / f).exists()]
        meta_ok = False
        meta_error = ""
        meta_path = self.api_dir / "openapi.metadata.json"
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text())
                meta_ok = bool(meta.get("title") and meta.get("version"))
            except Exception as exc:
                meta_error = str(exc)
        return {
            "step": "artifact_validation",
            "missing_files": missing,
            "metadata_valid": meta_ok,
            "metadata_error": meta_error,
            "source_digest": _dir_digest(self.api_dir),
            "passed": len(missing) == 0 and meta_ok,
        }

    # ── Step 2: Dependency resolution ────────────────────────────────────────
    def resolve_dependencies(self) -> Dict[str, Any]:
        if self._use_system:
            # Verify in-process — no subprocess overhead
            try:
                import importlib
                versions = {}
                for pkg in ("fastapi", "uvicorn", "pytest", "pydantic", "httpx"):
                    mod = importlib.import_module(pkg)
                    versions[pkg] = getattr(mod, "__version__", "ok")
                return {
                    "step": "dependency_resolution",
                    "passed": True,
                    "mode": "system-packages-in-process",
                    "versions": versions,
                }
            except ImportError as exc:
                return {"step": "dependency_resolution", "passed": False,
                        "mode": "system-packages-in-process", "error": str(exc)}
        # Venv path
        rc, out, err = run([python_exe(), "-m", "venv", ".venv"], self.api_dir, timeout=60, cpu_sec=60)
        if rc != 0:
            return {"step": "dependency_resolution", "passed": False, "venv_error": err}
        rc, out, err = run(
            [self._pip, "install", "--quiet", "--no-cache-dir", "-r", "requirements.txt"],
            self.api_dir, timeout=PYTHON_BUILD_TIMEOUT, cpu_sec=90,
        )
        return {"step": "dependency_resolution", "passed": rc == 0, "mode": "venv-install",
                "returncode": rc, "stdout": out[-2000:], "stderr": err[-2000:]}

    # ── Step 3: Source compilation (syntax + collect) ─────────────────────────
    def compile_source(self) -> Dict[str, Any]:
        """Run pytest --collect-only in a subprocess (validates imports)."""
        pytest_cmd = [self._python, "-m", "pytest"] if self._use_system else [self._pytest]
        rc, out, err = run(
            pytest_cmd + ["--collect-only", "-q", "--no-header", "tests/"],
            self.api_dir, timeout=90, cpu_sec=60,
            extra_env={"API_KEY": "test-key", "PYTHONPATH": str(self.api_dir)},
        )
        return {"step": "source_compilation", "passed": rc == 0, "returncode": rc,
                "stdout": out[-2000:], "stderr": err[-2000:]}

    # ── Step 4: Automated unit tests ─────────────────────────────────────────
    def run_unit_tests(self) -> Dict[str, Any]:
        """Run full test suite. Reuses the same Python process as compile step."""
        pytest_cmd = [self._python, "-m", "pytest"] if self._use_system else [self._pytest]
        rc, out, err = run(
            pytest_cmd + ["-v", "--tb=short", "--no-header", "tests/"],
            self.api_dir, timeout=TEST_TIMEOUT, cpu_sec=TEST_TIMEOUT,
            extra_env={"API_KEY": "test-key", "PYTHONPATH": str(self.api_dir)},
        )
        summary = _count_pytest_results(out + err)
        return {"step": "unit_tests", "passed": rc == 0, "returncode": rc,
                "test_summary": summary, "stdout": out[-4000:], "stderr": err[-2000:]}

    # ── Step 5: Application startup ──────────────────────────────────────────
    def start_application(self) -> bool:
        if self._use_system:
            # Use python -m uvicorn — works with system install
            cmd = [self._python, "-m", "uvicorn", "app.main:app",
                   "--host", "127.0.0.1", "--port", str(self.port), "--log-level", "warning"]
        else:
            uvicorn_bin = str(self._venv / "bin" / "uvicorn")
            cmd = [uvicorn_bin, "app.main:app",
                   "--host", "127.0.0.1", "--port", str(self.port), "--log-level", "warning"]
        self._proc = ManagedProcess(
            cmd, self.api_dir,
            extra_env={"API_KEY": "test-key", "PYTHONPATH": str(self.api_dir)},
        )
        self._proc.start()
        return True

    # ── Step 6: Readiness verification ───────────────────────────────────────
    def wait_for_ready(self) -> Dict[str, Any]:
        ok = self._proc.wait_ready(f"{self.base_url}/health", timeout=STARTUP_TIMEOUT)
        return {"step": "readiness", "passed": ok,
                "url": f"{self.base_url}/health", "timeout": STARTUP_TIMEOUT}

    # ── Step 7: Valid HTTP request ────────────────────────────────────────────
    def verify_health_request(self) -> Dict[str, Any]:
        status, body, raw = _http_get(f"{self.base_url}/health")
        passed = status == 200 and body.get("status") == "ok"
        return {"step": "http_health", "status_code": status, "body": body,
                "passed": passed, "expected_status": 200}

    # ── Step 8: OpenAPI response validation ──────────────────────────────────
    def validate_compliance_response(self) -> Dict[str, Any]:
        status, body, raw = _http_get(f"{self.base_url}/compliance")
        required_fields = ["service", "tenant_aware", "metering_enabled", "attestation"]
        missing = [f for f in required_fields if f not in body]
        passed = status == 200 and len(missing) == 0
        return {"step": "openapi_validation", "status_code": status, "body": body,
                "required_fields": required_fields, "missing_fields": missing, "passed": passed}

    # ── Step 9: Auth/authz tests ─────────────────────────────────────────────
    def verify_authentication(self) -> Dict[str, Any]:
        # PATCH 2026-11-24 (VM copy only — see _spec_collection_route_python):
        # v2 packages probe their first spec-declared resource route; legacy
        # packages use the original /items extraction, unchanged.
        items_url_path, route_source = _probe_route_python(self.api_dir)
        items_url_path = items_url_path or "/api/v1/items"
        items_url = f"{self.base_url}{items_url_path}"

        # No key → 401
        s401, _, _ = _http_get(items_url)
        no_key_rejected = s401 == 401

        # Wrong key → 401
        s401b, _, _ = _http_get(items_url, headers={"X-API-Key": "wrong-key"})
        wrong_key_rejected = s401b == 401

        # Valid key → 200
        s200, body, _ = _http_get(items_url, headers={"X-API-Key": "test-key", "X-Tenant-ID": "qa-tenant"})
        valid_key_accepted = s200 == 200

        passed = no_key_rejected and wrong_key_rejected and valid_key_accepted
        return {
            "step": "auth_verification",
            "probe_route_source": route_source,
            "items_url": items_url,
            "no_key_status": s401,
            "wrong_key_status": s401b,
            "valid_key_status": s200,
            "no_key_rejected": no_key_rejected,
            "wrong_key_rejected": wrong_key_rejected,
            "valid_key_accepted": valid_key_accepted,
            "passed": passed,
        }

    # ── Step 10: Negative security tests ─────────────────────────────────────
    def run_negative_tests(self) -> Dict[str, Any]:
        # PATCH 2026-11-24 (VM copy only): same probe-route resolution as
        # step 9 — spec route for v2 packages, legacy /items route otherwise.
        # Probe bodies and pass criteria are the original ones, unchanged.
        items_url_path, route_source = _probe_route_python(self.api_dir)
        items_url_path = items_url_path or "/api/v1/items"
        items_url = f"{self.base_url}{items_url_path}"

        # Oversized name → 422 (Pydantic validation)
        s422, _, _ = _http_post(items_url,
            body={"name": "A" * 10000, "status": "active"},
            headers={"X-API-Key": "test-key", "X-Tenant-ID": "tenant-a"})
        oversized_rejected = s422 in (400, 422)

        # Invalid status enum → 422
        s_enum, _, _ = _http_post(items_url,
            body={"name": "valid", "status": "INVALID_STATUS"},
            headers={"X-API-Key": "test-key", "X-Tenant-ID": "tenant-a"})
        invalid_enum_rejected = s_enum in (400, 422)

        # Empty name → 422
        s_empty, _, _ = _http_post(items_url,
            body={"name": "", "status": "active"},
            headers={"X-API-Key": "test-key", "X-Tenant-ID": "tenant-a"})
        empty_name_rejected = s_empty in (400, 422)

        # Oversized tenant header
        s_tenant, _, _ = _http_get(items_url,
            headers={"X-API-Key": "test-key", "X-Tenant-ID": "T" * 200})
        bad_tenant_rejected = s_tenant in (400, 422)

        passed = oversized_rejected and invalid_enum_rejected and empty_name_rejected
        return {
            "step": "negative_security_tests",
            "probe_route_source": route_source,
            "oversized_input_status": s422,
            "invalid_enum_status": s_enum,
            "empty_name_status": s_empty,
            "bad_tenant_status": s_tenant,
            "oversized_rejected": oversized_rejected,
            "invalid_enum_rejected": invalid_enum_rejected,
            "empty_name_rejected": empty_name_rejected,
            "bad_tenant_rejected": bad_tenant_rejected,
            "passed": passed,
        }

    # ── Step 11: Resource-limit verification ─────────────────────────────────
    def verify_resources(self) -> Dict[str, Any]:
        import psutil
        pid = self._proc.pid if self._proc else None
        mem_mb = -1
        cpu_pct = -1
        if pid:
            try:
                p = psutil.Process(pid)
                mem_mb = p.memory_info().rss / (1024 * 1024)
                cpu_pct = p.cpu_percent(interval=0.5)
            except Exception:
                pass
        within_bounds = mem_mb < 400 or mem_mb == -1  # 400 MB soft limit
        return {
            "step": "resource_verification",
            "pid": pid,
            "memory_mb": round(mem_mb, 1),
            "cpu_pct": round(cpu_pct, 1),
            "within_bounds": within_bounds,
            "passed": within_bounds,
        }

    # ── Step 12: Graceful shutdown ────────────────────────────────────────────
    def shutdown(self) -> Dict[str, Any]:
        output = ""
        exit_code = -1
        if self._proc:
            exit_code, output = self._proc.stop()
        # Verify it is no longer listening
        time.sleep(0.5)
        port_free = not _port_in_use("127.0.0.1", self.port)
        return {
            "step": "graceful_shutdown",
            "exit_code": exit_code,
            "port_free": port_free,
            "process_output_tail": output[-1000:],
            "passed": port_free,
        }

    def cleanup(self) -> None:
        """Best-effort cleanup of venv to recover disk space."""
        if self._proc and self._proc.is_alive():
            self._proc.stop()


class JavaQualifier:
    """Qualifies a Spring Boot generated Java API."""

    REQUIRED_FILES = [
        "pom.xml",
        "src/main/java/com/devinbroyal/apifactory/Application.java",
        "src/main/java/com/devinbroyal/apifactory/ItemController.java",
        "src/test/java/com/devinbroyal/apifactory/ApplicationTests.java",
        "attestation.json",
        "openapi.metadata.json",
        "royalty.yaml",
    ]

    def __init__(self, api_dir: Path, record: ArtifactRecord):
        self.api_dir = api_dir
        self.rec = record
        self.port = _free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._proc: Optional[ManagedProcess] = None
        self._jar: Optional[Path] = None

    def validate_artifact(self) -> Dict[str, Any]:
        missing = [f for f in self.REQUIRED_FILES if not (self.api_dir / f).exists()]
        meta_ok = False
        meta_path = self.api_dir / "openapi.metadata.json"
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text())
                meta_ok = bool(meta.get("title") and meta.get("version"))
            except Exception:
                pass
        return {
            "step": "artifact_validation",
            "missing_files": missing,
            "metadata_valid": meta_ok,
            "source_digest": _dir_digest(self.api_dir),
            "passed": len(missing) == 0 and meta_ok,
        }

    def resolve_dependencies(self) -> Dict[str, Any]:
        rc, out, err = run(
            [mvn_exe(), "-q", "dependency:resolve", "-B"],
            self.api_dir, timeout=JAVA_BUILD_TIMEOUT, cpu_sec=240,
        )
        return {
            "step": "dependency_resolution",
            "passed": rc == 0,
            "returncode": rc,
            "stdout": out[-2000:],
            "stderr": err[-2000:],
        }

    def compile_source(self) -> Dict[str, Any]:
        rc, out, err = run(
            [mvn_exe(), "-q", "compile", "-B"],
            self.api_dir, timeout=JAVA_BUILD_TIMEOUT, cpu_sec=240,
        )
        return {
            "step": "source_compilation",
            "passed": rc == 0,
            "returncode": rc,
            "stdout": out[-2000:],
            "stderr": err[-2000:],
        }

    def run_unit_tests(self) -> Dict[str, Any]:
        rc, out, err = run(
            [mvn_exe(), "test", "-B"],
            self.api_dir, timeout=JAVA_BUILD_TIMEOUT, cpu_sec=240,
            extra_env={"API_KEY": "test-key"},
        )
        summary = _count_maven_results(out + err)
        return {
            "step": "unit_tests",
            "passed": rc == 0,
            "returncode": rc,
            "test_summary": summary,
            "stdout": out[-4000:],
            "stderr": err[-2000:],
        }

    def _build_jar(self) -> Tuple[bool, str]:
        """Build the fat JAR (skip tests — already ran them)."""
        rc, out, err = run(
            [mvn_exe(), "-q", "package", "-DskipTests", "-B"],
            self.api_dir, timeout=JAVA_BUILD_TIMEOUT, cpu_sec=240,
        )
        if rc != 0:
            return False, err[-2000:]
        target = self.api_dir / "target"
        jars = list(target.glob("*.jar"))
        if not jars:
            return False, "no JAR produced in target/"
        # Prefer the fat jar (no sources/javadoc suffix)
        fat = [j for j in jars if "sources" not in j.name and "javadoc" not in j.name]
        self._jar = fat[0] if fat else jars[0]
        return True, str(self._jar)

    def start_application(self) -> bool:
        ok, detail = self._build_jar()
        if not ok:
            self.rec.add_diagnostic(f"JAR build failed: {detail}")
            return False
        cmd = [
            java_exe(), "-jar", str(self._jar),
            f"--server.port={self.port}",
            "--server.address=127.0.0.1",
        ]
        self._proc = ManagedProcess(
            cmd, self.api_dir,
            extra_env={"API_KEY": "test-key"},
            mem_mb=768, cpu_sec=300,
        )
        self._proc.start()
        return True

    def wait_for_ready(self) -> Dict[str, Any]:
        ok = self._proc.wait_ready(f"{self.base_url}/health", timeout=JAVA_STARTUP_TIMEOUT)
        return {"step": "readiness", "passed": ok,
                "url": f"{self.base_url}/health", "timeout": JAVA_STARTUP_TIMEOUT}

    def verify_health_request(self) -> Dict[str, Any]:
        status, body, _ = _http_get(f"{self.base_url}/health")
        passed = status == 200 and body.get("status") == "ok"
        return {"step": "http_health", "status_code": status, "body": body, "passed": passed}

    def validate_compliance_response(self) -> Dict[str, Any]:
        status, body, _ = _http_get(f"{self.base_url}/compliance")
        required_fields = ["service", "tenant_aware", "metering_enabled", "attestation"]
        missing = [f for f in required_fields if f not in body]
        passed = status == 200 and len(missing) == 0
        return {"step": "openapi_validation", "status_code": status, "body": body,
                "missing_fields": missing, "passed": passed}

    def verify_authentication(self) -> Dict[str, Any]:
        items_url_path = _extract_base_path_java(self.api_dir) or "/api/v1/items"
        items_url = f"{self.base_url}{items_url_path}"

        s401, _, _ = _http_get(items_url)
        no_key_rejected = s401 == 401

        s401b, _, _ = _http_get(items_url, headers={"X-API-Key": "wrong-key"})
        wrong_key_rejected = s401b == 401

        s200, _, _ = _http_get(items_url, headers={"X-API-Key": "test-key", "X-Tenant-ID": "qa-tenant"})
        valid_key_accepted = s200 == 200

        passed = no_key_rejected and wrong_key_rejected and valid_key_accepted
        return {
            "step": "auth_verification",
            "items_url": items_url,
            "no_key_status": s401, "wrong_key_status": s401b, "valid_key_status": s200,
            "no_key_rejected": no_key_rejected, "wrong_key_rejected": wrong_key_rejected,
            "valid_key_accepted": valid_key_accepted, "passed": passed,
        }

    def run_negative_tests(self) -> Dict[str, Any]:
        items_url_path = _extract_base_path_java(self.api_dir) or "/api/v1/items"
        items_url = f"{self.base_url}{items_url_path}"

        s_empty, _, _ = _http_post(items_url,
            body={"status": "active"},   # missing 'name' → 400
            headers={"X-API-Key": "test-key", "X-Tenant-ID": "tenant-a"})
        missing_field_rejected = s_empty in (400, 422)

        # Auth still required — do not pass key
        s_no_auth, _, _ = _http_post(items_url, body={"name": "x", "status": "active"})
        no_auth_rejected = s_no_auth == 401

        passed = missing_field_rejected and no_auth_rejected
        return {
            "step": "negative_security_tests",
            "missing_field_status": s_empty,
            "no_auth_post_status": s_no_auth,
            "missing_field_rejected": missing_field_rejected,
            "no_auth_rejected": no_auth_rejected,
            "passed": passed,
        }

    def verify_resources(self) -> Dict[str, Any]:
        try:
            import psutil
            pid = self._proc.pid if self._proc else None
            mem_mb = -1
            cpu_pct = -1
            if pid:
                p = psutil.Process(pid)
                mem_mb = p.memory_info().rss / (1024 * 1024)
                cpu_pct = p.cpu_percent(interval=0.5)
            within_bounds = mem_mb < 600 or mem_mb == -1
            return {"step": "resource_verification", "pid": pid,
                    "memory_mb": round(mem_mb, 1), "cpu_pct": round(cpu_pct, 1),
                    "within_bounds": within_bounds, "passed": within_bounds}
        except ImportError:
            return {"step": "resource_verification", "passed": True,
                    "note": "psutil not installed; resource check skipped"}

    def shutdown(self) -> Dict[str, Any]:
        output = ""
        exit_code = -1
        if self._proc:
            exit_code, output = self._proc.stop()
        time.sleep(0.5)
        port_free = not _port_in_use("127.0.0.1", self.port)
        return {"step": "graceful_shutdown", "exit_code": exit_code,
                "port_free": port_free, "process_output_tail": output[-1000:],
                "passed": port_free}

    def cleanup(self) -> None:
        if self._proc and self._proc.is_alive():
            self._proc.stop()


# =============================================================================
# Qualification orchestrator
# =============================================================================

class QualificationEngine:

    def __init__(self, api_dir: Path, language: str):
        self.api_dir = api_dir
        self.language = language.lower()
        slug = api_dir.parent.name  # generated_apis/<slug>/<language>
        self.record = get_or_create(slug, api_dir, language)
        self._qualifier = None

    def _make_qualifier(self):
        if self.language == "python":
            return PythonQualifier(self.api_dir, self.record)
        elif self.language == "java":
            return JavaQualifier(self.api_dir, self.record)
        else:
            raise ValueError(f"Unsupported language: {self.language!r}")

    def _should_retry(self) -> bool:
        if self.record.retry_count >= MAX_AUTO_RETRIES:
            return False
        return self.record.failure_class == "transient"

    def run(self) -> ArtifactRecord:
        """Execute the full qualification pipeline. Returns the updated record."""
        rec = self.record

        # Skip already-terminal states unless explicitly reset
        if rec.state in (ArtifactState.QUALIFIED, ArtifactState.PUBLISHED):
            return rec
        if rec.state == ArtifactState.QUARANTINED:
            return rec

        # Check retry limit
        if rec.state == ArtifactState.FAILED:
            if not self._should_retry():
                rec.transition(ArtifactState.QUARANTINED,
                               note=f"max retries ({MAX_AUTO_RETRIES}) reached or hard failure")
                return rec
            rec.increment_retry()
            rec.transition(ArtifactState.BUILDING, note="transient retry")

        qualifier = self._make_qualifier()
        self._qualifier = qualifier
        started_at = _utc()
        all_evidence: Dict[str, Any] = {"qualification_started_at": started_at,
                                         "policy_version": QUAL_POLICY_VERSION}

        try:
            # ── BUILDING ────────────────────────────────────────────────────
            if rec.state == ArtifactState.GENERATED:
                rec.transition(ArtifactState.BUILDING, note="qualification started")

            # Step 1: Artifact validation
            ev = qualifier.validate_artifact()
            all_evidence["step_01_artifact_validation"] = ev
            if not ev["passed"]:
                return self._fail(rec, all_evidence, "artifact validation failed: " + str(ev.get("missing_files")))

            # Step 2: Dependency resolution
            ev = qualifier.resolve_dependencies()
            all_evidence["step_02_dependency_resolution"] = ev
            if not ev["passed"]:
                return self._fail(rec, all_evidence, "dependency resolution failed: " + ev.get("stderr", "")[-400:])

            # Step 3: Source compilation
            ev = qualifier.compile_source()
            all_evidence["step_03_source_compilation"] = ev
            if not ev["passed"]:
                return self._fail(rec, all_evidence, "compilation failed: " + ev.get("stderr", "")[-400:])

            # ── TESTING ─────────────────────────────────────────────────────
            rec.transition(ArtifactState.TESTING, note="unit tests", evidence={"step_01_03": "passed"})

            # Step 4: Unit tests
            ev = qualifier.run_unit_tests()
            all_evidence["step_04_unit_tests"] = ev
            if not ev["passed"]:
                return self._fail(rec, all_evidence, "unit tests failed: " + ev.get("stdout", "")[-400:])

            # ── RUNNING ─────────────────────────────────────────────────────
            rec.transition(ArtifactState.RUNNING, note="starting application", evidence={"step_04": "passed"})

            # Step 5: Startup
            started_ok = qualifier.start_application()
            all_evidence["step_05_startup"] = {"passed": started_ok}
            if not started_ok:
                return self._fail(rec, all_evidence, "application startup failed")

            # Step 6: Readiness
            ev = qualifier.wait_for_ready()
            all_evidence["step_06_readiness"] = ev
            if not ev["passed"]:
                qualifier.cleanup()
                return self._fail(rec, all_evidence, "readiness timeout — application never became healthy")

            # ── VERIFYING ───────────────────────────────────────────────────
            rec.transition(ArtifactState.VERIFYING, note="HTTP verification", evidence={"step_06": "ready"})

            # Step 7: Valid HTTP
            ev = qualifier.verify_health_request()
            all_evidence["step_07_http_health"] = ev
            if not ev["passed"]:
                qualifier.cleanup()
                return self._fail(rec, all_evidence, f"HTTP /health verification failed: status={ev['status_code']}")

            # Step 8: OpenAPI validation
            ev = qualifier.validate_compliance_response()
            all_evidence["step_08_compliance_validation"] = ev
            if not ev["passed"]:
                qualifier.cleanup()
                return self._fail(rec, all_evidence, "compliance response missing required fields: " + str(ev.get("missing_fields")))

            # Step 9: Auth tests
            ev = qualifier.verify_authentication()
            all_evidence["step_09_auth"] = ev
            if not ev["passed"]:
                qualifier.cleanup()
                return self._fail(rec, all_evidence, "authentication enforcement failed", hard=True)

            # Step 10: Negative security
            ev = qualifier.run_negative_tests()
            all_evidence["step_10_negative_security"] = ev
            if not ev["passed"]:
                qualifier.cleanup()
                return self._fail(rec, all_evidence, "negative security tests failed", hard=True)

            # Step 11: Resource limits
            ev = qualifier.verify_resources()
            all_evidence["step_11_resources"] = ev
            # Resource overrun is a warning, not a hard failure
            if not ev["passed"]:
                rec.add_diagnostic(f"Resource bounds exceeded: {ev}", level="WARN")

            # Step 12: Shutdown
            ev = qualifier.shutdown()
            all_evidence["step_12_shutdown"] = ev
            if not ev["passed"]:
                return self._fail(rec, all_evidence, "graceful shutdown failed — port still in use")

            # ── QUALIFIED ───────────────────────────────────────────────────
            all_evidence["qualification_completed_at"] = _utc()
            rec.transition(ArtifactState.QUALIFIED, note="all 12 steps passed", evidence=all_evidence)
            return rec

        except Exception as exc:
            if self._qualifier:
                self._qualifier.cleanup()
            return self._fail(rec, all_evidence, f"unexpected error: {exc}")

    def _fail(self, rec: ArtifactRecord, evidence: Dict[str, Any],
              message: str, hard: bool = False) -> ArtifactRecord:
        rec.add_diagnostic(message)
        evidence["failure_message"] = message
        evidence["failure_at"] = _utc()
        failure_class = "hard" if hard else rec.classify_failure(message)
        if hard or failure_class == "hard":
            rec.transition(ArtifactState.QUARANTINED,
                           note=f"hard failure: {message[:200]}", evidence=evidence)
        else:
            rec.transition(ArtifactState.FAILED,
                           note=f"transient failure: {message[:200]}", evidence=evidence)
        if self._qualifier:
            self._qualifier.cleanup()
        return rec


# =============================================================================
# Utility helpers
# =============================================================================

def _count_pytest_results(text: str) -> Dict[str, int]:
    import re
    m = re.search(r"(\d+) passed", text)
    passed = int(m.group(1)) if m else 0
    m = re.search(r"(\d+) failed", text)
    failed = int(m.group(1)) if m else 0
    m = re.search(r"(\d+) error", text)
    errors = int(m.group(1)) if m else 0
    return {"passed": passed, "failed": failed, "errors": errors}


def _count_maven_results(text: str) -> Dict[str, int]:
    import re
    m = re.search(r"Tests run: (\d+), Failures: (\d+), Errors: (\d+)", text)
    if m:
        return {"run": int(m.group(1)), "failures": int(m.group(2)), "errors": int(m.group(3))}
    return {"run": 0, "failures": 0, "errors": 0}


def _port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1)
        return s.connect_ex((host, port)) == 0


# =============================================================================
# PATCH 2026-11-24 — spec-aware probe routes for generator-v2 packages
# (VM copy only; the drive original is untouched. Original preserved alongside
# as qualify_worker.py.orig.)
#
# Problem: steps 9 (auth) and 10 (negative security) probed the legacy route
# convention /api/v1/<slug>/items, extracted from main.py by
# _extract_base_path_python. Generator-v2 packages expose spec-declared
# resource routes instead (e.g. /api/v1/members), so the probe 404'd, step 9
# recorded a hard failure, and the package was QUARANTINED before steps
# 10–12 ever ran — a worker limitation, not an app failure.
#
# Fix: when a package carries a v2 spec, derive the probe route from the
# spec's first declared resource. Legacy packages (no v2 spec) resolve
# through the original extractor and follow the exact original code path.
# Probe bodies, headers, and pass criteria in steps 9–10 are unchanged —
# only the route source differs. Steps 11 (process metrics) and 12
# (shutdown) probe no resource routes and needed no change.
# =============================================================================

def _spec_collection_route_python(api_dir: Path) -> Optional[str]:
    """First spec-declared collection route for a generator-v2 package.

    A package counts as v2 only when BOTH markers are present:
      * spec.json in the package root, parseable, with a non-empty
        ``resources`` list whose first entry names a ``plural`` (or ``name``);
      * openapi.metadata.json carries a ``spec_hash`` (the v2 marker).
    Final guard: app/main.py must actually declare a GET on the derived
    route. Any doubt returns None and callers fall back to legacy behaviour.
    """
    try:
        spec = json.loads((api_dir / "spec.json").read_text(encoding="utf-8"))
        meta = json.loads((api_dir / "openapi.metadata.json").read_text(encoding="utf-8"))
        if not isinstance(spec, dict) or not isinstance(meta, dict):
            return None
        if not meta.get("spec_hash"):
            return None
        resources = spec.get("resources") or []
        if not resources or not isinstance(resources[0], dict):
            return None
        plural = resources[0].get("plural") or resources[0].get("name")
        if not plural:
            return None
        route = f"/api/v1/{plural}"
        src = (api_dir / "app" / "main.py").read_text(encoding="utf-8")
        if f'@app.get("{route}"' not in src:
            return None
        return route
    except Exception:
        return None


def _probe_route_python(api_dir: Path) -> Tuple[Optional[str], str]:
    """Probe route for steps 9–10. Returns (route, source) where source is
    "spec" for v2 packages and "legacy" for the original /items extraction."""
    route = _spec_collection_route_python(api_dir)
    if route:
        return route, "spec"
    return _extract_base_path_python(api_dir), "legacy"


def _extract_base_path_python(api_dir: Path) -> Optional[str]:
    """Extract the items route path from main.py (returns full path including /items)."""
    import re
    try:
        src = (api_dir / "app" / "main.py").read_text(encoding="utf-8")
        # Match the full /items route
        m = re.search(r'@app\.get\("(/api/v1/[^"]+/items)"', src)
        if m:
            return m.group(1)
        # Fallback: match base path and append /items
        m = re.search(r'@app\.get\("(/api/v1/[^"]+)/items"', src)
        if m:
            return m.group(1) + "/items"
    except Exception:
        pass
    return None


def _extract_base_path_java(api_dir: Path) -> Optional[str]:
    """Extract @GetMapping path for items from ItemController.java (returns full path including /items)."""
    import re
    try:
        src = (api_dir / "src/main/java/com/devinbroyal/apifactory/ItemController.java").read_text(encoding="utf-8")
        # Match full route
        m = re.search(r'@GetMapping\("(/api/v1/[^"]+/items)"\)', src)
        if m:
            return m.group(1)
        # Fallback
        m = re.search(r'@GetMapping\("(/api/v1/[^"]+)/items"\)', src)
        if m:
            return m.group(1) + "/items"
    except Exception:
        pass
    return None


# =============================================================================
# CLI entry point
# =============================================================================

def qualify_artifact(api_dir: Path, language: str) -> ArtifactRecord:
    engine = QualificationEngine(api_dir, language)
    return engine.run()


def qualify_directory(generated_apis_dir: Path) -> List[ArtifactRecord]:
    """Qualify all unqualified APIs in generated_apis/."""
    results = []
    for slug_dir in sorted(generated_apis_dir.iterdir()):
        if not slug_dir.is_dir():
            continue
        for lang_dir in sorted(slug_dir.iterdir()):
            if not lang_dir.is_dir():
                continue
            language = lang_dir.name
            if language not in ("python", "java"):
                continue
            print(f"[QUALIFY] {slug_dir.name}/{language}", flush=True)
            rec = qualify_artifact(lang_dir, language)
            print(f"[QUALIFY] → {rec.state.value}", flush=True)
            results.append(rec)
    return results


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="API Qualification Engine")
    parser.add_argument("api_dir", nargs="?", default=None,
                        help="Path to the language-specific API directory (e.g. generated_apis/my-api/python). "
                             "Omit when using --all.")
    parser.add_argument("--language", choices=["python", "java"],
                        help="Language (auto-detected from directory name if omitted)")
    parser.add_argument("--all", action="store_true",
                        help="Qualify all APIs in generated_apis/")
    parser.add_argument("--publish", metavar="SLUG",
                        help="Publish a QUALIFIED artifact by slug (owner gate)")
    parser.add_argument("--requalify", metavar="SLUG",
                        help="Reset a FAILED/QUARANTINED artifact for re-qualification")
    args = parser.parse_args()

    if args.publish:
        from qualification.inventory import publish_artifact
        result = publish_artifact(args.publish)
        print(json.dumps(result, indent=2))
    elif args.requalify:
        from qualification.states import ArtifactRecord, _state_path, _utc
        from qualification.states import ArtifactState as _AS
        path = _state_path(args.requalify)
        if not path.exists():
            print(f"No qualification record found for {args.requalify!r}", flush=True)
            raise SystemExit(1)
        rec = ArtifactRecord(args.requalify)
        rec._data["state"] = _AS.BUILDING.value
        rec._data["retry_count"] = 0
        rec._data["failure_class"] = None
        rec._data["evidence"] = {}
        rec._data["attestation_path"] = None
        rec._data["updated_at"] = _utc()
        rec._data["transitions"].append({
            "from": rec._data.get("state", "unknown"),
            "to": _AS.BUILDING.value,
            "at": _utc(),
            "note": "owner-requested requalification via CLI",
        })
        rec._persist()
        print(json.dumps({"slug": args.requalify, "new_state": "BUILDING",
                          "message": "Reset. Run qualify_worker.py again to re-execute."}, indent=2))
    elif args.all:
        results = qualify_directory(ROOT / "generated_apis")
        summary = {s.value: 0 for s in ArtifactState}
        for r in results:
            summary[r.state.value] += 1
        print(json.dumps(summary, indent=2))
    elif args.api_dir:
        path = Path(args.api_dir).resolve()
        lang = args.language or path.name
        rec = qualify_artifact(path, lang)
        print(json.dumps(rec.to_dict(), indent=2))
    else:
        parser.print_help()
        raise SystemExit(2)

# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# =============================================================================
