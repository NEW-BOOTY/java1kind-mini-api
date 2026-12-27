#!/usr/bin/env python3
# Copyright © 2026 Devin B. Royal. All Rights Reserved.
"""Staging verification for the factory.db data-access refactor (dbal).

Runs the platform's own operations against one backend and records a
per-operation pass/fail table as JSON:

  runner-venv/bin/python saas/verify_postgres_refactor.py postgres
      -> factory_staging (PostgreSQL) via factory-postgres.env
  runner-venv/bin/python saas/verify_postgres_refactor.py sqlite
      -> a throwaway .backup copy of the live factory.db in /tmp

Test rows are prefixed (tenant slug pgverify-<runid>) and deleted at
the end. The live services and the live factory.db are never touched:
postgres mode writes only to the staging snapshot; sqlite mode writes
only to the /tmp copy. No DSN or credential is printed.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1]
MODE = sys.argv[1] if len(sys.argv) > 1 else "postgres"
RUNID = str(int(time.time()))
SLUG = f"pgverify-{RUNID}"
RESULTS: list[dict] = []
EXTRA: dict = {}


def op(name):
    def deco(fn):
        try:
            detail = fn()
            RESULTS.append({"op": name, "ok": True, "detail": str(detail)})
        except Exception as exc:  # noqa: BLE001 - recorded, not raised
            RESULTS.append(
                {"op": name, "ok": False, "detail": f"{type(exc).__name__}: {exc}"[:400]}
            )
        return fn

    return deco


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    if MODE == "postgres":
        for line in (PLATFORM / "factory-postgres.env").read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ[key.strip()] = value.strip()
        os.environ["FACTORY_DB_BACKEND"] = "postgres"
    elif MODE != "sqlite":
        print(f"unknown mode {MODE!r}")
        return 2
    os.environ.setdefault("GATEWAY_BOOTSTRAP_KEY", "verify-dummy")

    sys.path.insert(0, str(PLATFORM / "api-mini" / "tools"))
    sys.path.insert(0, str(PLATFORM / "saas"))
    import dbal
    import spos

    tmp_db: Path | None = None
    if MODE == "sqlite":
        tmp_db = Path(f"/tmp/factory-regression-{RUNID}.db")
        src = sqlite3.connect(f"file:{spos.DB_PATH}?mode=ro", uri=True)
        dst = sqlite3.connect(tmp_db)
        src.backup(dst)
        dst.close()
        src.close()
        spos.DB_PATH = tmp_db  # module global read at call time

    import customers

    gateway = load_module("gateway_mod", PLATFORM / "api-mini/services/api_gateway/gateway.py")
    server = load_module("server_mod", PLATFORM / "api-mini/services/governance_api/app/server.py")
    if MODE == "sqlite":
        gateway.DB_PATH = tmp_db
        server.DB_PATH = tmp_db

    assert dbal.backend() == MODE or (MODE == "sqlite" and dbal.backend() == "sqlite")

    def counts() -> dict:
        with spos.db() as conn:
            return {
                table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in (
                    "tenants", "api_keys", "usage_events", "entitlements",
                    "stripe_events", "v2_apis", "product_packages", "audit_chain",
                )
            }

    EXTRA["counts_before"] = counts()
    state: dict = {}

    @op("init/schema check (spos.init_db + customers.init_sessions)")
    def _init():
        spos.init_db()
        customers.init_sessions()
        with spos.db() as conn:
            n = conn.execute("SELECT COUNT(*) FROM v2_apis").fetchone()[0]
        assert n == 25, f"v2_apis count {n} != 25"
        return "init_db + init_sessions clean; v2_apis=25"

    @op("create_tenant")
    def _tenant():
        result = spos.create_tenant(f"PGVerify-{RUNID}", plan="starter")
        assert result["tenant"] == SLUG, result
        with spos.db() as conn:
            row = conn.execute("SELECT * FROM tenants WHERE id=?", (SLUG,)).fetchone()
        assert row is not None and row["plan"] == "starter" and row[0] == SLUG
        return f"tenant {SLUG} created (dict + positional row access ok)"

    @op("create_api_key + gateway fac_ validation")
    def _key():
        result = spos.create_api_key(SLUG, "pg-verify-key")
        raw = result["api_key"]
        assert raw.startswith("fac_")
        state["key_id"] = result["key_id"]
        digest = hashlib.sha256(raw.encode()).hexdigest()
        row = gateway.customer_key_lookup(digest)
        assert row is not None and row["tenant_id"] == SLUG and not row["revoked_at"]
        assert gateway.customer_key_lookup("0" * 64) is None
        return "key issued via spos, resolved via gateway.customer_key_lookup; unknown hash -> None"

    @op("gateway usage-event write + read-back")
    def _usage():
        gateway.record_usage(SLUG, state["key_id"], "GET", "/pg-verify", 200)
        with spos.db() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(units), 0) AS total FROM usage_events WHERE tenant_id=?",
                (SLUG,),
            ).fetchone()
        assert row["n"] == 1 and float(row["total"]) == 1.0, dict(row)
        return "1 usage_events row, SUM(units)=1.0"

    @op("governance read path (server.scalar / server.rows)")
    def _gov():
        assert server.scalar("SELECT COUNT(*) FROM v2_apis") == 25
        rows = server.rows("SELECT * FROM tenants WHERE id=?", (SLUG,))
        assert len(rows) == 1 and rows[0]["id"] == SLUG
        return "scalar=25; rows() returned the test tenant as dict"

    @op("entitlement grant + check (customers + gateway hosting check)")
    def _ent():
        assert customers.grant_entitlement(SLUG, "loyalty-points-ledger", "download", source="pgverify") is True
        assert customers.grant_entitlement(SLUG, "loyalty-points-ledger", "download", source="pgverify") is False, "duplicate grant not idempotent"
        assert customers.has_entitlement(SLUG, "loyalty-points-ledger", "download") is True
        assert customers.grant_entitlement(SLUG, "loyalty-points-ledger", "hosting", source="pgverify") is True
        assert gateway.hosting_entitlement(SLUG, "loyalty-points-ledger") is True
        assert customers.revoke_entitlement(SLUG, "loyalty-points-ledger", "hosting") is True
        assert gateway.hosting_entitlement(SLUG, "loyalty-points-ledger") is False
        return "grant True, re-grant False (rowcount idempotency), gateway hosting check True->False after revoke"

    @op("stripe_events idempotency insert (duplicate rejected)")
    def _stripe():
        event_id = f"evt_pgverify_{RUNID}"
        state["event_id"] = event_id
        with spos.db() as conn:
            first = conn.execute(
                "INSERT OR IGNORE INTO stripe_events(event_id, type, payload_hash, processed_at) VALUES (?, ?, ?, ?)",
                (event_id, "checkout.session.completed", "ab" * 32, spos.utc_now()),
            ).rowcount
            second = conn.execute(
                "INSERT OR IGNORE INTO stripe_events(event_id, type, payload_hash, processed_at) VALUES (?, ?, ?, ?)",
                (event_id, "checkout.session.completed", "ab" * 32, spos.utc_now()),
            ).rowcount
            n = conn.execute("SELECT COUNT(*) FROM stripe_events WHERE event_id=?", (event_id,)).fetchone()[0]
        assert (first, second, n) == (1, 0, 1), (first, second, n)
        return "first insert rowcount=1, duplicate rowcount=0, exactly 1 row"

    @op("PRAGMA table_info translation (customers column check)")
    def _pragma():
        with spos.db() as conn:
            cols = [r[1] for r in conn.execute("PRAGMA table_info(entitlements)")]
        assert "stripe_subscription_id" in cols and "tenant_id" in cols, cols
        return f"entitlements columns via r[1]: {cols}"

    @op("INSERT OR REPLACE translation (gateway_policies upsert)")
    def _replace():
        pid = f"pgverify-{RUNID}"
        state["policy_id"] = pid
        with spos.db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO gateway_policies(id, name, path, checksum, active, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (pid, "pgverify", "/tmp/pgverify", "sum1", 1, spos.utc_now()),
            )
            conn.execute(
                "INSERT OR REPLACE INTO gateway_policies(id, name, path, checksum, active, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (pid, "pgverify", "/tmp/pgverify", "sum2", 1, spos.utc_now()),
            )
            rows = conn.execute("SELECT checksum FROM gateway_policies WHERE id=?", (pid,)).fetchall()
        assert len(rows) == 1 and rows[0]["checksum"] == "sum2", rows
        return "two REPLACE inserts -> one row, checksum=sum2"

    @op("v2_apis read (spec_hash cross-check)")
    def _v2():
        with spos.db() as conn:
            row = conn.execute(
                "SELECT spec_hash FROM v2_apis WHERE slug='loyalty-points-ledger'"
            ).fetchone()
        assert row and row["spec_hash"]
        EXTRA["spec_hash"] = row["spec_hash"]
        return f"loyalty-points-ledger spec_hash={row['spec_hash'][:16]}…"

    @op("product_packages read")
    def _pkg():
        with spos.db() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM product_packages").fetchone()
            latest = conn.execute(
                "SELECT module, checksum FROM product_packages ORDER BY created_at DESC LIMIT 1").fetchone()
        assert row["n"] > 0 and latest["checksum"]
        return f"product_packages={row['n']}, latest module={latest['module']}"

    @op("audit chain append + verify (BIGSERIAL sequence path)")
    def _audit():
        spos.audit("pgverify-probe", SLUG, {"run": RUNID}, actor="pg-verify")
        result = spos.verify_audit_chain()
        assert result["status"] == "valid", result
        return f"chain valid, {result['events_checked']} events checked"

    # ── cleanup of every test row ──────────────────────────────────────
    cleanup_detail = ""
    try:
        with spos.db() as conn:
            conn.execute("DELETE FROM api_keys WHERE tenant_id=?", (SLUG,))
            conn.execute("DELETE FROM usage_events WHERE tenant_id=?", (SLUG,))
            conn.execute("DELETE FROM entitlements WHERE tenant_id=?", (SLUG,))
            conn.execute("DELETE FROM stripe_events WHERE event_id=?", (state.get("event_id", ""),))
            conn.execute("DELETE FROM gateway_policies WHERE id=?", (state.get("policy_id", ""),))
            conn.execute("DELETE FROM audit_chain WHERE payload LIKE ?", (f"%{SLUG}%",))
            conn.execute("DELETE FROM audit_logs WHERE target=?", (SLUG,))
            conn.execute("DELETE FROM tenants WHERE id=?", (SLUG,))
        chain = spos.verify_audit_chain()
        EXTRA["counts_after_cleanup"] = counts()
        cleanup_detail = f"test rows deleted; audit chain still {chain['status']} after tail cleanup"
    except Exception as exc:  # noqa: BLE001
        cleanup_detail = f"CLEANUP FAILED: {type(exc).__name__}: {exc}"
    EXTRA["cleanup"] = cleanup_detail

    if tmp_db is not None:
        tmp_db.unlink(missing_ok=True)

    payload = {"mode": MODE, "runid": RUNID, "ops": RESULTS, **EXTRA}
    print(json.dumps(payload, indent=2))
    return 0 if all(r["ok"] for r in RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())

# Copyright © Devin B. Royal. All Rights Reserved.
