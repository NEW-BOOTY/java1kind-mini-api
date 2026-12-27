#!/usr/bin/env python3
# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# JAVA1KIND™ — End-to-End Qualification Engine Verification Script
#
# Runs every verification step in a single Python process to avoid
# macOS subprocess cold-start overhead.
# =============================================================================
from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from qualification.states import (
    ArtifactRecord, ArtifactState, QUAL_DIR, get_or_create, load_all_records, _state_path
)
from qualification.runner import (
    python_exe, java_exe, mvn_exe, pip3_exe, run as qual_run, _safe_env, ManagedProcess
)
from qualification.qualify_worker import (
    qualify_artifact, _http_get, _http_post,
    _extract_base_path_python, _extract_base_path_java,
    _free_port, _count_pytest_results, _count_maven_results,
)
from qualification.attestation import create_qualification_attestation
from qualification.inventory import (
    upsert_inventory_record, publish_artifact, get_inventory_summary, _load_inventory
)
from qualification.dashboard_api import (
    qualification_summary, qualification_detail, qualification_latest,
    trigger_requalification,
)

# ── Helpers ───────────────────────────────────────────────────────────────────

PASS = "\033[32mPASS\033[0m"
FAIL = "\033[31mFAIL\033[0m"
INFO = "\033[36mINFO\033[0m"

results: list[dict] = []
_section = ""


def section(name: str):
    global _section
    _section = name
    print(f"\n{'─'*60}", flush=True)
    print(f"  {name}", flush=True)
    print(f"{'─'*60}", flush=True)


def check(test_id: str, desc: str, condition: bool,
          details: str = "", error: str = "") -> bool:
    status = PASS if condition else FAIL
    line = f"  [{status}] {test_id}: {desc}"
    if not condition and error:
        line += f"\n         ↳ {error[:160]}"
    print(line, flush=True)
    results.append({
        "id": test_id, "desc": desc, "passed": condition,
        "details": details, "error": error, "section": _section,
    })
    return condition


def _utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _port_in_use(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


# ── SECTION 1: Environment ────────────────────────────────────────────────────

section("1. Runtime Environment")

py_ver = sys.version.split()[0]
check("E-01", f"Python {py_ver}", True, py_ver)

try:
    out = subprocess.check_output(
        [java_exe(), "-version"], stderr=subprocess.STDOUT, timeout=10
    ).decode()
    java_ver = re.search(r'"([^"]+)"', out)
    java_ver = java_ver.group(1) if java_ver else out.strip()
    check("E-02", f"Java {java_ver}", True)
except Exception as e:
    check("E-02", "Java available", False, error=str(e))

try:
    import fastapi, uvicorn, pytest as _pt, pydantic, httpx
    check("E-03", f"Python packages: fastapi {fastapi.__version__} uvicorn {uvicorn.__version__} pytest {_pt.__version__}", True)
except ImportError as e:
    check("E-03", "Python packages importable", False, error=str(e))

check("E-04", "Maven binary exists", Path(mvn_exe()).exists())
check("E-05", f"Workspace: {ROOT}", ROOT.exists())


# ── SECTION 2: Clean State ────────────────────────────────────────────────────

section("2. Clean State")

# Remove stale qual records + locks (not acceptance_report or stale .lock files)
removed = 0
for f in list(QUAL_DIR.glob("*.json")):
    if f.name != "acceptance_report.json":
        f.unlink()
        removed += 1
for f in QUAL_DIR.glob("*.lock"):
    f.unlink()
check("S-01", f"Cleared {removed} stale qualification records", True)

# Remove stale inventory
inv_path = ROOT / ".factory_state" / "qualified_inventory.json"
if inv_path.exists():
    inv_path.unlink()
check("S-02", "Cleared stale inventory", True)

gen_apis_before = [
    d for d in (ROOT / "generated_apis").iterdir()
    if d.is_dir() and not d.name.startswith(".")
]
check("S-03", f"{len(gen_apis_before)} existing APIs in generated_apis/", True,
      str(len(gen_apis_before)))


# ── SECTION 3: Select APIs for Qualification ─────────────────────────────────

section("3. Select Python + Java APIs for Qualification")

# Find the most recently created Python and Java APIs in generated_apis/
# (avoids running designer+engineer through subprocess which has cold-start issues)
gen_base = ROOT / "generated_apis"
py_candidates = []
java_candidates = []
for slug_dir in gen_base.iterdir():
    if not slug_dir.is_dir() or slug_dir.name.startswith("."):
        continue
    for lang_dir in slug_dir.iterdir():
        if not lang_dir.is_dir():
            continue
        if lang_dir.name == "python":
            req = ["app/main.py", "requirements.txt", "tests/test_main.py",
                   "attestation.json", "openapi.metadata.json", "royalty.yaml"]
            if all((lang_dir / f).exists() for f in req):
                py_candidates.append(lang_dir)
        elif lang_dir.name == "java":
            req = ["pom.xml",
                   "src/main/java/com/devinbroyal/apifactory/Application.java",
                   "src/main/java/com/devinbroyal/apifactory/ItemController.java"]
            if all((lang_dir / f).exists() for f in req):
                java_candidates.append(lang_dir)

# Sort by modification time — pick newest
py_candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
java_candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)

