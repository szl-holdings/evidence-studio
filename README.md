---
title: Evidence Studio
emoji: ⚖️
colorFrom: yellow
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
license: apache-2.0
suggested_hardware: cpu-basic
short_description: Merge sink. One writer. Receipts, not a flagship.
---

# Evidence Studio

<!-- szl:header v1 -->
<!-- Native identity: szl-brand@4309f6fce89179331b0b3ed8c99494e76c5be256; Orbit v2 icon. -->
<p>
  <a href="https://github.com/szl-holdings">
    <img src="https://raw.githubusercontent.com/szl-holdings/szl-brand/4309f6fce89179331b0b3ed8c99494e76c5be256/kit/logos/orbit-v2/suite/szl-icon-32.svg" alt="SZL Holdings — Orbit v2" width="32" height="32" />
  </a>
</p>

**Control before action. Evidence after.**

[Product](https://a-11-oy.com) · [Proof](https://a11oy.net) · [GitHub organization](https://github.com/szl-holdings)
<!-- /szl:header -->

Canonical merge sink for holographic and receipt Spaces. **One writer.**
Packet sources stay listed. This Space does not delete them.

Only candidate Spaces listed in the recorded public Hub observation are packet
sources (`GET /api/packets`).
`space/server.py` holds the candidate list and each candidate's class; that is
policy. Existence is read from the generated public Hub inventory that
`szl-holdings/a11oy-net` publishes at `https://a11oy.net/public-inventory.json`.
`scripts/refresh_hub_spaces.py` fetches it, checks its schema, organization,
space count and `content_sha256`, and writes the public Space ids with that
observation's `observed_at` to `space/hub_spaces.json`. The sink reads only
that file. A candidate it does not list is not a source, and its packets fail
closed as unknown. So does every packet when the file is missing or invalid.
The sink checks the generated schema, provenance fields, sorted unique organization
IDs and a real UTC timestamp that is not in the future. Valid historical
observations keep their original timestamp and membership; no expiry policy is
introduced. `/healthz` reports the observation as `sources_observed_at` (null
when unavailable). Membership and ALLOW receipts do not establish current
availability or readiness. The stored digest is provenance metadata, not
authentication; this reduced file cannot revalidate the full inventory digest.

The public inventory does not observe private Spaces (`private_assets:
NOT_OBSERVED`). A private candidate, such as `a11oy-factory` in the
2026-09-29T15:33:59Z observation, therefore fails closed until the inventory
lists it. On 2026-09-29 six retired ids were also dropped from the candidate
list: `holographic`, `anatomy`, `cosmos`, `lyte-services`, `szl-real-estate`
and `szl-sovereign-os`. This repository's own standalone Space
(`evidence-studio`) is absent from that observation; this source makes no claim that it
is running.

To refresh the observation, run `python scripts/refresh_hub_spaces.py` and
commit `space/hub_spaces.json`. `--check` exits 1 when the committed file no
longer matches the live inventory, and writes nothing. CI never fetches it.
The schema must be a string and the Space count an integer (not a boolean or
floating-point value). Invalid metadata exits 2 and preserves the saved observation.

POST `/api/merge` accepts a known packet id and returns an UNSIGNED-honest
receipt. Accepted writes are serialized on the server-authoritative ledger
head. A nonempty `prev_hash` must be exact canonical lowercase SHA-256 hex and
must equal that head; whitespace is rejected, never normalized away. A missing
or empty-string precondition retains automatic ancestry selection. Rejected
ancestry does not append to the ledger. Unknown packets fail closed. Energy
UNAVAILABLE. Λ = Conjecture 1.

Not a second flagship. Not live inference. BIND_AS_A11OY_PACKAGE.

Source: [szl-holdings/evidence-studio](https://github.com/szl-holdings/evidence-studio).
Hub writes go through Immune.

## Scope and data boundary

The excerpt does not establish a non-clinical scope; clinical status is UNKNOWN. The ledger is publicly readable, so confidential evidence must not be submitted. `GET /api/packets`, `/api/ledger`, and `/healthz` remain public.

## HTTP writer boundary

The public page is a read-only catalog. Selecting a packet does not create a
receipt. `GET /api/packets`, `/api/ledger`, and `/healthz` remain public; do not
submit confidential evidence because the ledger is publicly readable.

`POST /api/merge` is reserved for a trusted backend. Configure
`EVIDENCE_STUDIO_WRITE_TOKEN` in the service's secret store with a high-entropy
value of at least 32 bytes and no whitespace. The backend sends that value in
the `Authorization: Bearer` header over HTTPS. Never put it in frontend code,
browser storage, repository files, receipts, or logs. No credential is provisioned
by this source change. An absent/invalid configuration returns 503; missing or
incorrect authorization returns 401 without reading the request body or appending
to the ledger.

Authorized requests require `Content-Type: application/json`, one valid
`Content-Length`, at most 16 KiB, and a JSON object with string fields `packet`,
`evidence`, and `prev_hash` when supplied. Duplicate JSON keys and chunked
transfer encoding are rejected. Body reads have a five-second socket timeout.
These are input bounds, not a production rate limiter or complete denial-of-service
defense; deploy behind an appropriate reverse proxy.

This boundary authenticates the caller only. It does not verify evidence content,
provide durable storage, or turn an unsigned hash into a signature. The existing
ledger is process-local and is lost on restart. `/healthz` reports liveness, not
writer configuration or end-to-end readiness. The process-local lock prevents
concurrent accepted writes from forking this in-memory ledger; it does not
coordinate multiple processes or provide durable storage. Authentication and
ancestry are both checked before an accepted append. The HTTP contract and
receipt hash format are unchanged; direct non-string ancestry also fails closed.

### Opt-in single-node SQLite ledger candidate

The default remains the process-local demo. For processes sharing one
**trusted local POSIX filesystem with working SQLite locks**, provision a
persistent mounted volume, initialize its database once, then set
`EVIDENCE_STUDIO_LEDGER_DB` to that **absolute file path**:

```bash
python -m space.durable_ledger --init /mounted/volume/evidence-studio.sqlite3
python -m space.durable_ledger --verify /mounted/volume/evidence-studio.sqlite3
# Supply EVIDENCE_STUDIO_WRITE_TOKEN via the deployment secret manager.
EVIDENCE_STUDIO_LEDGER_DB=/mounted/volume/evidence-studio.sqlite3 python -m space.server
```

Bootstrap refuses an existing file. If one-time initialization fails and leaves
an empty or partial file, keep serving stopped, inspect it, and recover it
through an operator-controlled procedure; the server will not overwrite it.

The serving process **never creates a missing database**, falls back to RAM,
or acknowledges a write when configured storage is unavailable. It verifies
the full chain at startup and on reads/writes, uses a SQLite immediate
transaction to serialize head checks and inserts, and commits before returning
a successful response. Its DELETE journal with synchronous EXTRA is a
single-node durability setting, not proof of a provider's volume guarantees.
An invalid or disappeared database returns `LEDGER_UNAVAILABLE` (503) for
ledger reads/writes. `/healthz` remains liveness and reports
`ledger_storage=SQLITE_SINGLE_NODE`, `ledger_status`, and a null count when
storage is unavailable; neither label is a production readiness certificate.

In this mode, authenticated `POST /api/merge` additionally requires exactly
one `Idempotency-Key` header (1–128 ASCII letters, digits, `._:-`, starting
with a letter or digit). Missing is 428; malformed/duplicated is 400. A replay
of the same key and request returns the original receipt, even after restart;
reuse with different request data returns 409. Blocked decisions do not append
or reserve keys. The default demo mode retains its existing HTTP contract and
does **not** gain idempotency or restart durability.
Never put the writer token or confidential evidence into the public ledger.

**Not yet production-qualified:** a default Hugging Face Space container disk
is ephemeral; setting this path inside it does not make receipts persistent.
A separately provisioned storage volume with tested file locking, backup and
restore, independent authentication, external head anchoring for rollback
detection, and protected deployment/source readback are still needed. This
mode does not sign receipts or prove that submitted evidence is true.

Estate on Hugging Face: models, datasets and Spaces are published under the [SZLHOLDINGS](https://huggingface.co/SZLHOLDINGS) org.

## What this is NOT

- It is not live inference.
- It is not a public write interface: the public page is a read-only catalog, and `POST /api/merge` is reserved for a trusted backend.
- It is not a deletion mechanism for packet sources; packet sources stay listed.
- It is not an observer of private Spaces: the public inventory reports `private_assets: NOT_OBSERVED`.
- It is not a signed-receipt service: `POST /api/merge` returns an UNSIGNED-honest receipt.
- It makes no claim that the standalone `evidence-studio` Space is running; that Space is absent from the Hub.
