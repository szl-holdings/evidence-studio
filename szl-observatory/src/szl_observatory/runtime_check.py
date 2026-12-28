"""Read-only, point-in-time A11oy observations. No admission or signing authority."""
from __future__ import annotations

import json
import math
import re
import time
from datetime import datetime, timezone
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

REPO = "szl-holdings/a11oy"
WORKFLOW = 288177871
GH = f"https://api.github.com/repos/{REPO}"
SPACE = "https://szlholdings-a11oy.hf.space"
API = SPACE + "/api/a11oy/v1"
HUB = "https://huggingface.co/api/spaces/SZLHOLDINGS/a11oy"
SITE = "https://a-11-oy.com"
MAIN = GH + "/commits/main"
RUNS = GH + f"/actions/workflows/{WORKFLOW}/runs?branch=main&per_page=25&exclude_pull_requests=true"
REQUIRED = {
    "source": "Admit the queued source before provider mutation",
    "handoff": "Admit the unchanged runtime and freeze independent execution context",
    "probe": "Probe and ingest exact post-deploy readiness verdict",
    "execution": "Collect and verify admitted execution evidence",
    "relock": "Prove exact live source, runtime, routes, and singleton state",
    "runtime": ("Await strict live and repository parity / Scheduled live HF runtime source "
                "witness / Source in sync with the live HF Space"),
    "parity": "Await strict live and repository parity / Immutable HF repository byte parity",
    "terminal": "Re-authorize exact protected main after all publication proofs",
}
REQUIRED_STEPS = {
    "execution": ("Collect the independently admitted completed execution export",
                  "Validate the source-bound verdict without a Space write"),
    "terminal": ("Re-read and enforce exact protected-main ownership as the final step",),
}
STATES = ("declared", "configured", "reachable", "discovered", "qualified", "serving")
STORES = {"gdw", "khipu", "khipu_council", "khipu_lmdb", "khipu_repl", "series_a", "unay"}
MAX_BYTES = 4_000_000


def _require(ok):
    if not ok:
        raise ValueError("invalid observation")


def _integer(x, minimum=0):
    return type(x) is int and x >= minimum


def _hex(x, size=40):
    return isinstance(x, str) and re.fullmatch(r"[a-f0-9]{%d}" % size, x) is not None


def _age(value, now):
    _require(isinstance(value, str))
    stamp = datetime.fromisoformat(value)
    _require(stamp.tzinfo is not None)
    return (now - stamp).total_seconds()


def _publisher(runs):
    # Ignore inert workflow_run triggers, never a more recent failed or pending run.
    items = runs["workflow_runs"]
    _require(type(items) is list and 0 < len(items) <= 25)
    for run in items:
        _require(run["workflow_id"] == WORKFLOW and type(run["workflow_id"]) is int
                 and run["repository"]["full_name"] == REPO and run["head_repository"]["full_name"] == REPO
                 and run["path"] == ".github/workflows/hf-sync.yml" and run["head_branch"] == "main"
                 and run["event"] in ("push", "workflow_run", "workflow_dispatch")
                 and _integer(run["id"], 1) and _integer(run["run_attempt"], 1) and _hex(run["head_sha"])
                 and "status" in run and "conclusion" in run)
        if (run["event"], run["status"], run["conclusion"]) != ("workflow_run", "completed", "skipped"):
            return run
    raise ValueError("no applicable publisher in the bounded window")


def _job_summary(run, listing):
    jobs = listing["jobs"]
    _require(_integer(listing["total_count"]) and type(jobs) is list
             and len(jobs) == listing["total_count"] <= 100)
    seen, status = set(), {}
    for job in jobs:
        _require(_integer(job["id"], 1) and job["id"] not in seen
                 and _integer(job["run_id"], 1) and job["run_id"] == run["id"]
                 and _integer(job["run_attempt"], 1) and job["run_attempt"] == run["run_attempt"]
                 and job["head_sha"] == run["head_sha"] and type(job["name"]) is str)
        seen.add(job["id"])
        for gate, name in REQUIRED.items():
            if job["name"] == name:
                _require(gate not in status)
                value = job["conclusion"] if job["status"] == "completed" else "pending"
                if value == "success" and gate in REQUIRED_STEPS:
                    names = [step["name"] for step in job["steps"] if step["conclusion"] == "success"]
                    if any(names.count(step) != 1 for step in REQUIRED_STEPS[gate]):
                        value = "incomplete"
                status[gate] = value if value in ("success", "skipped", "failure", "cancelled", "pending", "incomplete") else "unknown"
    return {gate: status.get(gate, "missing") for gate in REQUIRED}