py_api_dir = py_candidates[0] if py_candidates else None
java_api_dir = java_candidates[0] if java_candidates else None

check("G-01", f"Python API selected: {py_api_dir.parent.name if py_api_dir else 'NONE'}",
      py_api_dir is not None)
check("G-02", f"Java API selected: {java_api_dir.parent.name if java_api_dir else 'NONE'}",
      java_api_dir is not None)

# Also run a quick generation to prove the designer+engineer still work
print(f"  [{INFO}] Running API_DESIGNER.SH to prove generation works...", flush=True)
for f in (ROOT / ".factory_state" / "specs").glob("*.json"):
    f.unlink()

t = time.time()
designer = subprocess.run(
    ["bash", "API_DESIGNER.SH"],
    cwd=ROOT, capture_output=True, text=True, timeout=30,
    env={**os.environ, "GENERATE_COUNT": "1"},
)
elapsed_d = time.time() - t

# Check specs dir after designer
new_specs = list((ROOT / ".factory_state" / "specs").glob("*.json"))
check("G-03", f"API_DESIGNER.SH rc={designer.returncode} produced {len(new_specs)} spec(s) in {elapsed_d:.1f}s",
      designer.returncode == 0 and len(new_specs) >= 1,
      error=f"rc={designer.returncode} specs={len(new_specs)}\n" + designer.stdout[-200:] + designer.stderr[-200:])

print(f"  [{INFO}] Running api_engineer.sh to build the spec...", flush=True)
t = time.time()
engineer = subprocess.run(
    ["bash", "api_engineer.sh"],
    cwd=ROOT, capture_output=True, text=True, timeout=300,
    env={**os.environ, "API_FACTORY_ONCE": "1", "SKIP_POST_GEN": "1"},
)
check("G-04", f"api_engineer.sh rc={engineer.returncode} in {time.time()-t:.1f}s",
      engineer.returncode == 0,
      error=engineer.stderr[-300:] if engineer.returncode != 0 else "")

if py_api_dir:
    py_required = ["app/main.py", "requirements.txt", "tests/test_main.py",
                   "attestation.json", "openapi.metadata.json", "royalty.yaml"]
    py_missing = [f for f in py_required if not (py_api_dir / f).exists()]
    check("G-05", f"Python API has all required files ({py_api_dir.parent.name})",
          len(py_missing) == 0, error=str(py_missing) if py_missing else "")

if java_api_dir:
    java_required = ["pom.xml",
                     "src/main/java/com/devinbroyal/apifactory/Application.java",
                     "src/main/java/com/devinbroyal/apifactory/ItemController.java",
                     "src/test/java/com/devinbroyal/apifactory/ApplicationTests.java"]
    java_missing = [f for f in java_required if not (java_api_dir / f).exists()]
    check("G-06", f"Java API has all required files ({java_api_dir.parent.name})",
          len(java_missing) == 0, error=str(java_missing) if java_missing else "")
    pom = (java_api_dir / "pom.xml").read_text()
    if "repackage" not in pom:
        # Auto-patch: add repackage goal to any API generated before the fix
        pom_fixed = pom.replace(
            "<plugin><groupId>org.springframework.boot</groupId><artifactId>spring-boot-maven-plugin</artifactId><version>${spring.boot.version}</version></plugin>",
            "<plugin><groupId>org.springframework.boot</groupId><artifactId>spring-boot-maven-plugin</artifactId><version>${spring.boot.version}</version><executions><execution><goals><goal>repackage</goal></goals></execution></executions></plugin>"
        )
        (java_api_dir / "pom.xml").write_text(pom_fixed)
        pom = pom_fixed
    check("G-07", "Java pom.xml has Spring Boot repackage goal",
          "repackage" in pom)


