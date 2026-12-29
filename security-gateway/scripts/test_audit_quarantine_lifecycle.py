import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("audit-quarantine-lifecycle.py")
SPEC = importlib.util.spec_from_file_location("audit_quarantine_lifecycle", SCRIPT)
LIFECYCLE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(LIFECYCLE)


class LifecycleAuditTest(unittest.TestCase):
    def setUp(self):
        self.expected, = LIFECYCLE.read_export(LIFECYCLE.EXAMPLE)

    def rule(self, **fields):
        return {"ID": "existing", "Status": "Enabled", **fields}

    def test_empty_and_exact_disabled_rule_pass(self):
        self.assertEqual(LIFECYCLE.audit([], self.expected), ("absent", []))
        self.assertEqual(LIFECYCLE.audit([self.expected], self.expected), ("disabled", []))

    def test_candidate_changes_fail(self):
        modified_filter = {"Prefix": "quarantine/"}
        candidates = [
            [{**self.expected, "Status": "Enabled"}],
            [{**self.expected, "Filter": modified_filter}],
            [{**self.expected, "Expiration": {"Days": True}}],
            [self.expected, self.expected],
        ]
        for rules in candidates:
            with self.subTest(rules=rules):
                _, findings = LIFECYCLE.audit(rules, self.expected)
                self.assertIn("candidate: expected one exact disabled quarantine rule", findings)

    def test_overlapping_rules_cover_global_parent_child_and_tag_only(self):
        rules = [
            self.rule(Expiration={"Days": 1}),
            self.rule(Filter={"Prefix": "approved/v1/"}, Transition={"Days": 1}),
            self.rule(Prefix="quarantine", Expiration={"Days": 1}),
            self.rule(Filter={"And": {"Prefix": "quarantine/sample"}}, NoncurrentVersionExpiration={"NoncurrentDays": 1}),
            self.rule(Filter={"Tag": {"Key": "owner", "Value": "test"}}, Expiration={"Days": 1}),
        ]
        _, findings = LIFECYCLE.audit(rules, self.expected)
        self.assertEqual(len(findings), len(rules))
        self.assertIn("approved/", findings[1])
        self.assertIn("quarantine/", findings[3])

    def test_unrelated_disabled_and_abort_only_rules_pass(self):
        rules = [
            self.rule(Filter={"Prefix": "products/"}, Expiration={"Days": 1}),
            self.rule(Filter={"Prefix": "quarantine-old/"}, Expiration={"Days": 1}),
            {**self.rule(Expiration={"Days": 1}), "Status": "Disabled"},
            self.rule(AbortIncompleteMultipartUpload={"DaysAfterInitiation": 1}),
        ]
        self.assertEqual(LIFECYCLE.audit(rules, self.expected), ("absent", []))

    def test_unknown_status_action_and_filter_fail_closed(self):
        rules = [
            {"Status": "Unknown"},
            self.rule(Filter={"Prefix": "quarantine/"}, UnknownAction={}),
            self.rule(Filter={"FutureFilter": "products/"}, Expiration={"Days": 1}),
        ]
        self.assertEqual(len(LIFECYCLE.audit(rules, self.expected)[1]), 3)

    def test_malformed_enabled_rules_cannot_appear_harmless(self):
        rules = [
            self.rule(Filter={"Prefix": "quarantine/"}),
            self.rule(AbortIncompleteMultipartUpload=None),
            self.rule(AbortIncompleteMultipartUpload={"DaysAfterInitiation": True}),
        ]
        self.assertEqual(len(LIFECYCLE.audit(rules, self.expected)[1]), 3)

    def test_cli_distinguishes_active_overlap_from_invalid_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "export.json"
            cases = [
                (json.dumps({"Rules": [self.rule(Expiration={"Days": 1})]}), 1),
                ('{"Rules":[],"Rules":[]}', 2),
                ('{"status":"error"}', 2),
                ('{"Rules":[]}', 0),
            ]
            for payload, exit_code in cases:
                with self.subTest(payload=payload):
                    path.write_text(payload, encoding="utf-8")
                    run = subprocess.run(
                        [sys.executable, str(SCRIPT), str(path)], capture_output=True, check=False,
                    )
                    self.assertEqual(run.returncode, exit_code)


if __name__ == "__main__":
    unittest.main()
