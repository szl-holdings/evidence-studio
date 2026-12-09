"""Abstention-calibration evidence for merge packets. Fail closed on invalid claims.

Schema: evidence-studio.abstention-calibration/v1

Absorbs the conformal risk-control leader moat (CIC, arXiv 2607.04430; SAFER,
ICLR 2026; conformal CoT aggregation): a per-family calibrated abstention
threshold is admissible as evidence only when it carries its finite-sample
provenance. A calibration claim without provenance is refused at ingestion,
never merged as unqualified evidence. This module validates structure only;
it does not verify the calibration math and asserts no guarantee.
"""
from __future__ import annotations

import re

CALIBRATION_SCHEMA = "evidence-studio.abstention-calibration/v1"

# Frozen enum: extensibility requires a schema major-version bump, not a
# silent extension (producer meditation, OUROBOROS LAP174).
METHODS = ("clopper_pearson", "crc", "mondrian")

# Nemotron discipline condition: bind to the exact verifier run with a
# canonical prefixed sha256, not a bare or non-canonical hash.
SHA256_PREFIXED = re.compile(r"^sha256:[0-9a-f]{64}$")

REQUIRED_FIELDS = ("schema", "method", "alpha", "lambda_hat", "sample_count",
                   "source_receipt_hash")


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_abstention_calibration(obj: object) -> tuple[bool, str]:
    """Return (ok, reason). Invalid calibration claims are refused, never merged."""
    if not isinstance(obj, dict):
        return False, "abstention_calibration must be a JSON object"
    unknown = sorted(set(obj) - set(REQUIRED_FIELDS) - {"family"})
    if unknown:
        return False, "unknown field(s): " + ", ".join(unknown)
    if obj.get("schema") != CALIBRATION_SCHEMA:
        return False, "schema must be " + CALIBRATION_SCHEMA
    method = obj.get("method")
    if method not in METHODS:
        return False, "method must be one of: " + ", ".join(METHODS)
    family = obj.get("family")
    if family is not None and (not isinstance(family, str) or not family):
        return False, "family must be a non-empty string when present"
    if method == "mondrian" and family is None:
        return False, "family is required when method is mondrian"
    alpha = obj.get("alpha")
    if not _is_number(alpha) or not 0.0 < float(alpha) < 1.0:
        return False, "alpha must be a number in (0, 1)"
    lambda_hat = obj.get("lambda_hat")
    if not _is_number(lambda_hat) or not 0.0 <= float(lambda_hat) <= 1.0:
        return False, "lambda_hat must be a number in [0, 1]"
    sample_count = obj.get("sample_count")
    if not isinstance(sample_count, int) or isinstance(sample_count, bool) or sample_count < 1:
        return False, "sample_count must be a positive integer"
    source_receipt_hash = obj.get("source_receipt_hash")
    if not isinstance(source_receipt_hash, str) or SHA256_PREFIXED.fullmatch(source_receipt_hash) is None:
        return False, "source_receipt_hash must be canonical sha256:<64 lowercase hex>"
    return True, "ok"
