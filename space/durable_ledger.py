"""Optional single-node SQLite ledger for Evidence Studio.

The caller must provision an absolute path on a trusted persistent POSIX
filesystem. No database is created by a serving process, and there is no
fallback to the process-local demo ledger on any storage error. This is an
integrity check, not authentication or rollback protection.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import re
import sys
from contextlib import closing
from pathlib import Path
from urllib.parse import quote
from typing import Callable

GENESIS = "0" * 64
KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


class LedgerUnavailable(RuntimeError):
    """Configured durable storage could not be read or safely written."""


class IdempotencyConflict(ValueError):
    """A request key was previously used for different canonical request fields."""


def _canonical(value: dict) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value: dict) -> str:
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    value: dict = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate stored key")
        value[key] = item
    return value


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-JSON numeric constant {value}")


class DurableLedger:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if not self.path.is_absolute() or str(self.path) in ("/", ""):
            raise LedgerUnavailable("ledger path must be an absolute file path")

    @classmethod
    def initialize(cls, path: str | Path) -> "DurableLedger":
        """One-time manual bootstrap; refuse to replace an existing database."""
        store = cls(path)
        if not store.path.parent.is_dir():
            raise LedgerUnavailable("ledger parent directory is unavailable")
        try:
            fd = os.open(store.path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
            os.close(fd)
            with closing(store._connect()) as conn:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "CREATE TABLE ledger ("
                    "seq INTEGER PRIMARY KEY, request_key TEXT NOT NULL UNIQUE, "
                    "request_digest TEXT NOT NULL, receipt_json TEXT NOT NULL, "
                    "hash TEXT NOT NULL UNIQUE, prev_hash TEXT NOT NULL)"
                )
                conn.execute("PRAGMA user_version=1")
                conn.commit()
        except (OSError, sqlite3.Error) as exc:
            raise LedgerUnavailable("ledger bootstrap failed") from exc
        return store

    def _connect(self) -> sqlite3.Connection:
        # mode=rw refuses a missing file; a disappeared mount must never create
        # an empty replacement chain. SQLite locks must be supported by the FS.
        uri = "file:" + quote(str(self.path), safe="/") + "?mode=rw"
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=5, isolation_level=None)
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            conn.execute("PRAGMA synchronous=EXTRA")
            if mode.lower() != "delete" or conn.execute("PRAGMA synchronous").fetchone()[0] != 3:
                raise LedgerUnavailable("required SQLite durability pragmas unavailable")
            if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise LedgerUnavailable("SQLite integrity check failed")
            return conn
        except (OSError, sqlite3.Error, LedgerUnavailable) as exc:
            if "conn" in locals():
                conn.close()
            raise LedgerUnavailable("ledger storage unavailable or invalid") from exc

    @staticmethod
    def _verified_rows(conn: sqlite3.Connection) -> list[dict]:
        if conn.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise LedgerUnavailable("unsupported ledger schema")
        rows = conn.execute(
            "SELECT seq, request_key, request_digest, receipt_json, hash, prev_hash "
            "FROM ledger ORDER BY seq"
        ).fetchall()
        previous = GENESIS
        records: list[dict] = []
        for expected, (seq, key, request_digest, encoded, digest, prev) in enumerate(rows, 1):
            try:
                record = json.loads(
                    encoded, object_pairs_hook=_unique_object, parse_constant=_reject_constant
                )
            except (TypeError, ValueError) as exc:
                raise LedgerUnavailable("stored receipt is not canonical JSON") from exc
            if (
                seq != expected or not isinstance(record, dict)
                or not isinstance(key, str) or not key
                or not isinstance(request_digest, str) or HEX64.fullmatch(request_digest) is None
                or record.get("decision") != "ALLOW"
                or record.get("prev_hash") != previous or prev != previous
                or record.get("hash") != digest
                or _digest({k: v for k, v in record.items() if k != "hash"}) != digest
                or _canonical(record) != encoded
            ):
                raise LedgerUnavailable("stored receipt chain failed verification")
            records.append(record)
            previous = digest
        return records

    def snapshot(self) -> list[dict]:
        try:
            with closing(self._connect()) as conn:
                conn.execute("BEGIN")
                records = self._verified_rows(conn)
                conn.commit()
                return records
        except sqlite3.Error as exc:
            raise LedgerUnavailable("ledger read failed") from exc

    def transact(
        self,
        request_key: str,
        request_digest: str,
        decide: Callable[[str], tuple[dict, bool]],
    ) -> dict:
        """Serialize head check, idempotency lookup, append and commit."""
        if not isinstance(request_key, str) or KEY.fullmatch(request_key) is None:
            raise LedgerUnavailable("durable writes require an ASCII idempotency key")
        if not isinstance(request_digest, str) or HEX64.fullmatch(request_digest) is None:
            raise LedgerUnavailable("invalid request digest")
        try:
            with closing(self._connect()) as conn:
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    records = self._verified_rows(conn)
                    prior = conn.execute(
                        "SELECT request_digest, receipt_json FROM ledger WHERE request_key=?",
                        (request_key,),
                    ).fetchone()
                    if prior:
                        if prior[0] != request_digest:
                            raise IdempotencyConflict("idempotency key reused for different request")
                        conn.commit()
                        return json.loads(prior[1])
                    head = records[-1]["hash"] if records else GENESIS
                    receipt, append = decide(head)
                    if append:
                        if (
                            receipt.get("prev_hash") != head
                            or receipt.get("decision") != "ALLOW"
                            or receipt.get("hash") != _digest({k: v for k, v in receipt.items() if k != "hash"})
                        ):
                            raise LedgerUnavailable("candidate receipt failed integrity check")
                        conn.execute(
                            "INSERT INTO ledger (request_key, request_digest, receipt_json, hash, prev_hash) "
                            "VALUES (?, ?, ?, ?, ?)",
                            (request_key, request_digest, _canonical(receipt), receipt["hash"], head),
                        )
                    conn.commit()
                    return receipt.copy()
                except BaseException:
                    conn.rollback()
                    raise
        except IdempotencyConflict:
            raise
        except (sqlite3.Error, TypeError, ValueError) as exc:
            raise LedgerUnavailable("ledger write failed") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage a single-node Evidence Studio SQLite ledger")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--init", action="store_true", help="one-time exclusive bootstrap")
    mode.add_argument("--verify", action="store_true", help="read and verify the full chain")
    parser.add_argument("path", help="absolute DB file path on trusted persistent storage")
    args = parser.parse_args(argv)
    try:
        store = DurableLedger.initialize(args.path) if args.init else DurableLedger(args.path)
        records = store.snapshot()
    except LedgerUnavailable as exc:
        print(f"LEDGER_UNAVAILABLE: {exc}", file=sys.stderr)
        return 1
    print(f"LEDGER_OK records={len(records)} storage=SQLITE_SINGLE_NODE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
