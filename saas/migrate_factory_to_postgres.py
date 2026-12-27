# Copyright © 2026 Devin B. Royal. All Rights Reserved.
"""Migrate a COPY of the API-mini factory.db (SQLite) to PostgreSQL.

Staging-verification tool for the Postgres cutover (see
POSTGRES-CUTOVER-PLAN.md). It never touches the live factory.db: the
caller passes a snapshot made with `sqlite3 factory.db ".backup copy.db"`.

Schema translation is driven by SQLite PRAGMA introspection
(table_info / foreign_key_list / index_list), not DDL string surgery:
- TEXT -> TEXT, INTEGER -> BIGINT, REAL -> DOUBLE PRECISION, other -> TEXT
- INTEGER PRIMARY KEY AUTOINCREMENT -> BIGSERIAL (values copied
  explicitly; the sequence is reset to MAX(id) afterwards)
- NOT NULL, literal DEFAULTs, UNIQUE constraints (index origin 'u'),
  FOREIGN KEYs and CHECK expressions (extracted from the stored DDL)
  are carried over.
Rows are copied in foreign-key topological order and verified:
per-table row counts plus exact spot checks on api_keys.key_hash,
one entitlements row, stripe_events idempotency key and a v2_apis
spec hash.

Target URL comes from FACTORY_DATABASE_URL (load the 0600 env file);
it is never printed. Refuses to write into non-empty target tables
unless --recreate is given (staging databases only).

Usage:
    runner-venv/bin/python migrate_factory_to_postgres.py \
        --source /tmp/factory-staging-copy.db [--recreate]

Copyright © 2026 Devin B. Royal. All Rights Reserved.
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys

import psycopg
from psycopg import sql

TYPE_MAP = {"TEXT": "TEXT", "INTEGER": "BIGINT", "REAL": "DOUBLE PRECISION",
            "BLOB": "BYTEA", "NUMERIC": "NUMERIC"}


def extract_checks(ddl: str) -> list[str]:
    """Pull every CHECK ( ... ) expression out of a CREATE TABLE body."""
    checks: list[str] = []
    for m in re.finditer(r"CHECK\s*\(", ddl, flags=re.I):
        depth, i = 0, m.end() - 1
        start = i
        while i < len(ddl):
            if ddl[i] == "(":
                depth += 1
            elif ddl[i] == ")":
                depth -= 1
                if depth == 0:
                    checks.append(ddl[start:i + 1])
                    break
            i += 1
    return checks


def introspect(src: sqlite3.Connection) -> dict[str, dict]:
    tables: dict[str, dict] = {}
    names = [r[0] for r in src.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    for name in names:
        ddl = src.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
            (name,)).fetchone()[0]
        cols = []
        for cid, cname, ctype, notnull, dflt, pk in src.execute(
                f"PRAGMA table_info({name})"):
            base = (ctype or "TEXT").split("(")[0].strip().upper()
            cols.append({"name": cname, "type": TYPE_MAP.get(base, "TEXT"),
                         "notnull": bool(notnull), "default": dflt, "pk": pk,
                         "raw_type": base})
        fks: dict[int, dict] = {}
        for row in src.execute(f"PRAGMA foreign_key_list({name})"):
            fid, seq, ref_table, from_col, to_col, on_update, on_delete = (
                row[0], row[1], row[2], row[3], row[4], row[5], row[6])
            fk = fks.setdefault(fid, {"table": ref_table, "from": [],
                                      "to": [], "on_update": on_update,
                                      "on_delete": on_delete})
            fk["from"].append(from_col)
            fk["to"].append(to_col)
        uniques: list[list[str]] = []
        indexes: list[tuple[str, list[str]]] = []
        for idx in src.execute(f"PRAGMA index_list({name})"):
            iname, unique, origin = idx[1], idx[2], idx[3]
            icols = [r[2] for r in src.execute(f"PRAGMA index_info({iname})")]
            if origin == "u":
                uniques.append(icols)
            elif origin == "c":
                indexes.append((iname, icols))
        tables[name] = {"ddl": ddl, "columns": cols, "fks": list(fks.values()),
                        "uniques": uniques, "indexes": indexes,
                        "checks": extract_checks(ddl),
                        "autoincrement": "AUTOINCREMENT" in ddl.upper()}
    return tables


def topo_order(tables: dict[str, dict]) -> list[str]:
    deps = {n: {fk["table"] for fk in t["fks"] if fk["table"] != n}
            for n, t in tables.items()}
    order, done = [], set()
    while len(order) < len(tables):
        ready = sorted(n for n, d in deps.items()
                       if n not in done and d <= done)
        if not ready:  # cycle: fall back to alphabetical for the rest
            ready = sorted(n for n in tables if n not in done)
            print(f"WARNING: FK cycle among {ready}; copying alphabetically")
        order.extend(ready)
        done.update(ready)
    return order


def create_table_sql(name: str, t: dict) -> str:
    parts: list[str] = []
    pk_cols = sorted((c for c in t["columns"] if c["pk"]),
                     key=lambda c: c["pk"])
    single_pk = len(pk_cols) == 1
    for c in t["columns"]:
        if (t["autoincrement"] and single_pk and c["pk"]
                and c["raw_type"] == "INTEGER"):
            parts.append(f'"{c["name"]}" BIGSERIAL PRIMARY KEY')
            continue
        piece = f'"{c["name"]}" {c["type"]}'
        if single_pk and c["pk"]:
            piece += " PRIMARY KEY"
        if c["notnull"]:
            piece += " NOT NULL"
        if c["default"] is not None:
            piece += f' DEFAULT {c["default"]}'
        parts.append(piece)
    if len(pk_cols) > 1:
        parts.append("PRIMARY KEY (" +
                     ", ".join(f'"{c["name"]}"' for c in pk_cols) + ")")
    for uq in t["uniques"]:
        parts.append("UNIQUE (" + ", ".join(f'"{c}"' for c in uq) + ")")
    for fk in t["fks"]:
        piece = ("FOREIGN KEY (" + ", ".join(f'"{c}"' for c in fk["from"]) +
                 f') REFERENCES "{fk["table"]}" (' +
                 ", ".join(f'"{c}"' for c in fk["to"]) + ")")
        if fk["on_delete"] and fk["on_delete"].upper() != "NO ACTION":
            piece += f' ON DELETE {fk["on_delete"]}'
        if fk["on_update"] and fk["on_update"].upper() != "NO ACTION":
            piece += f' ON UPDATE {fk["on_update"]}'
        parts.append(piece)
    for chk in t["checks"]:
        parts.append(f"CHECK {chk}")
    return f'CREATE TABLE "{name}" (' + ", ".join(parts) + ")"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--recreate", action="store_true",
                    help="drop target tables first (staging only)")
    args = ap.parse_args()

    target = os.environ.get("FACTORY_DATABASE_URL", "")
    if not target.startswith("postgresql"):
        print("ERROR: FACTORY_DATABASE_URL must point at PostgreSQL",
              file=sys.stderr)
        return 2

    src = sqlite3.connect(f"file:{args.source}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    tables = introspect(src)
    order = topo_order(tables)

    with psycopg.connect(target) as pg:
        with pg.cursor() as cur:
            existing = {r[0] for r in cur.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname='public'")}
            present = [n for n in order if n in existing]
            if present and not args.recreate:
                print(f"ERROR: target already has tables {present}; "
                      "pass --recreate for a staging re-run", file=sys.stderr)
                return 3
            for n in reversed(order):
                cur.execute(sql.SQL("DROP TABLE IF EXISTS {} CASCADE")
                            .format(sql.Identifier(n)))
            for n in order:
                cur.execute(create_table_sql(n, tables[n]))
                for iname, icols in tables[n]["indexes"]:
                    cur.execute(
                        sql.SQL("CREATE INDEX {} ON {} ({})").format(
                            sql.Identifier(f"ix_{n}_{iname}"),
                            sql.Identifier(n),
                            sql.SQL(", ").join(map(sql.Identifier, icols))))
        pg.commit()

        counts: dict[str, tuple[int, int]] = {}
        with pg.cursor() as cur:
            for n in order:
                cols = [c["name"] for c in tables[n]["columns"]]
                rows = src.execute(
                    f'SELECT {", ".join(cols)} FROM "{n}"').fetchall()
                if rows:
                    stmt = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                        sql.Identifier(n),
                        sql.SQL(", ").join(map(sql.Identifier, cols)),
                        sql.SQL(", ").join(sql.Placeholder() * len(cols)))
                    cur.executemany(stmt, [tuple(r) for r in rows])
                if tables[n]["autoincrement"]:
                    pk = next(c["name"] for c in tables[n]["columns"]
                              if c["pk"])
                    cur.execute(
                        "SELECT setval(pg_get_serial_sequence(%s, %s), "
                        "COALESCE((SELECT MAX(" + pk + ") FROM " +
                        sql.Identifier(n).as_string(pg) + "), 1))",
                        (n, pk))
                counts[n] = (len(rows), 0)
        pg.commit()

        ok = True
        with pg.cursor() as cur:
            for n in order:
                cur.execute(sql.SQL("SELECT COUNT(*) FROM {}")
                            .format(sql.Identifier(n)))
                counts[n] = (counts[n][0], cur.fetchone()[0])
        for n in sorted(counts):
            s, d = counts[n]
            print(f"{n}: source={s} target={d} "
                  f"{'OK' if s == d else 'MISMATCH'}")
            ok &= s == d

        # ---- spot checks: exact value equality on critical rows --------
        def spot(label, srow, prow):
            nonlocal ok
            match = dict(srow) == dict(prow) if srow and prow else False
            print(f"spotcheck {label}: {'OK' if match else 'MISMATCH'}")
            ok &= match

        with pg.cursor(row_factory=psycopg.rows.dict_row) as cur:
            s = src.execute("SELECT * FROM api_keys ORDER BY id LIMIT 1").fetchone()
            cur.execute("SELECT * FROM api_keys WHERE id=%s", (s["id"],))
            spot("api_keys.key_hash", s, cur.fetchone())

            s = src.execute("SELECT * FROM entitlements ORDER BY id LIMIT 1").fetchone()
            cur.execute("SELECT * FROM entitlements WHERE id=%s", (s["id"],))
            spot("entitlements row", s, cur.fetchone())

            s = src.execute("SELECT * FROM stripe_events LIMIT 1").fetchone()
            if s:
                cur.execute("SELECT * FROM stripe_events WHERE event_id=%s",
                            (s["event_id"],))
                spot("stripe_events idempotency key", s, cur.fetchone())

            s = src.execute(
                "SELECT * FROM v2_apis WHERE slug='loyalty-points-ledger'").fetchone()
            cur.execute("SELECT * FROM v2_apis WHERE slug=%s",
                        ("loyalty-points-ledger",))
            spot("v2_apis spec_hash", s, cur.fetchone())

    print("MIGRATION_OK" if ok else "MIGRATION_FAILED")
    return 0 if ok else 4


if __name__ == "__main__":
    raise SystemExit(main())

# Copyright © 2026 Devin B. Royal. All Rights Reserved.
