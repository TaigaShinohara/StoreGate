import argparse
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

import pages
import start as guide
from storegate import ROOT, database, execute, save_config


def git(folder, *argv):
    subprocess.run(["git", "-C", str(folder), *argv], check=True, capture_output=True)


class PagesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "app"
        self.repo.mkdir()
        self.folder = self.root / "workspace"

    def start(self, answers=None, **flags):
        args = argparse.Namespace(command="start", answers_json=None if answers is None else json.dumps(answers),
                                  **{"finish": False, "register": False, **flags})
        with database(self.folder) as db:
            return execute(self.folder, db, args)["start"]

    def early(self, **extra):
        self.start({"platforms": "android", "app_source": "new", "name": "Simple Timer"})
        self.start({"bundle": "dev.storegatetest.simpletimer"})
        self.start({"default_language": "ja", "app_type": "app", "price_type": "free"})
        return self.start({"bundle_confirm": "yes", "framework": "flutter", "repo": str(self.repo), **extra})

    def test_the_place_is_asked_right_after_the_app_folder_and_before_the_version(self):
        report = self.early()
        self.assertEqual("pages", report["round"]["key"])
        keys = [q["key"] for q in report["round"]["questions"]]
        self.assertEqual(["pages_place"], keys)
        place = report["round"]["questions"][0]
        self.assertEqual(["existing", "github_pages", "own_site", "later", "pending"], [o["value"] for o in place["options"]])
        for word in ("URL", "メール"):
            self.assertIn(word, place["hint"])
        self.assertIn("リリースビルドを作る前", place["hint"])

    def test_the_recommendation_follows_the_folder_without_the_network(self):
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.assertEqual("github_pages", pages.recommend(self.repo)["place"])
        git(self.repo, "remote", "add", "origin", "https://github.com/example/app.git")
        self.assertTrue(pages.inspect(self.repo)["github_remote"])
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "privacy-policy.md").write_text("x")
        self.assertEqual("existing", pages.recommend(self.repo)["place"])
        report = self.early()
        labels = {o["value"]: o["label"] for o in report["round"]["questions"][0]["options"]}
        self.assertTrue(labels["existing"].endswith("（おすすめ）"))
        self.assertFalse(labels["github_pages"].endswith("（おすすめ）"))
        self.assertEqual("existing", report["pages"]["recommended"]["place"])
        self.assertNotIn("example/app", json.dumps(report, ensure_ascii=False))

    def test_a_decided_place_asks_whether_it_is_live_and_later_does_not(self):
        self.early()
        report = self.start({"pages_place": "github_pages"})
        self.assertEqual(["pages_status"], [q["key"] for q in report["round"]["questions"]])
        self.assertEqual("release", self.start({"pages_status": "planned"})["round"]["key"])

    def test_later_skips_the_status_and_is_called_out_with_its_deadline(self):
        self.early()
        report = self.start({"pages_place": "later"})
        self.assertEqual("release", report["round"]["key"])
        self.assertTrue(report["pages"]["undecided"])
        self.assertTrue(any("置き場所が未定" in note and "リリースビルドを作る前" in note for note in report["notes"]))
        self.assertTrue(any("置き場所を決める" in task for task in report["your_tasks"]))

    def test_no_url_or_address_can_be_saved_in_the_draft(self):
        self.early()
        for bad in ("https://example.com/privacy", "me@example.com"):
            with self.assertRaises(ValueError):
                self.start({"pages_place": bad})

    def test_the_policy_is_written_to_the_profile_and_survives_registration(self):
        self.early(pages_place="github_pages", pages_status="planned")
        self.start({"version": "1.0.0", "build": "1", "play_account": "personal"})
        self.start(finish=True)
        written = json.loads((self.folder / "starts" / "simple-timer" / "profile.json").read_text())
        target = written["targets"]["android"]
        self.assertEqual(("github_pages", "planned"), (target["public_pages"], target["public_pages_status"]))
        self.assertNotIn("http", json.dumps(written))
        self.assertEqual("registered", self.start(register=True)["state"])

    def test_check_uses_the_network_only_through_the_given_fetcher(self):
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        git(self.repo, "remote", "add", "origin", "git@github.com:example/app.git")
        seen = []

        def fetch(url):
            seen.append(url)
            return 404 if url.endswith("example/app") else 200
        result = pages.check(self.repo, ["https://pages.example.com/privacy", "http://insecure.example.com/x"], fetch)
        self.assertEqual("private_or_missing", result["repository"]["state"])
        self.assertEqual(["open", "rejected"], [row["state"] for row in result["urls"]])
        self.assertNotIn("/privacy", json.dumps(result))
        self.assertEqual(2, len(seen))
        self.assertEqual("public", pages.check(self.repo, [], lambda url: 200)["repository"]["state"])

    def test_start_itself_never_calls_the_network(self):
        called = []
        original = pages.probe
        pages.probe = lambda *a, **k: called.append(a)
        self.addCleanup(setattr, pages, "probe", original)
        self.early(pages_place="own_site", pages_status="live")
        self.start()
        self.assertEqual([], called)

    def test_pages_check_command_refuses_without_a_target(self):
        with database(self.folder) as db:
            with self.assertRaises(ValueError):
                execute(self.folder, db, argparse.Namespace(command="pages-check", repo=None, url=[]))
            result = execute(self.folder, db, argparse.Namespace(command="pages-check", repo=None, url=["ftp://x.example.com/a"]))
        self.assertEqual("rejected", result["pages_check"]["urls"][0]["state"])


class ResumeShowsPagesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        context = database(self.folder)
        self.db = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)

    def resume(self, **target):
        profile = {"id": "fixture", "name": "Fixture", "repo": str(ROOT), "targets": {"ios": {
            "platform": "ios", "bundle": "org.example.fixture", "locales": ["ja"], "build_method": "ci", "store_id": "42", **target}}}
        save_config(self.db, "profiles", profile)
        release = {"id": "fixture/ios/1.0.0/1/production", "app": "fixture", "platform": "ios", "version": "1.0.0",
                   "build": "1", "track": "production", "regions": ["JP"]}
        save_config(self.db, "releases", release)
        args = argparse.Namespace(command="resume", id=release["id"], phase="production", prepare=False, store=False,
                                  device=None, device_id=None)
        return execute(self.folder, self.db, args)["resume"]

    def pages_step(self, plan):
        return [item for item in plan["steps"] if item["code"] == "public_pages"]

    def test_an_undecided_place_is_a_blocked_owner_step_with_the_deadline(self):
        found = self.pages_step(self.resume(public_pages="later", public_pages_status="undecided"))
        self.assertEqual(1, len(found))
        self.assertEqual(("owner", "blocked"), (found[0]["owner"], found[0]["state"]))
        self.assertIn("未定", found[0]["reason"])
        self.assertIn("リリースビルドを作る前", found[0]["reason"])

    def test_a_decided_but_unpublished_place_waits_and_a_live_one_does_not_appear(self):
        found = self.pages_step(self.resume(public_pages="github_pages", public_pages_status="planned"))
        self.assertEqual("waiting", found[0]["state"])
        self.assertEqual([], self.pages_step(self.resume(public_pages="own_site", public_pages_status="live")))
        self.assertEqual([], self.pages_step(self.resume()))

    def test_a_value_outside_the_choices_is_refused(self):
        from storegate import profile_from
        profile = {"id": "fixture", "name": "Fixture", "repo": str(ROOT), "targets": {"android": {
            "bundle": "org.example.fixture", "build_method": "ci", "public_pages": "somewhere"}}}
        path = self.folder / "profile.json"
        path.write_text(json.dumps(profile))
        with self.assertRaises(ValueError):
            profile_from(path)


if __name__ == "__main__":
    unittest.main()