def _pool(data, now):
    _require(data["schema_version"] == "szl.compute-pool/v1" and type(data["nodes"]) is list)
    ttl = data["receipt_freshness_seconds"]
    _require(_integer(ttl, 30) and ttl <= 3600 and 0 <= _age(data["generated_at"], now) <= min(60, ttl))
    totals = dict.fromkeys((*STATES, "ready"), 0)
    seen = set()
    labels = tuple(s.upper() for s in STATES)
    for node in data["nodes"]:
        key, state = node["node_id"], node["state"]
        _require(isinstance(key, str) and key.strip() == key and key and key not in seen)
        seen.add(key)
        level = labels.index(state)
        _require(node["configuration"]["value"] is (level >= 1))
        if level >= 2:
            _require(node["reachability"]["value"] is True)
        elif level == 1:
            _require(node["reachability"]["value"] is False or node["reachability"]["value"] is None)
        proof = node["inference_receipt"]
        if level >= 2:
            _require(proof["verified"] is (level >= 3))
        _require(node["ready"] is (level >= 4))
        if node["ready"]:
            _require(proof["verified"] is True and proof["bounded"] is True and proof["fresh"] is True
                     and proof["evidence_class"] == "MEASURED" and _hex(proof["receipt_sha256"], 64)
                     and _hex(proof["model_digest_sha256"], 64)
                     and isinstance(proof["model_id"], str) and proof["model_id"].strip()
                     and -30 <= _age(proof["observed_at"], now) <= ttl)
        for name in STATES[:level + 1]:
            totals[name] += 1
        totals["ready"] += int(node["ready"])
    _require(all(_integer(data["counts"][k]) and data["counts"][k] == v for k, v in totals.items()))
    return totals


def _series(s, source, revision, now):
    identity, db = s["runtime_source_identity"], s["storage"]
    _require(s["schema"] == "szl.series-a-status/v1" and s["state"] == "OBSERVED"
             and s["terminal"] is True and s["critical_failures"] == []
             and _age(s["observed_at"], now) >= 0 > _age(s["valid_until"], now)
             and identity.get("error") is None and identity["status"] == "REPORTED" and identity["local_bytes_evidence"] == "MEASURED"
             and identity["source_revision"] == s["source_revision"] == source
             and identity["hf_revision"] == revision and isinstance(s["runtime_boot_id"], str) and s["runtime_boot_id"].strip()
             and identity["runtime_boot_id"] == s["runtime_boot_id"]
             and db["mount_verified"] is True and db["persistence_required"] is True
             and db["required_mount"] == "/data" and db["journal_mode"] == "DELETE"
             and re.fullmatch(r"store_[a-f0-9]{32}", db["instance_id"])
             and _age(db["created_at"], now) >= 0
             and _integer(db["receipt_count"], 1) and _integer(db["last_receipt_sequence"], 1)
             and db["last_receipt_sequence"] >= db["receipt_count"] and _hex(db["chain_head"], 64))
    return s["runtime_boot_id"], db["instance_id"]


def _writer(s):
    _require(s["schema"] == "szl.a11oy-storage-status/v2" and s["role"] == "WRITER"
             and s["mode"] == "FENCED" and s["claim"] == "CLEAN" and s["writable"] is True
             and s["unfenced"] is False and s["alert"] is False and _integer(s["epoch"])
             and set(s["stores"]) == STORES and all(v["health"] == "OK" for v in s["stores"].values()))
    return s["epoch"]


def _energy(data, now):
    count = data["window_measured_jobs"]
    _require(_integer(count) and data["running"] is True and data["operator_hold"] is False
             and 0 <= _age(data["computed_at"], now) <= 60)
    if count == 0:
        return 0
    age, joules = data["window_max_age_s"], data["window_joules_measured_total"]
    _require(data["window_fresh"] is True and data["window_joules_label"] == "MEASURED"
             and type(age) in (int, float) and math.isfinite(age)
             and 0 <= _age(data["last_window_measured_at"], now) < age
             and type(joules) in (int, float) and math.isfinite(joules) and joules > 0)
    return count


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _unique(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs))
    return result


def _client():
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    deadline = time.monotonic() + 60

    def get(url):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        request = Request(url, headers={"Accept": "application/json", "Cache-Control": "no-cache"})
        with opener.open(request, timeout=min(10, remaining)) as response:
            _require(response.status == 200)
            raw = response.read(MAX_BYTES + 1)
            _require(len(raw) <= MAX_BYTES and time.monotonic() <= deadline)
        result = json.loads(raw, object_pairs_hook=_unique)
        _require(isinstance(result, dict))
        return result

    return get