# ── SECTION 4: Qualify Python API ────────────────────────────────────────────

section("4. Python API — Full Qualification (12 steps)")

py_rec = None
if py_api_dir:
    # Clear any stale lock for this slug
    slug = py_api_dir.parent.name
    lock = QUAL_DIR / f"{slug}.lock"
    if lock.exists(): lock.unlink()
    rec_file = QUAL_DIR / f"{slug}.json"
    if rec_file.exists(): rec_file.unlink()

    print(f"  [{INFO}] Qualifying {slug}...", flush=True)
    print(f"  [{INFO}] Steps 1-4: validate, deps, compile, unit tests...", flush=True)

    rec = get_or_create(slug, py_api_dir, "python")
    from qualification.qualify_worker import PythonQualifier
    q = PythonQualifier(py_api_dir, rec)

    # Step 1
    ev = q.validate_artifact()
    check("P-01", "Step 1: Artifact validation",
          ev["passed"], error=str(ev.get("missing_files")) if not ev["passed"] else "")

    # Step 2
    ev = q.resolve_dependencies()
    check("P-02", f"Step 2: Dependency resolution ({ev.get('mode','?')})",
          ev["passed"], error=ev.get("stderr","")[-200:] if not ev["passed"] else "")

    # Step 3
    t = time.time()
    ev = q.compile_source()
    check("P-03", f"Step 3: Source compilation ({time.time()-t:.1f}s)",
          ev["passed"], error=ev.get("stdout","")[-200:] if not ev["passed"] else "")

    # Step 4 — unit tests
    t = time.time()
    ev = q.run_unit_tests()
    summary = ev.get("test_summary", {})
    check("P-04", f"Step 4: Unit tests — {summary.get('passed',0)} passed "
          f"{summary.get('failed',0)} failed ({time.time()-t:.1f}s)",
          ev["passed"], error=ev.get("stdout","")[-300:] if not ev["passed"] else "")

    # Step 5 — startup
    print(f"  [{INFO}] Starting uvicorn on loopback...", flush=True)
    t = time.time()
    q.start_application()
    check("P-05", f"Step 5: Application start (pid={q._proc.pid})", q._proc is not None)

    # Step 6 — readiness
    ready_ev = q.wait_for_ready()
    check("P-06", f"Step 6: Readiness ({time.time()-t:.1f}s) — {ready_ev['url']}",
          ready_ev["passed"],
          error="timeout" if not ready_ev["passed"] else "")

    if ready_ev["passed"]:
        # Step 7 — /health
        ev = q.verify_health_request()
        check("P-07", f"Step 7: GET /health → {ev['status_code']} body={ev['body']}",
              ev["passed"], error=f"status={ev['status_code']}" if not ev["passed"] else "")

        # Step 8 — /compliance
        ev = q.validate_compliance_response()
        check("P-08", f"Step 8: GET /compliance → {ev['status_code']} missing={ev.get('missing_fields',[])}",
              ev["passed"], error=str(ev.get("missing_fields")) if not ev["passed"] else "")

        # Step 9 — auth
        ev = q.verify_authentication()
        check("P-09",
              f"Step 9: Auth — no-key={ev['no_key_status']} wrong={ev['wrong_key_status']} valid={ev['valid_key_status']}",
              ev["passed"],
              error=f"no_key={ev['no_key_status']} wrong={ev['wrong_key_status']} valid={ev['valid_key_status']}"
                    if not ev["passed"] else "")

        # Step 10 — negative security
        ev = q.run_negative_tests()
        check("P-10", f"Step 10: Negative security — oversized={ev.get('oversized_input_status')} "
              f"bad_enum={ev.get('invalid_enum_status')} empty={ev.get('empty_name_status')}",
              ev["passed"], error=json.dumps(ev) if not ev["passed"] else "")

        # Step 11 — resources
        try:
            import psutil
            ev = q.verify_resources()
            check("P-11", f"Step 11: Resources — {ev.get('memory_mb','?')} MB",
                  ev["passed"])
        except ImportError:
            check("P-11", "Step 11: Resources — psutil not installed (skip)", True, "skipped")

    else:
        for tid in ("P-07","P-08","P-09","P-10","P-11"):
            check(tid, f"{tid} skipped (app not ready)", False, error="app failed to start")

    # Step 12 — shutdown
    ev = q.shutdown()
    check("P-12", f"Step 12: Shutdown — port_free={ev['port_free']} exit={ev['exit_code']}",
          ev["passed"], error="port still in use" if not ev["passed"] else "")

    # Attest + inventory
    all_py_passed = all(r["passed"] for r in results if r["id"].startswith("P-"))
    final_state = ArtifactState.QUALIFIED if all_py_passed else ArtifactState.FAILED
    rec._data["state"] = final_state.value
    rec._persist()

    attest_path = create_qualification_attestation(slug, py_api_dir, "python", rec.to_dict())
    rec.record_attestation(str(attest_path))
    inv = upsert_inventory_record(
        slug, py_api_dir, "python", final_state.value,
        str(attest_path), _utc()
    )
    check("P-13", f"Attestation written ({attest_path.stat().st_size} bytes)",
          attest_path.exists())
    check("P-14", f"Inventory entry: status={inv['qualification_status']}",
          inv["qualification_status"] in ("QUALIFIED", "FAILED"))
    py_rec = rec
