import unittest

from space import server as sink
from space.calibration import validate_abstention_calibration


def calibration(**overrides):
    cal = {
        "schema": "evidence-studio.abstention-calibration/v1",
        "method": "crc",
        "alpha": 0.1,
        "lambda_hat": 0.62,
        "sample_count": 500,
        "source_receipt_hash": "sha256:" + "a" * 64,
    }
    cal.update(overrides)
    return cal


class CalibrationValidationTests(unittest.TestCase):
    def test_valid_crc_calibration(self):
        ok, reason = validate_abstention_calibration(calibration())
        self.assertTrue(ok, reason)

    def test_valid_clopper_pearson(self):
        ok, _ = validate_abstention_calibration(calibration(method="clopper_pearson"))
        self.assertTrue(ok)

    def test_valid_mondrian_with_family(self):
        ok, _ = validate_abstention_calibration(
            calibration(method="mondrian", family="authority_poison"))
        self.assertTrue(ok)

    def test_mondrian_without_family_fails_closed(self):
        ok, reason = validate_abstention_calibration(calibration(method="mondrian"))
        self.assertFalse(ok)
        self.assertIn("family", reason)

    def test_unknown_method_fails_closed(self):
        ok, _ = validate_abstention_calibration(calibration(method="semantic_entropy"))
        self.assertFalse(ok)

    def test_wrong_schema_fails_closed(self):
        ok, _ = validate_abstention_calibration(calibration(schema="other/v2"))
        self.assertFalse(ok)

    def test_bare_hash_fails_closed(self):
        ok, _ = validate_abstention_calibration(calibration(source_receipt_hash="a" * 64))
        self.assertFalse(ok)

    def test_uppercase_hash_fails_closed(self):
        ok, _ = validate_abstention_calibration(
            calibration(source_receipt_hash="sha256:" + "A" * 64))
        self.assertFalse(ok)

    def test_alpha_bounds_enforced(self):
        self.assertFalse(validate_abstention_calibration(calibration(alpha=0.0))[0])
        self.assertFalse(validate_abstention_calibration(calibration(alpha=1.0))[0])
        self.assertFalse(validate_abstention_calibration(calibration(alpha=True))[0])

    def test_lambda_hat_bounds_enforced(self):
        self.assertFalse(validate_abstention_calibration(calibration(lambda_hat=-0.1))[0])
        self.assertFalse(validate_abstention_calibration(calibration(lambda_hat=1.1))[0])

    def test_sample_count_must_be_positive_integer(self):
        self.assertFalse(validate_abstention_calibration(calibration(sample_count=0))[0])
        self.assertFalse(validate_abstention_calibration(calibration(sample_count=True))[0])
        self.assertFalse(validate_abstention_calibration(calibration(sample_count=500.0))[0])

    def test_unknown_field_fails_closed(self):
        ok, _ = validate_abstention_calibration(calibration(extra="surprise"))
        self.assertFalse(ok)

    def test_empty_family_fails_closed(self):
        ok, _ = validate_abstention_calibration(calibration(family=""))
        self.assertFalse(ok)

    def test_non_object_fails_closed(self):
        ok, _ = validate_abstention_calibration([calibration()])
        self.assertFalse(ok)


class MergeCalibrationTests(unittest.TestCase):
    def setUp(self):
        sink.LEDGER.clear()

    def test_allow_carries_calibration(self):
        cal = calibration(method="mondrian", family="authority_poison")
        rec = sink.merge("counsel", "calibrated packet", "", cal)
        self.assertEqual(rec["decision"], "ALLOW")
        self.assertEqual(rec["abstention_calibration"], cal)

    def test_legacy_merge_unchanged_without_calibration(self):
        rec = sink.merge("counsel", "plain packet", "")
        self.assertEqual(rec["decision"], "ALLOW")
        self.assertNotIn("abstention_calibration", rec)

    def test_calibration_is_hash_bound(self):
        cal = calibration()
        rec = sink.merge("counsel", "calibrated packet", "", cal)
        tampered = dict(cal)
        tampered["lambda_hat"] = 0.99
        self.assertNotEqual(rec["abstention_calibration"], tampered)


if __name__ == "__main__":
    unittest.main()
