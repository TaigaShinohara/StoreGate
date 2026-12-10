import argparse
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import update as updating
from storegate import database, execute, fetch

PLIST = "<plist><dict>{}</dict></plist>"
HEALTH = "<key>NSHealthShareUsageDescription</key><string>a</string>"
WRITE = "<key>NSHealthUpdateUsageDescription</key><string>b</string>"


class UpdateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.folder, self.repo, self.metadata = root / "workspace", root / "app", root / "metadata"
        (self.repo / "ios").mkdir(parents=True)
        self.metadata.mkdir()
        (self.metadata / "subtitle.txt").write_text("新しいサブタイトル\n")
        (self.metadata / "description.txt").write_text("一行目\n二行目\n")
        self.write("ios/Info.plist", PLIST.format(HEALTH + WRITE))
        self.write("db.dart", "int get schemaVersion => 8;\n")
        self.git("init", "-q")
        self.commit("published")
        self.git("tag", "v1.0")
        for name, replacement in (("storegate.device_inventory", None), ("storegate.audit", None)):
            patcher = patch(name, return_value=replacement)
            self.audit = patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, name, text):
        (self.repo / name).write_text(text)

    def git(self, *argv):
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *argv], check=True, capture_output=True)

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-qm", message)

    def run_command(self, command, **args):
        with database(self.folder) as db:
            return execute(self.folder, db, argparse.Namespace(command=command, **args))

    def adopt(self, **extra):
        values = {"app": None, "name": "Sample Bar", "repo": self.repo, "bundle": "dev.storegatetest.bar",
                  "method": "flutter", "platform": "ios", "version": "1.1.0", "build": "7", "published_version": "1.0",
                  "published_ref": "v1.0", "store_id": "1234567890", "metadata": self.metadata, "pack": None}
        return self.run_command("update", **{**values, **extra})["update"]

    def record(self, item, outcome="ok", note="確認した", values=None, source=None):
        return self.run_command("update-record", id="sample-bar/ios/1.1.0/7/production", item=item, outcome=outcome,
                                note=note, values_json=None if values is None else json.dumps(values), source=source)

    def rows(self, report):
        rows = [row for group in report["remaining"].values() for row in group] + report["done"]
        return {row["id"]: row for row in rows}

    def test_a_published_app_is_adopted_audited_and_gated(self):
        report = self.adopt()
        self.assertTrue(self.audit.called)
        self.assertFalse(report["ready"])
        self.assertEqual("ok", self.rows(report)["source.permission_diff"]["state"])
        self.assertTrue(any("年齢制限" in text for text in report["person_requests"]))
        self.assertTrue(any(text.startswith("開始時の確認") for text in report["person_requests"]))
        with database(self.folder) as db:
            release = fetch(db, "releases", report["id"])
        self.assertIs(False, release["first"])
        status = self.run_command("status", id=report["id"])
        check = next(item for item in status["checks"] if item["name"] == "update_readiness")
        self.assertEqual("pending", check["state"])

    def test_a_lost_purpose_string_and_a_schema_change_are_reported(self):
        self.write("ios/Info.plist", PLIST.format(HEALTH))
        self.write("db.dart", "int get schemaVersion => 12;\n")
        report = self.adopt()
        rows = self.rows(report)
        self.assertEqual("needs_change", rows["source.permission_diff"]["state"])
        self.assertIn("NSHealthUpdateUsageDescription", rows["source.permission_diff"]["note"])
        self.assertIn("schemaVersion 12", rows["source.data_migration"]["note"])
        self.assertEqual("open", rows["source.data_migration"]["state"])

    def test_the_required_iphone_size_is_judged_from_the_pixel_size(self):
        report = self.adopt()

        def state(*images):
            with database(self.folder) as db:
                release = fetch(db, "releases", report["id"])
                profile = json.loads(db.execute("SELECT data FROM profiles").fetchone()["data"])
                rows, _ = updating.evaluate(db, self.repo, profile["targets"]["ios"], release, {}, images)
            return next(row for row in rows if row["id"] == "store.screenshot_sizes")

        def shot(width, height, slot="iphone"):
            return {"locale": "ja", "slot": slot, "order": 1, "width": width, "height": height}

        # As before: no pack leaves the item open, and a pack with only the large iPhone size needs a change.
        self.assertEqual("open", state()["state"])
        large = state(shot(1290, 2796))
        self.assertEqual("needs_change", large["state"])
        self.assertIn("medium", large["note"])
        self.assertEqual("open", state(shot(1290, 2796), shot(1179, 2556, "iphone-medium"))["state"])
        # The size decides, not the folder: a medium image in the large folder counts, a large one named medium does not.
        self.assertEqual("open", state(shot(1179, 2556))["state"])
        self.assertEqual("needs_change", state(shot(1290, 2796, "iphone-medium"))["state"])

    def test_the_required_mac_size_is_judged_from_the_pixel_size(self):
        report = self.adopt(platform="macos")
        self.assertEqual("sample-bar/macos/1.1.0/7/production", report["id"])

        def state(*images):
            with database(self.folder) as db:
                release = fetch(db, "releases", report["id"])
                profile = json.loads(db.execute("SELECT data FROM profiles").fetchone()["data"])
                rows, _ = updating.evaluate(db, self.repo, profile["targets"]["macos"], release, {}, images)
            return next(row for row in rows if row["id"] == "store.screenshot_sizes")

        def shot(width, height):
            return {"locale": "ja", "slot": "mac", "order": 1, "width": width, "height": height}

        self.assertEqual("open", state()["state"])
        self.assertEqual("open", state(shot(2560, 1600))["state"])
        wrong = state(shot(1600, 1000))
        self.assertEqual("needs_change", wrong["state"])
        self.assertIn("Macの必須サイズ", wrong["note"])
        # The iPhone requirement is not applied to a Mac release.
        self.assertEqual("open", state(shot(2560, 1600), {**shot(1290, 2796), "order": 2})["state"])

    def test_without_the_published_ref_the_diff_stays_open(self):
        report = self.adopt(published_ref=None)
        self.assertEqual("open", self.rows(report)["source.permission_diff"]["state"])

    def test_android_permissions_ignore_removals_and_debug_manifests(self):
        found = updating.facts({"app/src/main/AndroidManifest.xml":
                                '<uses-permission android:name="a.CAMERA"/>'
                                '<uses-permission android:name="a.GONE" tools:node="remove"/>'})
        self.assertEqual({"a.CAMERA"}, found["android_permissions"])
        self.assertIsNone(updating.relevant("app/src/debug/AndroidManifest.xml"))

    def test_listing_is_compared_without_keeping_the_screen_text(self):
        self.adopt()
        old = self.record("store.listing_text", outcome=None, note=None,
                          values={"ja": {"subtitle": "AIの古い説明", "description": "一行目\n二行目"}})
        self.assertEqual("needs_change", old["recorded"]["state"])
        self.assertNotIn("AIの古い説明", old["recorded"]["note"])
        new = self.record("store.listing_text", outcome=None, note=None,
                          values={"ja": {"subtitle": "新しいサブタイトル", "description": "一行目\r\n二行目\r\n"}})
        self.assertEqual("ok", new["recorded"]["state"])
        with self.assertRaises(ValueError):
            self.record("store.listing_text", note="見た")

    def test_all_items_resolved_passes_and_a_source_change_reopens_source_items(self):
        report = self.adopt(published_ref=None)
        with patch("storegate.artifact_status", return_value={"name": "artifact", "state": "pass", "sha256": "a" * 64,
                                                            "message": "ok", "sdk": None}):
            for identifier in self.rows(report):
                if identifier == "store.listing_text":
                    self.record(identifier, outcome=None, note=None,
                                values={"ja": {"subtitle": "新しいサブタイトル", "description": "一行目\n二行目"}})
                else:
                    self.record(identifier, outcome="not_applicable")
            done = self.run_command("update-status", id=report["id"])["update"]
            self.assertTrue(done["ready"], done["remaining"])
            self.write("db.dart", "int get schemaVersion => 9;\n")
            changed = self.run_command("update-status", id=report["id"])["update"]
        self.assertEqual("stale", self.rows(changed)["source.data_migration"]["state"])
        self.assertEqual("not_applicable", self.rows(changed)["store.age_rating"]["state"])

    def test_notes_with_contacts_and_unsigned_device_results_are_refused(self):
        self.adopt()
        for item, note in (("store.review_info", "someone@example.org に変更"), ("device.overwrite_update", "引き継げた")):
            with self.assertRaises(ValueError):
                self.record(item, note=note)
        with self.assertRaises(ValueError):
            self.record("store.unknown")

    def test_adopting_again_keeps_the_profile_and_saved_release_values(self):
        first = self.adopt()
        with database(self.folder) as db:
            before = fetch(db, "profiles", "sample-bar")
        again = self.adopt(app="sample-bar", name=None, repo=None, bundle=None, method=None, metadata=None)
        with database(self.folder) as db:
            self.assertEqual(before, fetch(db, "profiles", "sample-bar"))
            self.assertEqual(str(self.metadata), fetch(db, "releases", first["id"])["metadata"])
        self.assertEqual(first["id"], again["id"])
        with self.assertRaises(ValueError):
            self.adopt(app="sample-bar", bundle="dev.storegatetest.other")

    def test_a_recorded_problem_is_not_overwritten_by_the_automatic_diff(self):
        self.adopt()
        self.record("source.permission_diff", outcome="needs_change", note="説明文の言い回しが違う")
        report = self.run_command("update-status", id="sample-bar/ios/1.1.0/7/production")["update"]
        self.assertEqual("needs_change", self.rows(report)["source.permission_diff"]["state"])

    def test_a_folder_outside_git_registers_nothing(self):
        outside = self.folder.parent / "plain"
        outside.mkdir()
        with self.assertRaises(ValueError):
            self.adopt(repo=outside)
        with database(self.folder) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM profiles").fetchone())

    def test_the_new_version_must_differ_and_bad_input_is_refused(self):
        for extra in ({"version": "1.0"}, {"published_ref": "--output=x"}, {"name": None}):
            with self.assertRaises(ValueError):
                self.adopt(**extra)


if __name__ == "__main__":
    unittest.main()
