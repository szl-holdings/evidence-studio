"""Offline replay of public release and compute evidence. No credentials or network."""
import copy
import io
import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from szl_observatory import runtime_check as rc

NOW = datetime(2026, 6, 1, 12, tzinfo=timezone.utc)
STAMP = NOW.isoformat()
SOURCE, REV = "a" * 40, "b" * 40
SERIES = rc.API + "/series-a/status"
POOL = rc.API + "/compute-pool/v1"
ENERGY = rc.API + "/energy/operator/status"
STORAGE = rc.API + "/storage/status"
JOBS = rc.GH + "/actions/runs/11/attempts/2/jobs?per_page=100"


def fixture():
    run = dict(id=11, workflow_id=rc.WORKFLOW, path=".github/workflows/hf-sync.yml",
               repository={"full_name": rc.REPO}, head_repository={"full_name": rc.REPO},
               head_sha=SOURCE, head_branch="main", event="workflow_run", run_attempt=2,
               status="completed", conclusion="success")
    jobs = [dict(id=i, name=name, run_id=11, run_attempt=2, head_sha=SOURCE,
                 status="completed", conclusion="success",
                 steps=[{"name": step, "conclusion": "success"} for step in rc.REQUIRED_STEPS.get(key, ())])
            for i, (key, name) in enumerate(rc.REQUIRED.items(), 1)]
    node = dict(node_id="engine", state="SERVING", ready=True,
                configuration={"value": True}, reachability={"value": True},
                inference_receipt=dict(verified=True, fresh=True, bounded=True, evidence_class="MEASURED",
                                       model_id="sample", receipt_sha256="1" * 64,
                                       model_digest_sha256="2" * 64, observed_at=STAMP))
    return {
        rc.MAIN: {"sha": SOURCE},
        rc.SPACE + "/api/build-info": {"build": {"revision": SOURCE}},
        rc.SITE + "/api/build-info": {"build": {"revision": SOURCE}},
        rc.HUB: {"sha": REV, "runtime": {"sha": REV, "stage": "RUNNING"}},
        rc.RUNS: {"workflow_runs": [run]},
        JOBS: {"total_count": len(jobs), "jobs": jobs},
        STORAGE: dict(schema="szl.a11oy-storage-status/v2", role="WRITER", mode="FENCED",
                      writable=True, unfenced=False, alert=False, epoch=3, claim="CLEAN",
                      stores={k: {"health": "OK"} for k in rc.STORES}),
        SERIES: dict(schema="szl.series-a-status/v1", state="OBSERVED", terminal=True,
                     critical_failures=[], observed_at=STAMP, valid_until="2026-06-01T12:05:00Z",
                     source_revision=SOURCE, runtime_boot_id="boot",
                     runtime_source_identity=dict(status="REPORTED", local_bytes_evidence="MEASURED",
                                                  source_revision=SOURCE, hf_revision=REV, runtime_boot_id="boot"),
                     storage=dict(mount_verified=True, persistence_required=True, required_mount="/data",
                                  instance_id="store_" + "0" * 32, journal_mode="DELETE",
                                  created_at=STAMP, receipt_count=12, last_receipt_sequence=12,
                                  chain_head="3" * 64)),
        POOL: dict(schema_version="szl.compute-pool/v1", generated_at=STAMP, receipt_freshness_seconds=300,
                   counts=dict.fromkeys((*rc.STATES, "ready"), 1), nodes=[node]),
        ENERGY: dict(window_measured_jobs=2, running=True, operator_hold=False, computed_at=STAMP,
                     window_fresh=True, window_joules_label="MEASURED", window_max_age_s=900,
                     last_window_measured_at=STAMP, window_joules_measured_total=21),
    }


def replay(data, changes=None):
    seen = set()

    def read(url):
        item = changes[url] if url in seen and changes and url in changes else data[url]
        seen.add(url)
        if isinstance(item, Exception):
            raise item
        return copy.deepcopy(item)

    return rc.observe(read, lambda: NOW)


