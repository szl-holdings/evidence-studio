"""Historical observations must be well formed; validity is not live readiness."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from space import server as sink
from test_hub_spaces import refresh, synthetic_inventory, rehash


class ObservationValidationTests(unittest.TestCase):
    def setUp(self):
        self.document = refresh.derive(synthetic_inventory(["SZLHOLDINGS/counsel"]))

    def load(self, document):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "observation.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            return sink.load_observation(path)

    def test_real_historical_dates_keep_exact_timestamp_and_membership(self):
        for timestamp in ("2000-02-29T00:00:00Z", "2000-02-29T00:00:00.123456Z"):
            doc = copy.deepcopy(self.document)
            doc["observation"]["observed_at"] = timestamp
            loaded = self.load(doc)
            self.assertEqual(loaded["observed_at"], timestamp)
            self.assertEqual(loaded["spaces"], frozenset(doc["spaces"]))
            self.assertEqual([s["id"] for s in sink.derive_sources(loaded)], ["counsel"])

    def test_invalid_dates_never_admit_sources(self):
        for timestamp in ("x", "", "0000-01-01T00:00:00Z", "2000-02-30T00:00:00Z",
                          "2000-01-01T24:00:00Z", "2000-01-01T00:00:00+00:00",
                          "9999-12-31T23:59:59Z", None):
            with self.subTest(timestamp=timestamp):
                doc = copy.deepcopy(self.document)
                doc["observation"]["observed_at"] = timestamp
                self.assertIsNone(self.load(doc))
                self.assertEqual(sink.derive_sources(self.load(doc)), ())

    def test_missing_or_wrong_provenance_fails_closed(self):
        replacements = {"url": "https://example.invalid/inventory.json", "inventory_schema": "other/v1",
                        "observation_mode": "PRIVATE", "private_assets": "OBSERVED",
                        "content_sha256": "not-a-digest"}
        for field, value in replacements.items():
            for missing in (False, True):
                with self.subTest(field=field, missing=missing):
                    doc = copy.deepcopy(self.document)
                    if missing:
                        del doc["observation"][field]
                    else:
                        doc["observation"][field] = value
                    self.assertIsNone(self.load(doc))
        for generator in (None, "other.py"):
            self.assertIsNone(self.load(dict(self.document, generated_by=generator)))

    def test_membership_is_canonical_and_empty_is_valid(self):
        for spaces in (["elsewhere/counsel"], ["SZLHOLDINGS/"],
                       ["SZLHOLDINGS/counsel"] * 2,
                       ["SZLHOLDINGS/counsel", "SZLHOLDINGS/ayllu"]):
            with self.subTest(spaces=spaces):
                self.assertIsNone(self.load(dict(self.document, spaces=spaces)))
        self.assertEqual(sink.derive_sources(self.load(dict(self.document, spaces=[]))), ())

    def test_generator_rejection_preserves_previous_observation(self):
        cases = []
        for timestamp in ("2000-02-30T00:00:00Z", "9999-12-31T23:59:59Z"):
            inv = synthetic_inventory(["SZLHOLDINGS/counsel"])
            inv["observed_at"] = timestamp
            cases.append(inv)
        for field in ("observation_mode", "claim_boundaries"):
            inv = synthetic_inventory(["SZLHOLDINGS/counsel"])
            inv.pop(field)
            cases.append(rehash(inv))
        with tempfile.TemporaryDirectory() as directory:
            source, output = Path(directory) / "inventory.json", Path(directory) / "observation.json"
            output.write_bytes(b"previous observation\n")
            for inv in cases:
                with self.subTest(inventory=inv):
                    source.write_text(json.dumps(inv), encoding="utf-8")
                    with patch.object(refresh, "OUTPUT", output):
                        self.assertEqual(refresh.main(["--inventory", str(source)]), 2)
                    self.assertEqual(output.read_bytes(), b"previous observation\n")

    def test_valid_generator_output_is_accepted(self):
        self.assertIsNotNone(self.load(refresh.derive(synthetic_inventory(["SZLHOLDINGS/counsel"]))))


if __name__ == "__main__":
    unittest.main()
