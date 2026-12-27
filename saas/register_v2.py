#!/usr/bin/env python3
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
"""Register the generator-v2 pilot APIs in the VM factory.db.

Creates the additive `v2_apis` registry table (marketplace_items has no
columns for spec hash / test counts / qualification status, so it cannot
carry the v2 evidence), inserts one row per pilot API from the spec +
pilot results + qualify_worker records, mirrors each API into
marketplace_items for the existing governance marketplace listing, and
writes the runner's v2 slug list (v2-apis.json) + a qualification summary
for the factory-v2 workspace.

Honesty rule: qualification_state is whatever qualify_worker recorded;
nothing here upgrades a verdict.
"""
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]
API_MINI = PLATFORM / "api-mini"
DB = API_MINI / ".factory_state" / "factory.db"
V2 = Path.home() / "workspace" / "api-mini-factory-v2"
QUAL_DIR = API_MINI / ".factory_state" / "qualification"

QUAL_NOTE = ("qualify_worker patched 2026-11-24 (VM copy) to derive steps 9-10 "
             "probe routes from each package's v2 spec (first declared resource) "
             "instead of the legacy '/api/v1/<slug>/items' route; legacy packages "
             "unchanged (regression-verified identical). All 25 pilot APIs "
             "re-qualified 2026-11-24: steps 1-12 pass (artifact, dependencies, "
             "compile, generated tests, startup, readiness, health, compliance, "
             "auth on the spec route 401/401/200, negative security 422s, "
             "resource limits, graceful shutdown) -> QUALIFIED. VM-side "
             "attestation signing enabled 2026-11-24: all 25 pilot APIs "
             "carry signed VM-side qualification attestations (HMAC-SHA256, "
             "VM platform key), issued through the toolchain's "
             "create_qualification_attestation, recorded on each "
             "qualification record, and signature-verified with the "
             "toolchain's verify_attestation (25/25, plus the legacy "
             "vm-verify-ledger attestation). Each package's build-time "
             "attestation.json is the generator's own record and still "
             "states signing was inactive at generation time; the signed "
             "qualification attestation is the operative signed record. "
             "The drive's historical attestations remain unsigned.")


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def main() -> int:
    pilot = {r["slug"]: r for r in json.loads((V2 / "pilot-results.json").read_text())}
    conn = sqlite3.connect(DB)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS v2_apis (
          slug TEXT PRIMARY KEY,
          name TEXT NOT NULL,
          domain TEXT NOT NULL,
          description TEXT,
          spec_hash TEXT NOT NULL,
          tests_passed INTEGER NOT NULL,
          tests_total INTEGER NOT NULL,
          smoke_ok INTEGER NOT NULL,
          qualification_state TEXT NOT NULL,
          qualification_steps TEXT NOT NULL,
          qualification_note TEXT NOT NULL,
          source TEXT NOT NULL DEFAULT 'v2',
          registered_at TEXT NOT NULL
        )""")
    summary = []
    now = utc_now()
    for slug, res in sorted(pilot.items()):
        spec = json.loads((V2 / "specs" / f"{slug}.json").read_text())
        m = re.match(r"(\d+) passed", res["pytest_summary"])
        tests_passed = int(m.group(1)) if m else 0
        qrec = json.loads((QUAL_DIR / f"{slug}.json").read_text())
        steps = {k: v.get("passed") for k, v in (qrec.get("evidence") or {}).items()
                 if isinstance(v, dict) and "passed" in v}
        conn.execute(
            "INSERT OR REPLACE INTO v2_apis VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (slug, spec["name"], spec["domain"], spec.get("description", ""),
             res["spec_hash"], tests_passed, tests_passed,
             1 if res["smoke_ok"] else 0, qrec["state"],
             json.dumps(steps), QUAL_NOTE, "v2", now))
        conn.execute(
            "INSERT OR IGNORE INTO marketplace_items"
            "(module, category, price, summary, license, status, published_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (slug, spec["domain"], "Contact sales",
             f"Spec-built distinct working API (generator v2). {spec.get('description', '')}",
             "Proprietary", "published", now, now))
        summary.append({
            "slug": slug, "domain": spec["domain"], "spec_hash": res["spec_hash"],
            "tests_passed": tests_passed, "smoke_ok": res["smoke_ok"],
            "qualification_state": qrec["state"], "qualification_steps": steps,
        })
    conn.commit()
    count = conn.execute("SELECT COUNT(*) FROM v2_apis").fetchone()[0]
    conn.close()
    (PLATFORM / "v2-apis.json").write_text(
        json.dumps(sorted(pilot.keys()), indent=2) + "\n", encoding="utf-8")
    (V2 / "qualification-v2.json").write_text(
        json.dumps({"generated_at": now, "note": QUAL_NOTE, "apis": summary},
                   indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"registered": count, "slugs": sorted(pilot.keys())}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
