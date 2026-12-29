"""Single-node persistence tests; no provider or external network calls."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import http.client
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from space import server as sink
from space.durable_ledger import DurableLedger, LedgerUnavailable

TOKEN = "synthetic-test-token-not-a-secret-0123456789"


class DurableLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "ledger.sqlite3"
        self.env = patch.dict(sink.os.environ, {"EVIDENCE_STUDIO_LEDGER_DB": str(self.path)})
        self.env.start()
        sink.LEDGER.clear()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()
        sink.LEDGER.clear()

    def test_missing_database_never_creates_empty_chain_or_falls_back(self):
        with self.assertRaises(LedgerUnavailable):
            sink.merge("counsel", "fixture", "", idempotency_key="request-1")
        self.assertFalse(self.path.exists())
        self.assertEqual(sink.LEDGER, [])

    def test_restart_replay_and_stale_ancestry(self):
        DurableLedger.initialize(self.path)
        first = sink.merge("counsel", "fixture", "", idempotency_key="request-1")
        self.assertEqual(first["decision"], "ALLOW")
        self.assertEqual(sink.LEDGER, [])
        self.assertEqual(DurableLedger(self.path).snapshot(), [first])
        self.assertEqual(
            sink.merge("counsel", "fixture", "", idempotency_key="request-1"),
            first,
        )
        second = sink.merge("ayllu", "next", first["hash"], idempotency_key="request-2")
        self.assertEqual(second["prev_hash"], first["hash"])
        blocked = sink.merge("counsel", "stale", sink.GENESIS, idempotency_key="request-3")
        self.assertEqual(blocked["decision"], "BLOCKED")
        self.assertEqual(len(DurableLedger(self.path).snapshot()), 2)
        with self.assertRaises(sink.IdempotencyConflict):
            sink.merge("counsel", "changed", "", idempotency_key="request-1")
        self.assertEqual(len(DurableLedger(self.path).snapshot()), 2)

    def test_different_process_connections_serialize_writes(self):
        DurableLedger.initialize(self.path)
        def write(n):
            return sink.merge("counsel", str(n), "", idempotency_key=f"request-{n}")
        with ThreadPoolExecutor(max_workers=8) as pool:
            records = list(pool.map(write, range(16)))
        self.assertEqual(len({r["id"] for r in records}), 16)
        saved = DurableLedger(self.path).snapshot()
        self.assertEqual(len(saved), 16)
        previous = sink.GENESIS
        for record in saved:
            self.assertEqual(record["prev_hash"], previous)
            previous = record["hash"]

    def test_independent_processes_share_one_authoritative_head(self):
        DurableLedger.initialize(self.path)
        program = (
            "from space import server; "
            "import sys; "
            "prefix=sys.argv[1]; "
            "[server.merge('counsel', str(n), '', idempotency_key=prefix+str(n)) "
            "for n in range(8)]"
        )
        children = [
            subprocess.Popen(
                [sys.executable, "-c", program, prefix],
                cwd=Path(__file__).resolve().parents[1],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            for prefix in ("left-", "right-")
        ]
        for child in children:
            out, err = child.communicate(timeout=20)
            self.assertEqual(child.returncode, 0, (out + err).decode())
        self.assertEqual(len(DurableLedger(self.path).snapshot()), 16)

    def test_sqlite_write_failure_does_not_acknowledge_or_append(self):
        DurableLedger.initialize(self.path)
        with sqlite3.connect(self.path) as conn:
            conn.execute(
                "CREATE TRIGGER synthetic_insert_failure BEFORE INSERT ON ledger "
                "BEGIN SELECT RAISE(ABORT, 'synthetic write failure'); END"
            )
        with self.assertRaises(LedgerUnavailable):
            sink.merge("counsel", "fixture", "", idempotency_key="request-1")
        self.assertEqual(DurableLedger(self.path).snapshot(), [])
        self.assertEqual(sink.LEDGER, [])

    def test_tamper_and_disappeared_volume_fail_closed(self):
        DurableLedger.initialize(self.path)
        sink.merge("counsel", "fixture", "", idempotency_key="request-1")
        with sqlite3.connect(self.path) as conn:
            conn.execute("UPDATE ledger SET receipt_json=? WHERE seq=1", ('{"decision":"ALLOW"}',))
        with self.assertRaises(LedgerUnavailable):
            DurableLedger(self.path).snapshot()
        with self.assertRaises(LedgerUnavailable):
            sink.merge("counsel", "next", "", idempotency_key="request-2")
        self.assertEqual(sink.LEDGER, [])
        self.path.unlink()
        with self.assertRaises(LedgerUnavailable):
            sink.merge("counsel", "next", "", idempotency_key="request-2")
        self.assertFalse(self.path.exists())

    def test_no_second_bootstrap_over_existing_ledger(self):
        DurableLedger.initialize(self.path)
        sink.merge("counsel", "fixture", "", idempotency_key="request-1")
        with self.assertRaises(LedgerUnavailable):
            DurableLedger.initialize(self.path)
        self.assertEqual(len(DurableLedger(self.path).snapshot()), 1)


class DurableHttpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "ledger.sqlite3"
        DurableLedger.initialize(self.path)
        self.env = patch.dict(sink.os.environ, {
            "EVIDENCE_STUDIO_WRITE_TOKEN": TOKEN,
            "EVIDENCE_STUDIO_LEDGER_DB": str(self.path),
        })
        self.env.start()
        sink.LEDGER.clear()
        self.server = sink.ThreadingHTTPServer(("127.0.0.1", 0), sink.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.env.stop()
        self.temp.cleanup()
        sink.LEDGER.clear()

    def request(self, method, path, body=None, key=None):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            headers = {"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"}
            if key:
                headers["Idempotency-Key"] = key
            conn.request(method, path, body=json.dumps(body).encode() if body else None, headers=headers)
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def test_http_missing_key_replay_conflict_and_storage_status(self):
        body = {"packet": "counsel", "evidence": "fixture"}
        self.assertEqual(self.request("POST", "/api/merge", body)[0], 428)
        status, first = self.request("POST", "/api/merge", body, key="request-1")
        self.assertEqual(status, 200)
        self.assertEqual(first["decision"], "ALLOW")
        self.assertEqual(self.request("POST", "/api/merge", body, key="request-1"), (200, first))
        status, conflict = self.request(
            "POST", "/api/merge", {"packet": "counsel", "evidence": "changed"}, key="request-1"
        )
        self.assertEqual((status, conflict["error"]), (409, "IDEMPOTENCY_CONFLICT"))
        self.assertEqual(self.request("GET", "/api/ledger")[1], [first])
        status, health = self.request("GET", "/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(health["ledger_storage"], "SQLITE_SINGLE_NODE")
        self.assertEqual(health["ledger_status"], "AVAILABLE")
        self.assertEqual(health["ledger"], 1)

    def test_http_volume_loss_returns_503_not_empty_success(self):
        self.path.unlink()
        status, ledger = self.request("GET", "/api/ledger")
        self.assertEqual((status, ledger["error"]), (503, "LEDGER_UNAVAILABLE"))
        status, response = self.request(
            "POST", "/api/merge", {"packet": "counsel"}, key="request-1"
        )
        self.assertEqual((status, response["error"]), (503, "LEDGER_UNAVAILABLE"))
        status, health = self.request("GET", "/healthz")
        self.assertEqual(status, 200)
        self.assertEqual((health["ledger"], health["ledger_status"]), (None, "UNAVAILABLE"))
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
