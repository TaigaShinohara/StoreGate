#!/usr/bin/env python3
"""Tests the deadline rules in validate.py (#660, #661): a passed deadline needs an
owner, the effective, mandatory, and enforcement dates must be in order, and every
entry names its source and the day it was last read."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def day(offset):
    return (datetime.now(timezone.utc).date() + timedelta(days=offset)).strftime(
        "%Y-%m-%d"
    )


def entry(**over):
    base = {
        "id": "TEST-ENTRY",
        "jurisdiction": "Test",
        "law": "Test Act",
        "requirement": "Fixture",
        "effective_date": day(100),
        "grace_period": "none",
        "mandatory_date": day(100),
        "enforcement_date": day(100),
        "affected_repository_sections": "docs/APPLE.md",
        "priority": "high",
        "source_url": "https://example.org/act",
        "verified_on": day(-1),
    }
    base.update(over)
    return base


def run(*entries):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "deadlines.json")
        with open(path, "w") as f:
            json.dump({"deadlines": list(entries)}, f)
        env = dict(os.environ, DEADLINES_FILE=path)
        cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py")]
        result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return result.returncode, result.stdout + result.stderr


class TestPassedDeadlineNeedsOwner(unittest.TestCase):
    def test_passed_without_owner_fails(self):
        d = day(-8)
        rc, out = run(entry(effective_date=d, mandatory_date=d, enforcement_date=d))
        self.assertEqual(rc, 1, out)
        self.assertIn("passed", out)
        self.assertIn("absorbed_into", out)

    def test_passed_with_owner_is_ok(self):
        d = day(-8)
        rc, out = run(
            entry(
                effective_date=d,
                mandatory_date=d,
                enforcement_date=d,
                absorbed_into="docs/APPLE.md",
            )
        )
        self.assertEqual(rc, 0, out)

    def test_empty_owner_counts_as_missing(self):
        d = day(-8)
        rc, out = run(
            entry(
                effective_date=d,
                mandatory_date=d,
                enforcement_date=d,
                absorbed_into="  ",
            )
        )
        self.assertEqual(rc, 1, out)

    def test_seven_day_grace(self):
        d = day(-7)
        rc, out = run(entry(effective_date=d, mandatory_date=d, enforcement_date=d))
        self.assertEqual(rc, 0, out)
        self.assertIn("warning", out)


class TestDateOrder(unittest.TestCase):
    def test_effective_after_mandatory_fails(self):
        rc, out = run(
            entry(
                effective_date=day(120),
                mandatory_date=day(100),
                enforcement_date=day(130),
            )
        )
        self.assertEqual(rc, 1, out)
        self.assertIn("effective_date", out)

    def test_mandatory_after_enforcement_fails(self):
        rc, out = run(
            entry(
                effective_date=day(90),
                mandatory_date=day(100),
                enforcement_date=day(95),
            )
        )
        self.assertEqual(rc, 1, out)
        self.assertIn("enforcement_date", out)

    def test_ordered_and_equal_dates_are_ok(self):
        rc, out = run(
            entry(
                id="A",
                effective_date=day(90),
                mandatory_date=day(100),
                enforcement_date=day(110),
            ),
            entry(id="B"),
        )
        self.assertEqual(rc, 0, out)

    def test_dead_section_path_fails(self):
        rc, out = run(entry(affected_repository_sections="docs/NO-SUCH-FILE.md section 2"))
        self.assertEqual(rc, 1, out)
        self.assertIn("docs/NO-SUCH-FILE.md", out)

    def test_real_data_is_valid(self):
        cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py")]
        env = {k: v for k, v in os.environ.items() if k != "DEADLINES_FILE"}
        result = subprocess.run(cmd, capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class TestVersionsAgree(unittest.TestCase):
    """VERSION, the data files and CITATION.cff must name one release."""

    def run_with(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "VERSION")
            with open(path, "w") as f:
                f.write(text)
            env = {k: v for k, v in os.environ.items() if k != "DEADLINES_FILE"}
            env["VERSION_FILE"] = path
            cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py")]
            r = subprocess.run(cmd, capture_output=True, text=True, env=env)
        return r.returncode, r.stdout + r.stderr

    def test_mismatch_fails(self):
        rc, out = self.run_with("9.9.9\n")
        self.assertEqual(rc, 1, out)
        self.assertIn("9.9.9", out)
        self.assertIn("CITATION.cff", out)

    def test_real_version_matches(self):
        with open(os.path.join(ROOT, "VERSION")) as f:
            rc, out = self.run_with(f.read())
        self.assertEqual(rc, 0, out)



class TestSourceProvenance(unittest.TestCase):
    def strip(self, key):
        e = entry()
        del e[key]
        return e

    def test_missing_source_url_fails(self):
        rc, out = run(self.strip("source_url"))
        self.assertEqual(rc, 1, out)
        self.assertIn("source_url", out)

    def test_missing_verified_on_fails(self):
        rc, out = run(self.strip("verified_on"))
        self.assertEqual(rc, 1, out)
        self.assertIn("verified_on", out)

    def test_source_url_must_be_web_address(self):
        rc, out = run(entry(source_url="docs/APPLE.md"))
        self.assertEqual(rc, 1, out)
        self.assertIn("not a web address", out)

    def test_bad_verified_on_format_fails(self):
        rc, out = run(entry(verified_on="14 Nov 2026"))
        self.assertEqual(rc, 1, out)
        self.assertIn("verified_on", out)

    def test_future_verified_on_fails(self):
        rc, out = run(entry(verified_on=day(3)))
        self.assertEqual(rc, 1, out)
        self.assertIn("in the future", out)

    def test_stale_source_warns_but_passes(self):
        rc, out = run(entry(verified_on=day(-181)))
        self.assertEqual(rc, 0, out)
        self.assertIn("Re-read", out)

    def test_source_read_exactly_180_days_ago_is_quiet(self):
        rc, out = run(entry(verified_on=day(-180)))
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Re-read", out)

    def test_empty_source_note_fails(self):
        rc, out = run(entry(source_note="  "))
        self.assertEqual(rc, 1, out)
        self.assertIn("source_note", out)

    def test_source_note_is_optional(self):
        rc, out = run(entry())
        self.assertEqual(rc, 0, out)


def run_sizes(*entries):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "sizes.json")
        with open(path, "w") as f:
            json.dump({"version": "0", "screenshot_sizes": list(entries)}, f)
        env = dict(os.environ, SCREENSHOT_SIZES_FILE=path)
        cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py")]
        result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return result.returncode, result.stdout + result.stderr


def size_entry(**over):
    base = {"id": "TEST-SIZE", "family": "apple", "kind": "iphone", "status": "verified", "title": "Test size",
            "sizes": [[100, 200], [200, 100]], "source_url": "https://example.org/sizes", "verified_on": day(-1),
            "source_note": "Fixture"}
    base.update(over)
    return base


class TestScreenshotSizes(unittest.TestCase):
    def test_a_verified_entry_passes(self):
        rc, out = run_sizes(size_entry())
        self.assertEqual(rc, 0, out)

    def test_a_broken_entry_fails(self):
        for over, word in (({"sizes": [[100, "200"]]}, "whole pixels"), ({"sizes": []}, "whole pixels"),
                           ({"sizes": [[100, 200], [100, 200]]}, "twice"), ({"verified_on": day(3)}, "in the future"),
                           ({"verified_on": None}, "verified_on"), ({"source_url": "docs/APPLE.md"}, "https"),
                           ({"source_note": " "}, "source_note"), ({"kind": ""}, "missing kind"),
                           ({"display_type": "X"}, "display type")):
            rc, out = run_sizes(size_entry(**over))
            self.assertEqual(rc, 1, over)
            self.assertIn(word, out, over)

    def test_an_unverified_entry_states_no_size(self):
        entry = size_entry(status="unverified")
        rc, out = run_sizes(entry)
        self.assertEqual(rc, 1, out)
        self.assertIn("unverified but states", out)
        del entry["sizes"], entry["verified_on"]
        rc, out = run_sizes(entry)
        self.assertEqual(rc, 0, out)

    def test_a_stale_read_warns_but_passes(self):
        rc, out = run_sizes(size_entry(verified_on=day(-181)))
        self.assertEqual(rc, 0, out)
        self.assertIn("Re-read", out)



def run_previews(change):
    with open(os.path.join(ROOT, "data", "store-app-preview-specs.json"), encoding="utf-8") as f:
        data = json.load(f)
    change(data)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "previews.json")
        with open(path, "w") as f:
            json.dump(data, f)
        env = dict(os.environ, APP_PREVIEW_SPECS_FILE=path)
        cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py")]
        result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return result.returncode, result.stdout + result.stderr


class TestAppPreviewSpecs(unittest.TestCase):
    def test_the_real_file_passes(self):
        rc, out = run_previews(lambda data: None)
        self.assertEqual(rc, 0, out)

    def test_a_broken_fact_fails(self):
        cases = (
            (lambda d: d["limits"].update(max_megabytes="500"), "whole numbers"),
            (lambda d: d["limits"].update(min_seconds=40), "above its maximum"),
            (lambda d: d["limits"].update(extensions=["mov"]), "extensions"),
            (lambda d: d["limits"].update(verified_on=day(3)), "in the future"),
            (lambda d: d["limits"].update(source_url="docs/APPLE.md"), "https"),
            (lambda d: d["codecs"][0].update(fourcc="h264x"), "four-character"),
            (lambda d: d["codecs"][0].pop("fourcc_source_url"), "fourcc_source_url"),
            (lambda d: d["codecs"][0].update(source_note=""), "source_note"),
            (lambda d: d["resolutions"][0].update(sizes=[[886, "1920"]]), "whole pixels"),
            (lambda d: d["resolutions"][0].update(sizes=[[886, 1920], [886, 1920]]), "twice"),
            (lambda d: d["resolutions"][0].update(kind="watch"), "kind"),
            (lambda d: d["resolutions"][0].update(status="unverified"), "unverified but states"),
            (lambda d: d["resolutions"].append(dict(d["resolutions"][0])), "listed twice"),
            (lambda d: d.pop("limits"), "Failed to parse"),
        )
        for change, word in cases:
            rc, out = run_previews(change)
            self.assertEqual(rc, 1, word)
            self.assertIn(word, out)

    def test_a_stale_read_warns_but_passes(self):
        rc, out = run_previews(lambda d: d["limits"].update(verified_on=day(-181)))
        self.assertEqual(rc, 0, out)
        self.assertIn("Re-read", out)



def run_lookup(change):
    with open(os.path.join(ROOT, "data", "store-lookup-facts.json"), encoding="utf-8") as f:
        data = json.load(f)
    change(data)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "lookup.json")
        with open(path, "w") as f:
            json.dump(data, f)
        env = dict(os.environ, LOOKUP_FACTS_FILE=path)
        cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py")]
        result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return result.returncode, result.stdout + result.stderr


class TestLookupFacts(unittest.TestCase):
    def test_the_real_file_passes(self):
        rc, out = run_lookup(lambda data: None)
        self.assertEqual(rc, 0, out)

    def test_a_broken_fact_fails(self):
        first = lambda d: d["lookup_facts"][0]
        unread = lambda d: next(e for e in d["lookup_facts"] if e["status"] == "unverified")
        cases = (
            (lambda d: first(d).update(source_url="docs/APPLE.md"), "https"),
            (lambda d: first(d).update(endpoint="http://lookup.example.com/"), "endpoint that is not"),
            (lambda d: first(d).pop("endpoint"), "needs the endpoint"),
            (lambda d: first(d).update(fact=""), "needs fact"),
            (lambda d: first(d).update(source_note=""), "needs source_note"),
            (lambda d: first(d).update(verified_on=day(3)), "in the future"),
            (lambda d: first(d).update(status="observed"), "must be verified or unverified"),
            (lambda d: unread(d).update(fact="The country parameter selects a storefront."), "unverified but states"),
            (lambda d: unread(d).update(verified_on=day(0)), "unverified but states"),
            (lambda d: d["lookup_facts"].append(dict(first(d))), "listed twice"),
            (lambda d: d.update(lookup_facts={}), "Failed to parse"),
        )
        for change, word in cases:
            rc, out = run_lookup(change)
            self.assertEqual(rc, 1, word)
            self.assertIn(word, out)

    def test_a_stale_read_warns_but_passes(self):
        rc, out = run_lookup(lambda d: d["lookup_facts"][0].update(verified_on=day(-181)))
        self.assertEqual(rc, 0, out)
        self.assertIn("Re-read", out)


def run_locales(data):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "locales.json")
        with open(path, "w") as f:
            json.dump(data, f)
        env = dict(os.environ, STORE_LOCALES_FILE=path)
        cmd = [sys.executable, os.path.join(ROOT, "scripts", "validate.py")]
        result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return result.returncode, result.stdout + result.stderr


def locales_data(apple=None, google=None, pairs=None):
    def store(codes, read=day(-1)):
        return {"source_url": "https://example.org/locales", "verified_on": read, "source_note": "Fixture",
                "locales": [{"name": code, "code": code} for code in codes]}
    return {"version": "0", "stores": {"apple": apple or store(["ja", "en-US"]), "google": google or store(["ja-JP", "en-US"])},
            "pairs": [{"apple": "ja", "google": "ja-JP", "basis": "same_name"}] if pairs is None else pairs}


class TestStoreLocales(unittest.TestCase):
    def test_a_read_list_with_matching_pairs_passes(self):
        rc, out = run_locales(locales_data())
        self.assertEqual(rc, 0, out)

    def test_a_pair_must_name_codes_both_lists_have(self):
        rc, out = run_locales(locales_data(pairs=[{"apple": "ja", "google": "ja", "basis": "same_name"}]))
        self.assertEqual(rc, 1, out)
        self.assertIn("google list does not have", out)

    def test_a_code_is_paired_once_and_the_basis_is_named(self):
        twice = [{"apple": "ja", "google": "ja-JP", "basis": "same_name"}, {"apple": "en-US", "google": "ja-JP", "basis": "same_name"}]
        rc, out = run_locales(locales_data(pairs=twice))
        self.assertEqual(rc, 1, out)
        self.assertIn("a second time", out)
        rc, out = run_locales(locales_data(pairs=[{"apple": "ja", "google": "ja-JP"}]))
        self.assertEqual(rc, 1, out)
        self.assertIn("basis", out)

    def test_each_list_needs_its_source_and_read_day(self):
        data = locales_data()
        del data["stores"]["google"]["verified_on"]
        data["stores"]["apple"]["source_url"] = "http://example.org"
        rc, out = run_locales(data)
        self.assertEqual(rc, 1, out)
        self.assertIn("'google' needs verified_on", out)
        self.assertIn("'apple' has a source_url", out)

    def test_an_old_read_warns_and_a_repeated_code_fails(self):
        data = locales_data()
        data["stores"]["apple"]["verified_on"] = day(-400)
        rc, out = run_locales(data)
        self.assertEqual(rc, 0, out)
        self.assertIn("Re-read", out)
        data["stores"]["google"]["locales"].append({"name": "Japanese", "code": "JA-jp"})
        rc, out = run_locales(data)
        self.assertEqual(rc, 1, out)
        self.assertIn("twice", out)


if __name__ == "__main__":
    unittest.main()