def observe(get=None, clock=None):
    """Collect anonymous observations. Output contains no response bodies or credentials."""
    get = get or _client()
    clock = clock or (lambda: datetime.now(timezone.utc))
    issues = []
    report = {"schema": "szl.observatory.runtime-check/v1", "execution_authorized": False,
              "issues": issues, "started_at": clock().isoformat()}

    def check(label, operation):
        try:
            value = operation()
            _require(value is not None)
            return value
        except HTTPError as exc:
            exc.close()
            issues.append(f"{label}:http_{exc.code}")
        except (OSError, HTTPException):
            issues.append(f"{label}:unavailable")
        except (ValueError, KeyError, AttributeError, IndexError, TypeError, OverflowError, RecursionError):
            issues.append(f"{label}:invalid")
        return None

    def revision(url, build=False):
        data = get(url)
        sha = data["build"]["revision"] if build else data["sha"]
        _require(_hex(sha))
        return sha

    def hub(label, sample):
        data = get(HUB)
        stage = data["runtime"]["stage"]
        sample["stage"] = stage if stage in (
            "RUNNING", "RUNNING_APP_STARTING", "RUNNING_BUILDING", "BUILDING",
            "APP_STARTING", "PAUSED", "SLEEPING", "RUNTIME_ERROR", "BUILD_ERROR"
        ) else "UNKNOWN"
        if stage != "RUNNING":
            issues.append(label + ".hub:not_running")
        _require(_hex(data["sha"]) and _hex(data["runtime"]["sha"]))
        if data["runtime"]["sha"] != data["sha"]:
            issues.append(label + ".hub:revision_mismatch")
        return data["runtime"]["sha"]

    def sample(label, data):
        data["hub"] = check(label + ".hub", lambda: hub(label, data))
        data["space"] = check(label + ".space", lambda: revision(SPACE + "/api/build-info", True))
        data["site"] = check(label + ".site", lambda: revision(SITE + "/api/build-info", True))
        writer = check(label + ".storage", lambda: _writer(get(API + "/storage/status")))
        raw = check(label + ".series", lambda: get(API + "/series-a/status"))
        return writer, raw

    def selected():
        return check("publisher", lambda: _publisher(get(RUNS)))

    before, after = {}, {}
    report.update(before=before, after=after)
    before["main"] = check("before.main", lambda: revision(MAIN))
    run = selected()
    first_epoch, first = sample("before", before)
    if run is not None:
        run_id, attempt = run["id"], run["run_attempt"]
        report.update(run_id=run_id, run_attempt=attempt, run_source=run["head_sha"])
        outcome = run["conclusion"]
        report["publisher"] = outcome if outcome in ("success", "failure", "cancelled", "skipped") else "unknown"
        if run["head_sha"] != before["main"]:
            issues.append("publisher:source_mismatch")
        if run["status"] != "completed" or run["conclusion"] != "success":
            issues.append("publisher:unsuccessful_or_pending")
        url = f"{GH}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100"
        gates = check("jobs", lambda: _job_summary(run, get(url)))
        report["gates"] = gates
        if gates:
            issues.extend(f"job.{key}:{value}" for key, value in gates.items() if value != "success")
    pool = check("pool_read", lambda: get(API + "/compute-pool/v1"))
    energy = check("energy_read", lambda: get(API + "/energy/operator/status"))
    last_epoch, last = sample("after", after)
    latest = selected()
    after["main"] = check("after.main", lambda: revision(MAIN))
    now = clock()
    report["observed_at"] = now.isoformat()
    if not 0 <= _age(report["started_at"], now) <= 60:
        issues.append("observation:time_window")
    fields = ("id", "run_attempt", "head_sha", "status", "conclusion")
    if run and latest and any(run[k] != latest[k] for k in fields):
        issues.append("publisher:changed")
    if before != after or first_epoch != last_epoch:
        issues.append("runtime:changed")
    if not all(d["main"] == d["space"] == d["site"] for d in (before, after)):
        issues.append("source:disagreement")
    bindings = []
    for name, series, rev in (("before", first, before), ("after", last, after)):
        if series is not None:
            if isinstance(series, dict) and isinstance(series.get("runtime_source_identity"), dict):
                reason = series["runtime_source_identity"].get("error")
                if reason in ("GITHUB_READ_RATE_LIMITED", "RUNTIME_IDENTITY_NOT_VERIFIED",
                              "RUNTIME_PUBLISHER_RUN_MISMATCH", "RUNTIME_IDENTITY_UNAVAILABLE"):
                    issues.append(f"{name}.identity:{reason}")
                    continue
            bindings.append(check(name + ".identity", lambda: _series(series, rev["space"], rev["hub"], now)))
    if len(bindings) == 2 and all(bindings):
        if bindings[0] != bindings[1]:
            issues.append("runtime:boot_or_store_changed")
        start, end = first["storage"], last["storage"]
        if (end["receipt_count"] < start["receipt_count"]
                or end["last_receipt_sequence"] < start["last_receipt_sequence"]
                or ((end["last_receipt_sequence"] == start["last_receipt_sequence"])
                    != (end["chain_head"] == start["chain_head"]))):
            issues.append("storage:inconsistent_chain")
    if pool is not None:
        counts = report["pool"] = check("pool", lambda: _pool(pool, now))
        if counts and counts["serving"] == 0:
            issues.append("pool:no_serving_node")
    if energy is not None:
        samples = report["window_measured_jobs"] = check("energy", lambda: _energy(energy, now))
        if samples == 0:
            issues.append("energy:no_measured_window")
    report["status"] = "HOLD" if issues else "OBSERVED"
    return report


def run_check():
    report = observe()
    print(json.dumps(report, sort_keys=True, allow_nan=False))
    return 0 if report["status"] == "OBSERVED" else 2


if __name__ == "__main__":
    raise SystemExit(run_check())
