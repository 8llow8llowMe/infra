"""Focused regression tests for reusable dashboard navigation."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("operations_renderer", HERE / "render-operations-dashboard.py")
renderer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(renderer)


class OperationsDashboardTest(unittest.TestCase):
    def setUp(self):
        example = HERE / "dashboard-templates/operations/profile.example.json"
        self.profile = json.loads(example.read_text(encoding="utf-8"))

    def test_profiles_render_their_own_links_and_selectors(self):
        before = json.loads(renderer.render(self.profile))
        other = self.profile | {
            "uid": "another-operations",
            "prometheus_uid": "another-prom",
            "host_label": "machine",
            "node_jobs": ["host.metrics"],
            "scrape_jobs": ["another-service"],
            "dashboard_groups": [{"title": "Another", "tags": ["another"]}],
            "tool_links": [{"title": "Another console", "url": "/d/another"}],
        }
        after_text = renderer.render(other)
        after = json.loads(after_text)
        self.assertEqual(before["links"][1]["tags"], ["example"])
        self.assertEqual(after["links"][0]["tags"], ["another"])
        self.assertEqual(after["links"][1]["url"], "/d/another")
        self.assertFalse(after["links"][0]["includeVars"])
        self.assertNotIn("console.example.com", after_text)
        self.assertNotIn("__OPS_", after_text)
        self.assertEqual(after["panels"][0]["datasource"]["uid"], "another-prom")
        self.assertEqual(after["templating"]["list"][0]["query"], "another-service")
        self.assertIn("host\\\\.metrics", after["templating"]["list"][1]["query"])
        self.assertIn("machine=~", after["panels"][4]["targets"][0]["expr"])

    def test_rejects_unsafe_links_and_bad_labels(self):
        for unsafe in ("javascript:alert(1)", "//example.com", "https://username:password@example.com/"):
            with self.subTest(unsafe=unsafe), self.assertRaises(ValueError):
                renderer.render(self.profile | {"tool_links": [{"title": "Invalid", "url": unsafe}]})
        with self.assertRaises(ValueError):
            renderer.render(self.profile | {"host_label": "host=~.*"})

    def test_another_dashboard_uid_is_preserved(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "dashboard.json"
            renderer.write_dashboard(output, renderer.render(self.profile))
            content = output.read_bytes()
            with self.assertRaises(ValueError):
                renderer.write_dashboard(output, renderer.render(self.profile | {"uid": "different"}))
            self.assertEqual(output.read_bytes(), content)


if __name__ == "__main__":
    unittest.main()
