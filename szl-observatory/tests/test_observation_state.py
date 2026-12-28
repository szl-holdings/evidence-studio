"""Observable nulls, window boundaries, and snapshot revalidation."""
import hashlib
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from szl_observatory.api import create_app
from szl_observatory.models import Metric, Snapshot
from szl_observatory.reconcile import reconcile
from szl_observatory.service import default_snapshot, load_snapshot


NOW = datetime(2026, 1, 2, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)


def metric(value=0, **kwargs):
    return Metric(name="requests", unit=kwargs.pop("unit", "count"), source="cloudflare",
                  observed_at=NOW, value=value, **kwargs)


class ObservationState(unittest.TestCase):
    def test_null_is_not_zero(self):
        report = Snapshot(metrics=[metric(), metric(None, status="unavailable")])
        data = TestClient(create_app(report)).get("/api/v1/metrics").json()
        self.assertEqual(data[0]["value"], 0)
        self.assertIsNone(data[1]["value"])
        self.assertEqual(reconcile(report)["unavailable_count"], 1)
        self.assertEqual(reconcile(report)["conflict_count"], 0)
        for value in [None, False, "0", "", float("inf"), float("nan")]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                metric(value)
        with self.assertRaises(ValueError):
            metric(0, status="unavailable")

    def test_window_is_complete_at_observation(self):
        for start, end in [(None, NOW), (NOW, None), (NOW, NOW), (NOW, NOW - HOUR),
                           (NOW - HOUR, NOW + HOUR)]:
            with self.assertRaises(ValueError):
                metric(window_start=start, window_end=end)
        report = Snapshot(metrics=[
            metric(1, window_start=NOW-2*HOUR, window_end=NOW),
            metric(2, window_start=NOW-HOUR, window_end=NOW),
            metric(3, unit="bytes", window_start=NOW-HOUR, window_end=NOW)])
        self.assertEqual(reconcile(report)["conflict_count"], 0)
        report.metrics.append(metric(4, window_start=NOW-HOUR, window_end=NOW))
        self.assertEqual(reconcile(report)["conflict_count"], 1)

    def test_repeatable_preview_and_absent_billing_evidence(self):
        disk = load_snapshot(Path(__file__).resolve().parents[1] / "artifacts/seed_snapshot.json")
        for snapshot in (default_snapshot(), disk):
            self.assertTrue(snapshot.preview)
            self.assertEqual(snapshot.generated_at, disk.generated_at)
            self.assertIsNone(snapshot.monetization.settled)
            self.assertIsNone(snapshot.monetization.recognized_revenue_usd)
            self.assertIsNone(snapshot.x402.settlements)
            self.assertIsNone(next(m for m in snapshot.metrics if m.name == "settlements").value)

    def test_etag_is_bound_to_bytes_and_private(self):
        path = "/api/v1/snapshot"
        client = TestClient(create_app())
        first = client.get(path)
        tag = first.headers["etag"]
        self.assertEqual(tag, '"' + hashlib.sha256(first.content).hexdigest() + '"')
        self.assertTrue(first.json()["preview"])
        for value in (tag, "*", f'"other", W/{tag}'):
            cached = client.get(path, headers={"If-None-Match": value})
            self.assertEqual(cached.status_code, 304)
            self.assertEqual(cached.headers["etag"], tag)
            self.assertEqual(cached.content, b"")
            self.assertEqual(cached.headers["cache-control"], "private, no-cache")
        other = TestClient(create_app(Snapshot(metrics=[metric()])))
        changed = other.get(path, headers={"If-None-Match": tag})
        self.assertEqual(changed.status_code, 200)
        self.assertNotEqual(changed.headers["etag"], tag)
        self.assertFalse(changed.json()["preview"])
