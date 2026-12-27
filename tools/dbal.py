#!/usr/bin/env python3
# =============================================================================
# Copyright © Devin B. Royal. All Rights Reserved.
# dbal — thin data-access layer for the factory platform (VM copy).
#
# Introduced 2026-11-24 for the factory.db → PostgreSQL refactor (see
# ~/workspace/api-mini-platform/POSTGRES-CUTOVER-PLAN.md). One shared shim
# used by tools/spos.py, services/api_gateway/gateway.py and
# services/governance_api/app/server.py (customers.py reaches it through
# spos.db()).
#
# Backend selection (environment):
#   FACTORY_DB_BACKEND   "sqlite" (DEFAULT) | "postgres"
#   FACTORY_PG_DSN       psycopg connection string (postgres backend)
#   FACTORY_DATABASE_URL fallback DSN source (the name already used by
#                        factory-postgres.env)
#
# The SQLite path returns a genuine sqlite3 connection — behaviour is
# byte-for-byte what it was before this module existed. The PostgreSQL
# path returns PgConnection, a wrapper that presents the subset of the
# sqlite3 connection/cursor API the platform actually uses:
#   execute / executemany / executescript, fetchone / fetchall / row
#   iteration, rowcount, `with conn:` transaction blocks, commit /
#   rollback / close, and rows supporting BOTH row["column"] and
#   row[0] access plus dict(row).
#
# SQL translation applied on the PostgreSQL path only:
#   * `?` placeholders -> `%s` (single/double-quoted literals respected;
#     pre-existing literal `%` outside quotes is doubled for psycopg).
#   * INSERT OR IGNORE ... -> INSERT ... ON CONFLICT DO NOTHING
#   * INSERT OR REPLACE INTO t (pk, ...) VALUES (...) ->
#     INSERT ... ON CONFLICT (pk) DO UPDATE SET c = EXCLUDED.c ...
#     (only the plain single-row VALUES form used in this codebase;
#     anything else raises UnsupportedDialect rather than guessing.
#     NOTE: SQLite REPLACE deletes+re-inserts (FK cascades fire);
#     the translation updates in place. The three tables using it —
#     legal_documents, gateway_policies, security_findings — have no
#     FK children, so the difference is not observable here.)
#   * PRAGMA journal_mode / foreign_keys / busy_timeout / synchronous
#     -> no-op (PostgreSQL has WAL + FK enforcement + lock timeouts of
#     its own). PRAGMA table_info(t) -> information_schema lookup
#     shaped like the SQLite result (r[1] is the column name).
#   * CREATE TABLE DDL: INTEGER PRIMARY KEY AUTOINCREMENT -> BIGSERIAL
#     PRIMARY KEY, INTEGER -> BIGINT, REAL -> DOUBLE PRECISION.
#
# psycopg is imported lazily, only when the postgres backend is
# selected, so the live SQLite default never depends on it.
# =============================================================================

from __future__ import annotations

import os
import re
import sqlite3
from decimal import Decimal
from typing import Any, Iterable, Optional, Sequence

BACKEND_ENV = "FACTORY_DB_BACKEND"
DSN_ENVS = ("FACTORY_PG_DSN", "FACTORY_DATABASE_URL")


class UnsupportedDialect(Exception):
    """Raised when a statement cannot be translated safely."""


def backend() -> str:
    return os.getenv(BACKEND_ENV, "sqlite").strip().lower()


def _dsn() -> str:
    for name in DSN_ENVS:
        value = os.getenv(name)
        if value:
            return value
    raise RuntimeError(
        f"{BACKEND_ENV}=postgres but no DSN in environment "
        f"(looked for {', '.join(DSN_ENVS)})"
    )


def connect(db_path: Any = None) -> Any:
    """Return a backend-appropriate connection.

    sqlite  -> a real sqlite3.Connection to db_path (unchanged legacy
               behaviour; callers set row_factory / PRAGMAs as before —
               the PRAGMA statements are no-ops on the PG wrapper).
    postgres -> PgConnection (db_path ignored; DSN from environment).
    """
    if backend() == "postgres":
        return PgConnection(_dsn())
    return sqlite3.connect(db_path)


# ── Row ──────────────────────────────────────────────────────────────────────

class DbRow(dict):
    """dict row that also supports positional access (row[0], row[1]).

    sqlite3.Row supports both; psycopg dict rows do not. Column order
    is the SELECT order, preserved by dict insertion order.
    """

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


