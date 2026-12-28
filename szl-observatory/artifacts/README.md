# Snapshot artifact contract

The production collector must write a new immutable JSON snapshot here (or to the
configured Hugging Face dataset) with `schema_version=szl.observatory.snapshot/v1`.

To generate a separate local preview, choose an unused filename.

```bash
PYTHONPATH=src python -m szl_observatory.cli export artifacts/new-preview.json
PYTHONPATH=src python hf_templates/kernel.py --snapshot artifacts/new-preview.json
```

Seed values are explicitly labelled `estimated` where they originate from operating
notes. They must be reconciled with live provider exports before being presented as
current analytics.

## Publication and recovery

Both `export` and `collect` create a new file in an existing trusted directory.
Choose a unique destination for each snapshot. The writer flushes a private
temporary file in that directory, then publishes the completed file with a
hard link. An occupied name, including a dangling symlink, fails without
replacement. Filesystems must support hard links. On POSIX the writer also
syncs the directory. Make exports available to the reader under the same
account or through the deployment's existing access controls.

An interruption can leave an unpublished `.observatory-*.tmp` file. Only
the destination JSON file is a snapshot. If directory sync fails after
publication, a complete file can already exist even though the command
reported failure. Inspect it before choosing a new destination. This protects
against concurrent collectors. It does not enforce retention against other
programs that can modify files.

The Cloudflare input is a flat JSON object with at least one metric and
an optional `evidence_url`. Use a nonnegative finite number for a count
and null when unavailable. Duplicate fields, empty names, surrounding
whitespace in names, nested objects, numeric strings and booleans are
rejected as a whole. Convert older exports containing metadata into this
format before running collection.
