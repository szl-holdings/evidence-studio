# SZL Observatory

SZL Observatory is the evidence-first source of truth for the GitHub, Hugging Face, and Cloudflare analytics estate. It provides a validated snapshot contract, a FastAPI read API, a small operator frontend, and an immutable export shape suitable for a Hugging Face dataset.

The repository is deliberately provider-neutral. Production collection jobs should fetch authenticated exports from GitHub, Hugging Face, and Cloudflare, preserve the exact source URL and measurement window, and write a new snapshot. The local baseline is labelled `estimated` where it comes from an operating note rather than a live provider export.

## Run locally

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
python -m unittest discover -s tests -v
szl-observatory serve --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000>. API endpoints:

- `GET /healthz`
- `GET /api/v1/snapshot`
- `GET /api/v1/metrics?source=github`
- `GET /api/v1/monetization`
- `GET /api/v1/reconciliation`
- `GET /api/v1/x402`

Set `SZL_SNAPSHOT_FILE=/path/to/snapshot.json` to serve a validated export instead of the seed baseline.

For a live collection run, provide `GITHUB_TOKEN` and `HF_TOKEN` through the
runtime secret store and pass an operator-exported Cloudflare JSON file. The
collector requires a new filename on a filesystem with hard links. See the
[snapshot input and recovery contract](artifacts/README.md) before collecting.

```bash
szl-observatory collect artifacts/live-2026-11-15.json --cloudflare-export /secure/cloudflare-export.json
```

## Productization path

1. Keep this repository as the governed Python source of truth in `szl-holdings`.
2. Add authenticated provider collectors as separate modules; collectors return raw evidence plus normalized `Metric` objects.
3. Publish immutable snapshots to `SZLHOLDINGS/szl-observatory-snapshots` and link each snapshot to source revisions.
4. Deploy the API behind a governed Cloudflare Worker route. Meter requests at the edge, but recognize revenue only from verified settlement events.
5. Publish the Python package to the `szl-holdings` PyPI organization after CI, provenance, and release checks pass.

The first release also includes receipt hashing (`szl_observatory.receipts`), conflict reporting (`szl_observatory.reconcile`), adapter contracts (`szl_observatory.adapters`), Docker packaging, and Hugging Face dataset/model card templates.

Do not present seed values as live production analytics. The contract requires source, timestamp, status, and evidence URL for every metric.

## Observation state

The bundled snapshot is a dated preview. Unverified settlements and recognized
revenue are unknown. An unavailable metric has a JSON null value. An observed
zero is numeric. Convert old numeric placeholders for unavailable values to
null before importing. A window needs both timezone-aware bounds and must end
by the observation time. Reconciliation compares only like units and windows.

The snapshot endpoint returns a private ETag over its exact bytes. Refresh
revalidates the current snapshot. On a failed refresh the page keeps the last
successful view in memory with a stale warning. Loading another export still
requires starting the service with that snapshot.

## Check the running A11oy release

Run `szl-observatory runtime-check` to print one JSON observation on stdout.
Exit 2 means `HOLD`. Inspect `issues`, the two revision samples and the job
results. Exit 0 means `OBSERVED` for this sample only. Both outcomes set
`execution_authorized` to false. This command cannot deploy, approve a plan,
sign evidence or send inference requests.

The check makes anonymous GET requests to fixed public endpoints. It samples
main, the canonical Space, the public site, storage and the applicable publisher
on both sides of collection. Only inactive, skipped workflow completion triggers
are ignored. A missing job, skipped required step, incomplete list, mixed attempt,
rate limit, source change or change of writer or boot holds the observation.
The publisher lookup covers the latest 25 runs and at most 100 jobs for one
attempt. A verification-only run must still pass the execution, parity and final
source checks. The command never substitutes an older green run for a failed one.

Pool counts are cumulative. A qualified node can be ready without serving.
The check requires at least one serving node and a fresh measured energy window.
It does not establish which GPU served a request, independently verify a receipt
signature or attribute host energy to a job. Use the signed execution export and
the operator admission process for those decisions. No raw node details, upstream
response bodies or credentials are written to the report.