def _normalize(value: Any) -> Any:
    # PostgreSQL NUMERIC comes back as Decimal; the migrated schema uses
    # BIGINT / DOUBLE PRECISION, but aggregates (e.g. SUM over BIGINT)
    # still yield NUMERIC. sqlite would have returned int/float.
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


# ── SQL translation ──────────────────────────────────────────────────────────

def _translate_placeholders(sql: str) -> str:
    out: list[str] = []
    i, n = 0, len(sql)
    in_single = in_double = False
    while i < n:
        ch = sql[i]
        if in_single:
            out.append(ch)
            if ch == "'":
                if i + 1 < n and sql[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                in_single = False
            i += 1
            continue
        if in_double:
            out.append(ch)
            if ch == '"':
                in_double = False
            i += 1
            continue
        if ch == "'":
            in_single = True
            out.append(ch)
        elif ch == '"':
            in_double = True
            out.append(ch)
        elif ch == "?":
            out.append("%s")
        elif ch == "%":
            out.append("%%")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


_OR_IGNORE_RE = re.compile(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\s+", re.IGNORECASE)
_OR_REPLACE_RE = re.compile(
    r"^\s*INSERT\s+OR\s+REPLACE\s+INTO\s+([A-Za-z_][\w.]*)\s*\(([^)]*)\)\s*VALUES\s*(\(.*\))\s*;?\s*$",
    re.IGNORECASE | re.DOTALL,
)
_PRAGMA_TABLE_INFO_RE = re.compile(
    r"^\s*PRAGMA\s+table_info\s*\(\s*([A-Za-z_]\w*)\s*\)\s*;?\s*$", re.IGNORECASE
)
_PRAGMA_NOOP_RE = re.compile(
    r"^\s*PRAGMA\s+(journal_mode|foreign_keys|busy_timeout|synchronous|"
    r"temp_store|cache_size|mmap_size|wal_autocheckpoint)\b",
    re.IGNORECASE,
)


def _translate_insert(sql: str) -> str:
    if _OR_IGNORE_RE.search(sql):
        body = _OR_IGNORE_RE.sub("INSERT INTO ", sql).rstrip().rstrip(";").rstrip()
        return body + " ON CONFLICT DO NOTHING"
    match = _OR_REPLACE_RE.match(sql)
    if match:
        table, cols_raw, values = match.groups()
        cols = [c.strip() for c in cols_raw.split(",")]
        if len(cols) < 2:
            raise UnsupportedDialect(f"INSERT OR REPLACE with <2 columns: {sql[:80]}")
        updates = ", ".join(f"{c}=EXCLUDED.{c}" for c in cols[1:])
        return (
            f"INSERT INTO {table} ({', '.join(cols)}) VALUES {values} "
            f"ON CONFLICT ({cols[0]}) DO UPDATE SET {updates}"
        )
    if re.search(r"\bINSERT\s+OR\s+(REPLACE|IGNORE|ABORT|FAIL|ROLLBACK)\b", sql, re.IGNORECASE):
        raise UnsupportedDialect(f"untranslatable INSERT OR form: {sql[:120]}")
    return sql


def _translate_ddl(sql: str) -> str:
    sql = re.sub(
        r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b",
        "BIGSERIAL PRIMARY KEY",
        sql,
        flags=re.IGNORECASE,
    )
    sql = re.sub(r"\bAUTOINCREMENT\b", "", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\bINTEGER\b", "BIGINT", sql, flags=re.IGNORECASE)
    sql = re.sub(r"\bREAL\b", "DOUBLE PRECISION", sql, flags=re.IGNORECASE)
    return sql


def translate_sql(sql: str) -> str:
    """Translate one SQLite-dialect statement to PostgreSQL dialect."""
    stripped = sql.lstrip()
    if re.match(r"(CREATE|ALTER)\s", stripped, re.IGNORECASE):
        sql = _translate_ddl(sql)
    sql = _translate_insert(sql)
    return _translate_placeholders(sql)


def _split_script(script: str) -> list[str]:
    """Split a DDL script on ';' outside single-quoted literals."""
    statements: list[str] = []
    buf: list[str] = []
    in_single = False
    i, n = 0, len(script)
    while i < n:
        ch = script[i]
        buf.append(ch)
        if in_single:
            if ch == "'":
                if i + 1 < n and script[i + 1] == "'":
                    buf.append("'")
                    i += 2
                    continue
                in_single = False
        elif ch == "'":
            in_single = True
        elif ch == ";":
            stmt = "".join(buf).strip()
            if stmt:
                statements.append(stmt)
            buf = []
        i += 1
    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


# ── PostgreSQL connection / cursor wrappers ──────────────────────────────────

class PgCursor:
    def __init__(self, raw_cursor: Any) -> None:
        self._cur = raw_cursor
        self._pragma_rows: Optional[list[DbRow]] = None

    # -- execution ------------------------------------------------------
    def execute(self, sql: str, params: Sequence[Any] = ()) -> "PgCursor":
        self._pragma_rows = None
        table_info = _PRAGMA_TABLE_INFO_RE.match(sql)
        if table_info:
            self._cur.execute(
                "SELECT ordinal_position - 1 AS cid, column_name AS name, "
                "data_type AS type, 0 AS notnull, NULL AS dflt_value, 0 AS pk "
                "FROM information_schema.columns WHERE table_name = %s "
                "ORDER BY ordinal_position",
                (table_info.group(1),),
            )
            return self
        if _PRAGMA_NOOP_RE.match(sql):
            self._pragma_rows = []
            return self
        if re.match(r"\s*PRAGMA\b", sql, re.IGNORECASE):
            raise UnsupportedDialect(f"unhandled PRAGMA: {sql.strip()[:80]}")
        self._cur.execute(translate_sql(sql), tuple(params) if params else None)
        return self

    def executemany(self, sql: str, seq_params: Iterable[Sequence[Any]]) -> "PgCursor":
        if _PRAGMA_NOOP_RE.match(sql) or _PRAGMA_TABLE_INFO_RE.match(sql):
            raise UnsupportedDialect("PRAGMA via executemany is not supported")
        self._cur.executemany(
            translate_sql(sql), [tuple(p) for p in seq_params]
        )
        return self

    def executescript(self, script: str) -> "PgCursor":
        for statement in _split_script(script):
            self.execute(statement)
        return self

    # -- results ----------------------------------------------------------
    def _convert(self, tup: Any) -> Optional[DbRow]:
        if tup is None:
            return None
        description = self._cur.description
        if description is None:
            return DbRow()
        row = DbRow()
        for column, value in zip(description, tup):
            row[column.name] = _normalize(value)
        return row

    def fetchone(self) -> Optional[DbRow]:
        if self._pragma_rows is not None:
            return self._pragma_rows.pop(0) if self._pragma_rows else None
        return self._convert(self._cur.fetchone())

    def fetchall(self) -> list[DbRow]:
        if self._pragma_rows is not None:
            rows, self._pragma_rows = self._pragma_rows, []
            return rows
        if self._cur.description is None:
            return []
        return [self._convert(t) for t in self._cur.fetchall()]

    def __iter__(self):
        if self._pragma_rows is not None:
            rows, self._pragma_rows = self._pragma_rows, []
            return iter(rows)
        return (self._convert(t) for t in self._cur)

    @property
    def rowcount(self) -> int:
        if self._pragma_rows is not None:
            return 0
        return self._cur.rowcount

    @property
    def description(self) -> Any:
        return self._cur.description

    @property
    def lastrowid(self) -> None:
        # No platform code reads lastrowid (ids are application-generated
        # hashes; audit_chain.sequence is only ever read back via SELECT).
        return None

    def close(self) -> None:
        self._cur.close()


class PgConnection:
    """sqlite3.Connection-shaped wrapper over a psycopg connection."""

    # Callers assign `conn.row_factory = sqlite3.Row` out of habit; on the
    # PG path rows are always DbRow, so the attribute is accepted+ignored.
    row_factory: Any = None

    def __init__(self, dsn: str) -> None:
        import psycopg  # lazy: only needed when backend=postgres

        self._conn = psycopg.connect(dsn)

    def cursor(self) -> PgCursor:
        return PgCursor(self._conn.cursor())

    def execute(self, sql: str, params: Sequence[Any] = ()) -> PgCursor:
        return self.cursor().execute(sql, params)

    def executemany(self, sql: str, seq_params: Iterable[Sequence[Any]]) -> PgCursor:
        return self.cursor().executemany(sql, seq_params)

    def executescript(self, script: str) -> PgCursor:
        return self.cursor().executescript(script)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()

    # `with conn:` in sqlite3 commits on success / rolls back on error
    # and does NOT close; psycopg's connection context manager has the
    # same contract, so delegation preserves caller semantics.
    def __enter__(self) -> "PgConnection":
        self._conn.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb) -> Any:
        return self._conn.__exit__(exc_type, exc, tb)


# Copyright © Devin B. Royal. All Rights Reserved.