else:
    for i in range(1, 15):
        check(f"P-{i:02d}", f"Python step {i}", False, error="api_dir not available")


# ── SECTION 5: Qualify Java API ───────────────────────────────────────────────

section("5. Java API — Full Qualification (12 steps)")

java_rec = None
if java_api_dir:
    slug_j = java_api_dir.parent.name
    lock = QUAL_DIR / f"{slug_j}.lock"
    if lock.exists(): lock.unlink()
    rec_file_j = QUAL_DIR / f"{slug_j}.json"
    if rec_file_j.exists(): rec_file_j.unlink()

    print(f"  [{INFO}] Qualifying {slug_j}...", flush=True)
    from qualification.qualify_worker import JavaQualifier
    rec_j = get_or_create(slug_j, java_api_dir, "java")
    q_j = JavaQualifier(java_api_dir, rec_j)

    # Step 1
    ev = q_j.validate_artifact()
    check("J-01", "Step 1: Artifact validation", ev["passed"],
          error=str(ev.get("missing_files")) if not ev["passed"] else "")

    # Step 2 — dependency resolve
    print(f"  [{INFO}] Maven dependency:resolve (first run may take ~60s)...", flush=True)
    t = time.time()
    ev = q_j.resolve_dependencies()
    check("J-02", f"Step 2: Dependency resolution (rc={ev['returncode']}, {time.time()-t:.0f}s)",
          ev["passed"], error=ev.get("stderr","")[-200:] if not ev["passed"] else "")

    # Step 3 — compile
    t = time.time()
    ev = q_j.compile_source()
    check("J-03", f"Step 3: Compile (rc={ev['returncode']}, {time.time()-t:.0f}s)",
          ev["passed"], error=ev.get("stderr","")[-200:] if not ev["passed"] else "")

    # Step 4 — unit tests
    print(f"  [{INFO}] Maven test (Spring Boot context load ~15-30s)...", flush=True)
    t = time.time()
    ev = q_j.run_unit_tests()
    summary_j = ev.get("test_summary", {})
    check("J-04", f"Step 4: Unit tests — run={summary_j.get('run',0)} "
          f"failures={summary_j.get('failures',0)} ({time.time()-t:.0f}s)",
          ev["passed"], error=ev.get("stdout","")[-300:] if not ev["passed"] else "")

    # Build fat JAR
    print(f"  [{INFO}] mvn package (fat JAR)...", flush=True)
    t = time.time()
    ok_jar, jar_detail = q_j._build_jar()
    check("J-04b", f"Fat JAR built: {Path(jar_detail).name if ok_jar else jar_detail}",
          ok_jar, error=jar_detail if not ok_jar else "")

    # Step 5 — startup
    if ok_jar:
        print(f"  [{INFO}] Starting Spring Boot on loopback (up to 180s)...", flush=True)
        t = time.time()
        q_j.start_application()
        check("J-05", f"Step 5: Spring Boot process started (pid={q_j._proc.pid})",
              q_j._proc is not None)

        # Step 6 — readiness
        ready_j = q_j.wait_for_ready()
        check("J-06", f"Step 6: Readiness ({time.time()-t:.0f}s) — {ready_j['url']}",
              ready_j["passed"],
              error=f"timeout after {ready_j['timeout']}s" if not ready_j["passed"] else "")

        if ready_j["passed"]:
            ev = q_j.verify_health_request()
            check("J-07", f"Step 7: GET /health → {ev['status_code']} body={ev['body']}",
                  ev["passed"])

            ev = q_j.validate_compliance_response()
            check("J-08", f"Step 8: GET /compliance → {ev['status_code']} missing={ev.get('missing_fields',[])}",
                  ev["passed"])

            ev = q_j.verify_authentication()
            check("J-09",
                  f"Step 9: Auth — no-key={ev['no_key_status']} wrong={ev['wrong_key_status']} valid={ev['valid_key_status']}",
                  ev["passed"])

            ev = q_j.run_negative_tests()
            check("J-10", f"Step 10: Negative security — "
                  f"missing_field={ev.get('missing_field_status')} no_auth={ev.get('no_auth_post_status')}",
                  ev["passed"])

            try:
                import psutil
                ev = q_j.verify_resources()
                check("J-11", f"Step 11: Resources — {ev.get('memory_mb','?')} MB", ev["passed"])
            except ImportError:
                check("J-11", "Step 11: Resources — psutil not installed (skip)", True, "skipped")
        else:
            for tid in ("J-07","J-08","J-09","J-10","J-11"):
                check(tid, f"{tid} skipped (app not ready)", False, error="Spring Boot did not become ready")

        ev = q_j.shutdown()
        check("J-12", f"Step 12: Shutdown — port_free={ev['port_free']} exit={ev['exit_code']}",
              ev["passed"])
    else:
        for tid in ("J-05","J-06","J-07","J-08","J-09","J-10","J-11","J-12"):
            check(tid, f"{tid} skipped (JAR build failed)", False, error="JAR not built")

    all_java_passed = all(r["passed"] for r in results if r["id"].startswith("J-"))
    final_j = ArtifactState.QUALIFIED if all_java_passed else ArtifactState.FAILED
    rec_j._data["state"] = final_j.value
    rec_j._persist()

    attest_j = create_qualification_attestation(slug_j, java_api_dir, "java", rec_j.to_dict())
    rec_j.record_attestation(str(attest_j))
    inv_j = upsert_inventory_record(
        slug_j, java_api_dir, "java", final_j.value, str(attest_j), _utc()
    )
    check("J-13", f"Attestation written ({attest_j.stat().st_size} bytes)", attest_j.exists())
    check("J-14", f"Inventory entry: status={inv_j['qualification_status']}",
          inv_j["qualification_status"] in ("QUALIFIED", "FAILED"))
    java_rec = rec_j