class RuntimeTests(unittest.TestCase):
    def test_complete_observation_grants_no_authority(self):
        data = fixture()
        data[rc.RUNS]["workflow_runs"].insert(0, dict(data[rc.RUNS]["workflow_runs"][0],
                                                    id=12, conclusion="skipped"))
        jobs = data[JOBS]
        jobs["jobs"].append(dict(jobs["jobs"][0], id=23, name="Optional", conclusion="skipped"))
        jobs["total_count"] += 1
        report = replay(data)
        self.assertEqual(report["status"], "OBSERVED", report)
        self.assertFalse(report["execution_authorized"])
        self.assertEqual(report["run_id"], 11)

    def test_green_missing_or_skipped_required_jobs_hold(self):
        for name in rc.REQUIRED.values():
            for state in ("skipped", "failure", None):
                data = fixture()
                job = next(j for j in data[JOBS]["jobs"] if j["name"] == name)
                job["conclusion"] = state
                with self.subTest(name=name, state=state):
                    self.assertEqual(replay(data)["status"], "HOLD")
        data = fixture()
        data[JOBS]["jobs"].pop()
        data[JOBS]["total_count"] -= 1
        self.assertIn("job.terminal:missing", replay(data)["issues"])

    def test_green_execution_job_with_skipped_collection(self):
        data = fixture()
        job = next(j for j in data[JOBS]["jobs"] if j["name"] == rc.REQUIRED["execution"])
        job["steps"][0]["conclusion"] = "skipped"
        self.assertIn("job.execution:incomplete", replay(data)["issues"])

    def test_no_fallback_to_earlier_green(self):
        for state in ("failure", None, "cancelled"):
            data = fixture()
            runs = data[rc.RUNS]["workflow_runs"]
            runs.insert(0, dict(runs[0], id=13, conclusion=state))
            self.assertIn("publisher:unsuccessful_or_pending", replay(data)["issues"])

    def test_job_inventory_is_complete_and_attempt_bound(self):
        for key, val in (("id", 2), ("id", True), ("run_id", 12), ("run_attempt", 1),
                         ("run_attempt", 2.0), ("head_sha", "c" * 40), ("name", rc.REQUIRED["probe"])):
            data = fixture()
            data[JOBS]["jobs"][0][key] = val
            self.assertIn("jobs:invalid", replay(data)["issues"])
        data = fixture()
        data[JOBS]["total_count"] += 1
        self.assertIn("jobs:invalid", replay(data)["issues"])

    def test_publisher_scope_and_final_read(self):
        for key, val in (("workflow_id", True), ("event", "pull_request"), ("head_branch", "draft"),
                         ("head_repository", {"full_name": "example/fork"}), ("head_sha", "d" * 40)):
            data = fixture()
            data[rc.RUNS]["workflow_runs"][0][key] = val
            self.assertEqual(replay(data)["status"], "HOLD")
        data = fixture()
        after = copy.deepcopy(data)
        after[rc.RUNS]["workflow_runs"][0]["run_attempt"] = 3
        self.assertIn("publisher:changed", replay(data, after)["issues"])

    def test_failures_do_not_leak_upstream_data(self):
        for url in fixture():
            data = fixture()
            data[url] = TimeoutError("sentinel-private")
            report = replay(data)
            with self.subTest(url=url):
                self.assertEqual(report["status"], "HOLD")
                self.assertNotIn("sentinel-private", json.dumps(report))
        self.assertEqual(replay(fixture(), {rc.MAIN: OSError("unavailable")})["status"], "HOLD")

    def test_drift_and_counter_regression(self):
        for field in ("main", "hub", "site", "boot", "writer", "sequence", "chain", "instance"):
            data = fixture()
            after = copy.deepcopy(data)
            s = after[SERIES]
            if field == "main":
                after[rc.MAIN]["sha"] = "d" * 40
            elif field == "hub":
                after[rc.HUB]["sha"] = "e" * 40
            elif field == "site":
                after[rc.SITE + "/api/build-info"]["build"]["revision"] = "d" * 40
            elif field == "boot":
                s["runtime_boot_id"] = s["runtime_source_identity"]["runtime_boot_id"] = "new"
            elif field == "writer":
                after[STORAGE]["epoch"] += 1
            elif field == "sequence":
                s["storage"].update(receipt_count=11, last_receipt_sequence=11)
            elif field == "chain":
                s["storage"]["chain_head"] = "4" * 64
            else:
                s["storage"]["instance_id"] = "store_" + "4" * 32
            self.assertEqual(replay(data, after)["status"], "HOLD", field)

    def test_identity_and_storage_independent(self):
        data = fixture()
        data[SERIES]["runtime_source_identity"].update(status="BLOCKED", error="GITHUB_READ_RATE_LIMITED")
        issues = replay(data)["issues"]
        self.assertIn("before.identity:GITHUB_READ_RATE_LIMITED", issues)
        self.assertNotIn("before.storage:invalid", issues)
        data = fixture()
        data[STORAGE]["stores"].pop("series_a")
        self.assertIn("before.storage:invalid", replay(data)["issues"])

    def test_empty_qualified_and_serving_are_distinct(self):
        data = fixture()
        p = data[POOL]
        p["nodes"][0]["state"] = "QUALIFIED"
        p["counts"]["serving"] = 0
        report = replay(data)
        self.assertEqual(report["pool"]["ready"], 1)
        self.assertIn("pool:no_serving_node", report["issues"])
        p["nodes"] = []
        p["counts"] = dict.fromkeys(p["counts"], 0)
        self.assertEqual(replay(data)["pool"]["declared"], 0)
        self.assertIn("pool:no_serving_node", replay(data)["issues"])

    def test_counts_agree_with_distinct_nodes(self):
        for k, v in (("ready", True), ("declared", -1), ("reachable", 2), ("qualified", 0), ("ready", None)):
            data = fixture()
            data[POOL]["counts"][k] = v
            self.assertIn("pool:invalid", replay(data)["issues"])
        data = fixture()
        data[POOL]["nodes"] *= 2
        data[POOL]["counts"] = dict.fromkeys(data[POOL]["counts"], 2)
        self.assertIn("pool:invalid", replay(data)["issues"])

    def test_expiry_and_meter(self):
        for key, value in (("bounded", False), ("verified", 1), ("fresh", False),
                           ("receipt_sha256", ""), ("observed_at", "2026-06-01T11:54:59Z")):
            data = fixture()
            data[POOL]["nodes"][0]["inference_receipt"][key] = value
            self.assertIn("pool:invalid", replay(data)["issues"])
        for key, value in (("window_measured_jobs", 0), ("window_measured_jobs", True),
                           ("window_fresh", False), ("window_joules_measured_total", float("inf")),
                           ("last_window_measured_at", "2026-06-01T11:45:00Z")):
            data = fixture()
            data[ENERGY][key] = value
            self.assertEqual(replay(data)["status"], "HOLD")

    def test_build_in_progress_preserves_serving_revision(self):
        data = fixture()
        data[rc.HUB]["runtime"]["stage"] = "RUNNING_APP_STARTING"
        data[rc.HUB]["sha"] = "c" * 40
        report = replay(data)
        self.assertEqual(report["status"], "HOLD")
        self.assertEqual(report["after"]["hub"], REV)
        self.assertIn("after.hub:not_running", report["issues"])
        self.assertIn("after.hub:revision_mismatch", report["issues"])

    def test_receipt_gap_is_valid_but_sequence_rollback_is_not(self):
        data = fixture()
        data[SERIES]["storage"]["last_receipt_sequence"] = 26
        self.assertEqual(replay(data)["status"], "OBSERVED")
        after = copy.deepcopy(data)
        after[SERIES]["storage"]["last_receipt_sequence"] = 25
        self.assertIn("storage:inconsistent_chain", replay(data, after)["issues"])

    def test_http_and_shape_failures_stay_bounded(self):
        for bad in (None, [], {}, rc.HTTPError("url", 429, "secret-text", {}, None)):
            data = fixture()
            data[rc.HUB] = bad
            report = replay(data)
            self.assertEqual(report["status"], "HOLD")
            self.assertNotIn("secret-text", json.dumps(report))
        self.assertIn("before.hub:http_429", report["issues"])
        with self.assertRaises(ValueError):
            rc._unique([("id", 1), ("id", 2)])

    def test_cli_exit_code(self):
        for status, code in (("OBSERVED", 0), ("HOLD", 2)):
            with patch.object(rc, "observe", return_value={"status": status}), patch("sys.stdout", new=io.StringIO()) as out:
                self.assertEqual(rc.run_check(), code)
                self.assertEqual(json.loads(out.getvalue())["status"], status)
