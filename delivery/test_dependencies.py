import json
from pathlib import Path
import tempfile
import unittest

import dependencies
from intake import play_console_script

MANIFEST = ('<manifest><uses-permission android:name="android.permission.INTERNET"/>'
            '<uses-permission android:name="android.permission.FOREGROUND_SERVICE"/>'
            '<uses-permission android:name="android.permission.FOREGROUND_SERVICE_SPECIAL_USE"/></manifest>')


def app(folder):
    repo = Path(folder)
    (repo / "app" / "src" / "main").mkdir(parents=True)
    (repo / "app" / "build.gradle.kts").write_text(
        'dependencies {\n  implementation("com.google.mlkit:genai-prompt:1.0.0-beta1")\n'
        '  implementation("com.google.firebase:firebase-analytics:22.0.0")\n}\n')
    (repo / "app" / "src" / "main" / "AndroidManifest.xml").write_text(MANIFEST)
    return repo


class ScanTests(unittest.TestCase):
    def test_rules_name_their_sources_and_nothing_found_points_to_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual([], dependencies.scan(folder))
            for rule in dependencies.load()["rules"]:
                self.assertTrue(rule["sources"])
                self.assertTrue(all(item["url"].startswith("https://") and item["verified_on"] for item in rule["sources"]))

    def test_ml_kit_genai_points_to_the_ai_declaration_and_the_data_it_sends(self):
        with tempfile.TemporaryDirectory() as folder:
            rows = {row["id"]: row for row in dependencies.scan(app(folder))}
        genai = rows["MLKIT-GENAI"]
        self.assertEqual("yes", genai["answers"]["ai"])
        self.assertEqual("transmitted", genai["answers"]["data"])
        self.assertIn("identifiers", genai["answers"]["data_types"])
        self.assertTrue(any("報告" in text for text in genai["needs"]))
        self.assertIn("app/build.gradle.kts: com.google.mlkit:genai-prompt", genai["evidence"])
        self.assertNotIn("MLKIT-ANY", rows)
        self.assertIn("FIREBASE-ANALYTICS", rows)
        self.assertEqual(["TYPE_SPECIAL_USE"], dependencies.foreground_service_types(list(rows.values())))

    def test_summary_merges_the_answers_without_saving_any(self):
        with tempfile.TemporaryDirectory() as folder:
            result = dependencies.summary(dependencies.scan(app(folder)))
        self.assertEqual("found", result["state"])
        self.assertEqual("yes", result["answers"]["ai"])
        self.assertEqual({"identifiers", "usage", "diagnostics"}, set(result["answers"]["data_types"].split(",")))
        self.assertEqual("none", dependencies.summary([])["state"])


class PlayScriptTests(unittest.TestCase):
    release = {"id": "a/android/1/1/production", "platform": "android", "track": "production"}

    def test_foreground_service_and_content_rating_screens_come_from_the_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            findings = dependencies.scan(app(folder))
        screens = {item["screen"]: item for item in play_console_script({}, self.release, [], None, findings=findings)}
        service = screens["foreground_service"]
        self.assertEqual([{"field": "申告する種類", "value": "TYPE_SPECIAL_USE"}], service["enter"])
        self.assertTrue(any("動画" in text for text in service["decide"]))
        self.assertTrue(any("オンライン" in text for text in screens["content_rating"]["decide"]))
        self.assertTrue(any("識別子" in text for text in screens["data_safety"]["decide"]))
        self.assertTrue(any("報告" in text for text in screens["content_rating"]["decide"]))

    def test_without_findings_no_foreground_service_screen_is_added(self):
        names = [item["screen"] for item in play_console_script({}, self.release, [], None)]
        self.assertNotIn("foreground_service", names)
        values = {"regulated": "foreground_service"}
        names = [item["screen"] for item in play_console_script(values, self.release, [], None)]
        self.assertIn("foreground_service", names)


if __name__ == "__main__":
    unittest.main()