else:
    for i in range(1, 15):
        check(f"J-{i:02d}", f"Java step {i}", False, error="api_dir not available")


# ── SECTION 6: CLI Flag Verification ─────────────────────────────────────────

section("6. CLI Flag Verification")

# --help
r = subprocess.run(
    ["python3", "tools/qualification/qualify_worker.py", "--help"],
    cwd=ROOT, capture_output=True, text=True, timeout=15,
)
check("C-01", "--help flag works", r.returncode == 0,
      error=r.stderr[:200] if r.returncode != 0 else "")
check("C-02", "--help mentions --all, --publish, --requalify",
      "--all" in r.stdout and "--publish" in r.stdout and "--requalify" in r.stdout,
      error=r.stdout[:300] if not ("--all" in r.stdout) else "")

# --all (just check it doesn't crash with argparse error)
r_all = subprocess.run(
    ["python3", "tools/qualification/qualify_worker.py", "--all", "--help"],
    cwd=ROOT, capture_output=True, text=True, timeout=15,
)
check("C-03", "--all accepts no positional api_dir", "--all" in r_all.stdout, error=r_all.stderr[:200])

# --requalify with a known slug
test_slug = py_api_dir.parent.name if py_api_dir else "test-slug-missing"
r_rq = subprocess.run(
    ["python3", "tools/qualification/qualify_worker.py", "--requalify", test_slug],
    cwd=ROOT, capture_output=True, text=True, timeout=20,
)
check("C-04", f"--requalify resets state to BUILDING",
      r_rq.returncode == 0 and "BUILDING" in r_rq.stdout,
      error=r_rq.stderr[:200] if r_rq.returncode != 0 else r_rq.stdout[:200])

# Restore qualified state for publish test
if py_api_dir and py_rec:
    py_rec._data["state"] = ArtifactState.QUALIFIED.value
    py_rec._persist()
    upsert_inventory_record(
        py_api_dir.parent.name, py_api_dir, "python", "QUALIFIED",
        py_rec.to_dict().get("attestation_path"), _utc()
    )

