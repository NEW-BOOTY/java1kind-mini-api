#!/usr/bin/env python3
# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# JAVA1KIND™ — Targeted Java API Qualification Script
# Runs all 12 qualification steps on a single Java API with full evidence output.
# =============================================================================
from __future__ import annotations

import json
import os
import shutil
import socket
import sys
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from qualification.qualify_worker import (
    JavaQualifier, _http_get, _http_post,
    _extract_base_path_java,
)
from qualification.states import get_or_create, QUAL_DIR, ArtifactState
from qualification.attestation import create_qualification_attestation
from qualification.inventory import upsert_inventory_record, publish_artifact, get_inventory_summary

PASS = "\033[32mPASS\033[0m"
FAIL = "\033[31mFAIL\033[0m"
INFO = "\033[36mINFO\033[0m"

results: list[dict] = []


def chk(tid: str, desc: str, ok: bool, err: str = "") -> bool:
    status = PASS if ok else FAIL
    print(f"  [{status}] {tid}: {desc}", flush=True)
    if not ok and err:
        print(f"         -> {err[:200]}", flush=True)
    results.append({"id": tid, "passed": ok, "desc": desc, "error": err})
    return ok


def _utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_java_qualification(api_dir: Path) -> dict:
    slug = api_dir.parent.name

    print(f"\n{'='*64}", flush=True)
    print(f"  Java API Full Qualification", flush=True)
    print(f"  {slug}", flush=True)
    print(f"{'='*64}", flush=True)

    # ── Pre-flight: ensure repackage goal, clean stale artifacts ─────────────
    pom_path = api_dir / "pom.xml"
    pom = pom_path.read_text(encoding="utf-8")
    if "repackage" not in pom:
        pom = pom.replace(
            "<plugin><groupId>org.springframework.boot</groupId>"
            "<artifactId>spring-boot-maven-plugin</artifactId>"
            "<version>${spring.boot.version}</version></plugin>",
            "<plugin><groupId>org.springframework.boot</groupId>"
            "<artifactId>spring-boot-maven-plugin</artifactId>"
            "<version>${spring.boot.version}</version>"
            "<executions><execution><goals><goal>repackage</goal>"
            "</goals></execution></executions></plugin>",
        )
        pom_path.write_text(pom, encoding="utf-8")
        print(f"  [{INFO}] pom.xml patched with repackage goal", flush=True)
    else:
        print(f"  [{INFO}] pom.xml already has repackage goal ✓", flush=True)

    target = api_dir / "target"
    if target.exists():
        shutil.rmtree(target)
        print(f"  [{INFO}] Cleared stale target/ directory", flush=True)

    # Clean stale qualification record
    for f in [QUAL_DIR / f"{slug}.json", QUAL_DIR / f"{slug}.lock"]:
        if f.exists():
            f.unlink()

    chk("J-00", f"API directory: {slug}", api_dir.exists())

    rec = get_or_create(slug, api_dir, "java")
    q = JavaQualifier(api_dir, rec)

    # ── Step 1: Artifact validation ───────────────────────────────────────────
    ev = q.validate_artifact()
    chk("J-01", f"Step 1: Artifact validation — missing={ev['missing_files']}",
        ev["passed"], str(ev.get("missing_files")) if not ev["passed"] else "")

    # ── Step 2: Dependency resolution ─────────────────────────────────────────
    print(f"  [{INFO}] mvn dependency:resolve ...", flush=True)
    t = time.time()
    ev = q.resolve_dependencies()
    chk("J-02", f"Step 2: Dependency resolve  rc={ev['returncode']}  {time.time()-t:.0f}s",
        ev["passed"], ev.get("stderr", "")[-300:] if not ev["passed"] else "")

    # ── Step 3: Compile ───────────────────────────────────────────────────────
    t = time.time()
    ev = q.compile_source()
    chk("J-03", f"Step 3: Compile  rc={ev['returncode']}  {time.time()-t:.0f}s",
        ev["passed"], ev.get("stderr", "")[-300:] if not ev["passed"] else "")

    # ── Step 4: Unit tests ────────────────────────────────────────────────────
    print(f"  [{INFO}] mvn test (Spring Boot context load ~20-30s) ...", flush=True)
    t = time.time()
    ev = q.run_unit_tests()
    s = ev.get("test_summary", {})
    chk("J-04", f"Step 4: Unit tests  run={s.get('run',0)} failures={s.get('failures',0)} errors={s.get('errors',0)}  {time.time()-t:.0f}s",
        ev["passed"], ev.get("stdout", "")[-300:] if not ev["passed"] else "")

    # ── Build fat JAR ─────────────────────────────────────────────────────────
    print(f"  [{INFO}] mvn package -DskipTests (fat JAR with repackage goal) ...", flush=True)
    t = time.time()
    ok_jar, jar_detail = q._build_jar()
    jar_name = Path(jar_detail).name if ok_jar else jar_detail
    chk("J-04b", f"Fat JAR built  {time.time()-t:.0f}s  {jar_name}", ok_jar,
        jar_detail if not ok_jar else "")

    if ok_jar:
        # Verify Main-Class in MANIFEST.MF
        try:
            with zipfile.ZipFile(jar_detail) as zf:
                mf = zf.read("META-INF/MANIFEST.MF").decode("utf-8", errors="replace")
            has_main = "Main-Class" in mf or "Start-Class" in mf
            main_lines = [l for l in mf.splitlines() if "Main-Class" in l or "Start-Class" in l]
        except Exception as exc:
            has_main = False
            main_lines = [str(exc)]
        chk("J-04c", f"JAR MANIFEST.MF has Main-Class/Start-Class: {main_lines}",
            has_main, "No Main-Class in MANIFEST.MF — fat JAR not correctly built" if not has_main else "")

    # ── Step 5: Startup ───────────────────────────────────────────────────────
    if ok_jar and has_main:
        print(f"  [{INFO}] Starting Spring Boot on loopback (180s readiness timeout) ...", flush=True)
        t_start = time.time()
        ok_start = q.start_application()
        chk("J-05", f"Step 5: Process started  pid={q._proc.pid if q._proc else None}", ok_start)

        # ── Step 6: Readiness ─────────────────────────────────────────────────
        ready_ev = q.wait_for_ready()
        elapsed = time.time() - t_start
        chk("J-06", f"Step 6: Readiness  {elapsed:.0f}s  url={ready_ev['url']}",
            ready_ev["passed"],
            f"Timed out after {ready_ev['timeout']}s — Spring Boot never reached /health" if not ready_ev["passed"] else "")

        if ready_ev["passed"]:
            # ── Step 7: /health ───────────────────────────────────────────────
            ev7 = q.verify_health_request()
            chk("J-07", f"Step 7: GET /health -> {ev7['status_code']}  body={ev7['body']}",
                ev7["passed"], f"status={ev7['status_code']}" if not ev7["passed"] else "")

            # ── Step 8: /compliance ───────────────────────────────────────────
            ev8 = q.validate_compliance_response()
            chk("J-08", f"Step 8: GET /compliance -> {ev8['status_code']}  missing={ev8.get('missing_fields',[])}",
                ev8["passed"], str(ev8.get("missing_fields")) if not ev8["passed"] else "")

            # ── Step 9: Auth ──────────────────────────────────────────────────
            ev9 = q.verify_authentication()
            chk("J-09",
                f"Step 9: Auth  no-key={ev9['no_key_status']}  wrong={ev9['wrong_key_status']}  valid={ev9['valid_key_status']}"
                f"\n              url={ev9.get('items_url', '?')}",
                ev9["passed"],
                f"no_key={ev9['no_key_status']} wrong={ev9['wrong_key_status']} valid={ev9['valid_key_status']}"
                if not ev9["passed"] else "")

            # ── Step 10: Negative security ────────────────────────────────────
            ev10 = q.run_negative_tests()
            chk("J-10",
                f"Step 10: Negative  missing_field={ev10.get('missing_field_status')}  no_auth={ev10.get('no_auth_post_status')}",
                ev10["passed"],
                json.dumps({k: v for k, v in ev10.items() if k != "step"}) if not ev10["passed"] else "")

            # ── Step 11: Resources ────────────────────────────────────────────
            try:
                import psutil
                ev11 = q.verify_resources()
                chk("J-11", f"Step 11: Resources  mem={ev11.get('memory_mb')}MB  cpu={ev11.get('cpu_pct')}%",
                    ev11["passed"])
            except ImportError:
                chk("J-11", "Step 11: Resources — psutil not installed (skip, non-blocking)", True, "skipped")

        else:
            for tid in ("J-07", "J-08", "J-09", "J-10", "J-11"):
                chk(tid, f"{tid} skipped — Spring Boot not ready", False, "readiness timeout")

        # ── Step 12: Shutdown ─────────────────────────────────────────────────
        ev12 = q.shutdown()
        chk("J-12", f"Step 12: Shutdown  port_free={ev12['port_free']}  exit_code={ev12['exit_code']}",
            ev12["passed"], "Port still in use after stop" if not ev12["passed"] else "")

    else:
        reason = "JAR build failed" if not ok_jar else "JAR missing Main-Class"
        for tid in ("J-05", "J-06", "J-07", "J-08", "J-09", "J-10", "J-11", "J-12"):
            chk(tid, f"{tid} skipped — {reason}", False, reason)

    # ── Attestation + Inventory ───────────────────────────────────────────────
    all_passed = all(r["passed"] for r in results)
    final_state = ArtifactState.QUALIFIED if all_passed else ArtifactState.FAILED
    rec._data["state"] = final_state.value
    rec._persist()

    attest_path = create_qualification_attestation(slug, api_dir, "java", rec.to_dict())
    rec.record_attestation(str(attest_path))
    inv = upsert_inventory_record(
        slug, api_dir, "java", final_state.value, str(attest_path), _utc()
    )
    chk("J-13", f"Attestation written  {attest_path.stat().st_size} bytes  {attest_path.name}",
        attest_path.exists())
    chk("J-14", f"Inventory entry  status={inv['qualification_status']}",
        inv["qualification_status"] == "QUALIFIED",
        f"status={inv['qualification_status']}" if inv["qualification_status"] != "QUALIFIED" else "")

    # ── Summary ───────────────────────────────────────────────────────────────
    passed = sum(1 for r in results if r["passed"])
    failed = len(results) - passed

    print(f"\n{'='*64}", flush=True)
    print(f"  RESULT: {passed}/{len(results)} steps PASS  |  {failed} FAIL", flush=True)
    if failed:
        print(f"\n  Failed steps:", flush=True)
        for r in results:
            if not r["passed"]:
                print(f"    [{r['id']}] {r['desc']}", flush=True)
                if r["error"]:
                    print(f"           {r['error'][:160]}", flush=True)
    print(f"{'='*64}", flush=True)

    # Inventory summary
    inv_sum = get_inventory_summary()
    print(f"\n  Inventory: {json.dumps(inv_sum, indent=4)}", flush=True)

    return {"passed": passed, "failed": failed, "state": final_state.value, "slug": slug}


if __name__ == "__main__":
    api_dir_arg = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else \
        ROOT / "generated_apis/raven-litigation-mandate-authorization-1792092521-6fb9f6/java"
    result = run_java_qualification(api_dir_arg)
    sys.exit(0 if result["failed"] == 0 else 1)

# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# =============================================================================