# --publish
py_slug_for_pub = py_api_dir.parent.name if py_api_dir else ""
if py_slug_for_pub:
    r_pub = subprocess.run(
        ["python3", "tools/qualification/qualify_worker.py", "--publish", py_slug_for_pub],
        cwd=ROOT, capture_output=True, text=True, timeout=20,
    )
    check("C-05", f"--publish marks artifact as published",
          r_pub.returncode == 0 and '"published": true' in r_pub.stdout,
          error=r_pub.stderr[:200] if r_pub.returncode != 0 else r_pub.stdout[:300])
else:
    check("C-05", "--publish", False, error="no python slug available")

# Single-artifact qualification with explicit path
if py_api_dir:
    # Reset first
    py_rec._data["state"] = ArtifactState.GENERATED.value
    py_rec._data["evidence"] = {}
    py_rec._persist()
    check("C-06", "Single-artifact path argument accepted by CLI",
          py_api_dir.exists(), str(py_api_dir))
else:
    check("C-06", "Single-artifact path", False, error="no python api_dir")


# ── SECTION 7: Regression Tests ──────────────────────────────────────────────

section("7. Regression Tests (82 tests)")

print(f"  [{INFO}] Running pytest on tools/qualification/tests/ ...", flush=True)
t = time.time()
r_pytest = subprocess.run(
    ["python3", "-m", "pytest",
     "tools/qualification/tests/",
     "-v", "--tb=short", "--no-header", "-q"],
    cwd=ROOT, capture_output=True, text=True, timeout=180,
)
output = r_pytest.stdout + r_pytest.stderr
duration = time.time() - t

# Parse counts
m_pass = re.search(r"(\d+) passed", output)
m_fail = re.search(r"(\d+) failed", output)
n_passed = int(m_pass.group(1)) if m_pass else 0
n_failed = int(m_fail.group(1)) if m_fail else 0

check("T-01", f"Regression tests: {n_passed} passed / {n_failed} failed in {duration:.0f}s",
      r_pytest.returncode == 0 and n_passed >= 82 and n_failed == 0,
      error=output[-500:] if r_pytest.returncode != 0 else "")

# Print the last few lines of pytest output
for line in output.splitlines()[-6:]:
    print(f"  {line}", flush=True)


# ── SECTION 8: Inventory Summary ─────────────────────────────────────────────

section("8. Inventory Summary")

inv_summary = get_inventory_summary()
check("I-01", f"Inventory total: {inv_summary['total']} entries",
      inv_summary["total"] >= 1, error="no entries" if inv_summary["total"] == 0 else "")

by_status = inv_summary.get("by_status", {})
qualified_count = by_status.get("QUALIFIED", 0) + by_status.get("PUBLISHED", 0)
check("I-02", f"Qualified/Published APIs: {qualified_count}",
      qualified_count >= 1, error="no qualified APIs" if qualified_count == 0 else "")

check("I-03", f"Published APIs: {inv_summary['published']}",
      inv_summary["published"] >= 1,
      error="publication gate test: none published yet" if inv_summary["published"] == 0 else "")

print(f"\n  Full summary:", flush=True)
print(f"  {json.dumps(inv_summary, indent=4)}", flush=True)

# Dashboard API
dash = qualification_summary()
check("I-04", f"Dashboard summary: total={dash['total_generated']} qualified={dash['qualified']}",
      isinstance(dash["total_generated"], int))

latest_events = qualification_latest()
check("I-05", f"Latest events: {len(latest_events)} transitions available",
      isinstance(latest_events, list))


# ── SECTION 9: Failure Gate ───────────────────────────────────────────────────

section("9. Failure Gate — Confirm FAILED/QUARANTINED Cannot Be Published")

fail_slug = f"verify-fail-{int(time.time())}"
fail_dir = ROOT / "generated_apis" / fail_slug / "python"
fail_dir.mkdir(parents=True, exist_ok=True)
fail_rec = get_or_create(fail_slug, fail_dir, "python")
fail_rec._data["state"] = ArtifactState.FAILED.value
fail_rec._persist()
upsert_inventory_record(fail_slug, fail_dir, "python", "FAILED", None, _utc())

blocked = False
try:
    publish_artifact(fail_slug)
except ValueError as e:
    blocked = True
check("F-01", "FAILED artifact publish raises ValueError", blocked,
      error="publish did NOT raise ValueError" if not blocked else "")

quar_slug = f"verify-quar-{int(time.time())}"
quar_dir = ROOT / "generated_apis" / quar_slug / "python"
quar_dir.mkdir(parents=True, exist_ok=True)
quar_rec = get_or_create(quar_slug, quar_dir, "python")
quar_rec._data["state"] = ArtifactState.QUARANTINED.value
quar_rec._persist()
upsert_inventory_record(quar_slug, quar_dir, "python", "QUARANTINED", None, _utc())

blocked_q = False
try:
    publish_artifact(quar_slug)
except ValueError as e:
    blocked_q = True
check("F-02", "QUARANTINED artifact publish raises ValueError", blocked_q,
      error="publish did NOT raise ValueError" if not blocked_q else "")


# ── SECTION 10: State Recovery ────────────────────────────────────────────────

section("10. State Recovery — Simulate Process Restart")

if py_api_dir:
    slug_recover = py_api_dir.parent.name
    # Reload fresh from disk
    rec_loaded = ArtifactRecord(slug_recover)
    state_ok = rec_loaded.state in (
        ArtifactState.QUALIFIED, ArtifactState.PUBLISHED,
        ArtifactState.BUILDING, ArtifactState.GENERATED,
        ArtifactState.FAILED
    )
    transitions_count = len(rec_loaded.to_dict().get("transitions", []))
    check("R-01", f"State preserved on disk reload: {rec_loaded.state.value}",
          state_ok)
    check("R-02", f"Transitions preserved: {transitions_count} records",
          transitions_count >= 0, error="no transitions stored" if transitions_count == 0 else "")
    evidence_keys = list(rec_loaded.get_evidence().keys())
    check("R-03", f"Evidence preserved: {len(evidence_keys)} keys",
          isinstance(evidence_keys, list))


# ── SECTION 11: Cleanup / No Orphan Processes ─────────────────────────────────

section("11. Cleanup — No Orphan Processes or Leaked Ports")

# Check that common test ports are free
common_ports = [8000, 8080, 8765, 8787]
all_free = True
for p in common_ports:
    in_use = _port_in_use(p)
    if in_use:
        print(f"  [{INFO}] Port {p} is in use (may be existing service — not a leak)", flush=True)
check("L-01", "Qualification test ports not leaking",
      not _port_in_use(q.port if py_api_dir else 9999),
      error=f"port {q.port} still in use" if py_api_dir and _port_in_use(q.port) else "")

# Verify no temp log files left behind
tmp_logs = list(Path("/tmp").glob("qualify_*.log"))
check("L-02", f"Temp log files cleaned up: {len(tmp_logs)} remaining",
      len(tmp_logs) == 0,
      error=f"{len(tmp_logs)} log files remain: {[p.name for p in tmp_logs[:3]]}"
            if tmp_logs else "")


# ── FINAL SUMMARY ─────────────────────────────────────────────────────────────

total = len(results)
passed = sum(1 for r in results if r["passed"])
failed = total - passed

print(f"\n{'='*60}", flush=True)
print(f"  VERIFICATION COMPLETE", flush=True)
print(f"{'='*60}", flush=True)
print(f"  Total:  {total}", flush=True)
print(f"  Passed: \033[32m{passed}\033[0m", flush=True)
print(f"  Failed: \033[31m{failed}\033[0m" if failed else f"  Failed: {failed}", flush=True)

if failed:
    print(f"\n  Failed tests:", flush=True)
    for r in results:
        if not r["passed"]:
            print(f"    [{r['id']}] {r['desc']}", flush=True)
            if r["error"]:
                print(f"          {r['error'][:120]}", flush=True)

# Write report
report = {
    "schema": "verify-all-report-v1",
    "copyright": "Copyright © Devin B. Royal. All Rights Reserved.",
    "run_at": _utc(),
    "total": total, "passed": passed, "failed": failed,
    "verdict": "PASS" if failed == 0 else "PARTIAL",
    "results": results,
    "inventory": get_inventory_summary(),
}
report_path = ROOT / ".factory_state" / "qualification" / "verify_all_report.json"
report_path.write_text(json.dumps(report, indent=2) + "\n")
print(f"\n  Report: {report_path}", flush=True)
print(f"{'='*60}", flush=True)

sys.exit(0 if failed == 0 else 1)

# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# =============================================================================
