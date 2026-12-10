import json
from datetime import date, timedelta
from pathlib import Path
import tempfile
import unittest

import screenshot_sizes
from screenshot_sizes import classify, nearest, report, required_gaps, size_classes


def entries():
    return json.loads(screenshot_sizes.DATA.read_text(encoding="utf-8"))["screenshot_sizes"]


def image(width, height, slot="iphone", locale="ja"):
    return {"locale": locale, "slot": slot, "order": 1, "width": width, "height": height}


def titles(width, height, kind=None):
    return [item["title"] for item in classify(width, height, kind)]


class ScreenshotSizeDataTests(unittest.TestCase):
    def test_every_entry_names_apples_page_and_the_day_it_was_read(self):
        self.assertTrue(entries())
        for entry in entries():
            self.assertTrue(entry["source_url"].startswith("https://developer.apple.com/"), entry["id"])
            self.assertEqual("verified", entry["status"], entry["id"])
            self.assertTrue(entry["verified_on"] and entry["source_note"], entry["id"])

    def test_each_kind_has_the_one_required_size_apples_page_names(self):
        required = {entry["kind"]: entry["id"] for entry in entries() if entry.get("required")}
        self.assertEqual({"iphone": "APPLE-SHOT-IPHONE-DYNAMIC-ISLAND-MEDIUM", "ipad": "APPLE-SHOT-IPAD-13",
                          "mac": "APPLE-SHOT-MAC", "tv": "APPLE-SHOT-APPLE-TV", "vision": "APPLE-SHOT-APPLE-VISION-PRO",
                          "watch": "APPLE-SHOT-APPLE-WATCH"}, required)
        self.assertEqual(len(required), sum(1 for entry in entries() if entry.get("required")))
        self.assertEqual(["APPLE-SHOT-APPLE-WATCH"], [entry["id"] for entry in entries() if entry.get("same_size_across_locales")])
        # iPhone Duo is not in the page's required list yet, and no page read says App Store Connect does not take it.
        duo = next(entry for entry in entries() if entry["id"] == "APPLE-SHOT-IPHONE-DUO")
        self.assertNotIn("required", duo)
        self.assertEqual({"id", "family", "kind", "status", "title", "sizes", "note", "source_url", "verified_on",
                          "source_note"}, set(duo))
        self.assertEqual(set(screenshot_sizes.DEVICE_LABEL), {kind for kinds in screenshot_sizes.PLATFORM_KINDS.values()
                                                              for kind in kinds})

    def test_no_entry_states_a_display_type(self):
        # The pages read do not tie a pixel size to a ScreenshotDisplayType, so the data must not claim one.
        for entry in entries():
            self.assertFalse([key for key in entry if "display" in key.lower()], entry["id"])

    def test_every_listed_size_is_accepted_and_one_pixel_off_is_refused(self):
        classes, problem = size_classes()
        self.assertIsNone(problem)
        self.assertEqual(len(entries()), len(classes))
        listed = {(item["kind"], size) for item in classes for size in item["sizes"]}
        for item in classes:
            for width, height in item["sizes"]:
                self.assertIn(item["id"], [m["id"] for m in classify(width, height, item["kind"], classes)])
                for near in ((width + 1, height), (width - 1, height), (width, height + 1), (width, height - 1)):
                    if (item["kind"], near) not in listed:
                        self.assertEqual([], classify(*near, item["kind"], classes), (item["id"], near))


class ClassifyTests(unittest.TestCase):
    def test_iphone_and_ipad_sizes_are_accepted_in_both_orientations(self):
        self.assertEqual(["iPhone with Dynamic Island (large display)"], titles(1290, 2796, "iphone"))
        self.assertEqual(["iPhone with Dynamic Island (large display)"], titles(2796, 1290, "iphone"))
        self.assertEqual(["iPhone with Dynamic Island (medium display)"], titles(1206, 2622, "iphone"))
        self.assertEqual(['iPad 11" display'], titles(2360, 1640, "ipad"))

    def test_a_landscape_size_is_the_one_apple_lists_not_the_portrait_size_rotated(self):
        self.assertEqual(['iPhone with Home Button (4" display)'], titles(640, 1096, "iphone"))
        self.assertEqual(['iPhone with Home Button (4" display)'], titles(1136, 600, "iphone"))
        self.assertEqual([], titles(1096, 640, "iphone"))
        self.assertEqual(['iPad 9.7" display'], titles(2048, 1496, "ipad"))
        self.assertEqual([], titles(2008, 1536, "ipad"))

    def test_2048_by_2732_is_the_13_inch_size_first_and_the_12_9_inch_size_second(self):
        for size in ((2048, 2732), (2732, 2048)):
            self.assertEqual(['iPad 13" display', 'iPad 12.9" display'], titles(*size, "ipad"))
        self.assertEqual(['iPad 13" display'], titles(2064, 2752, "ipad"))

    def test_mac_tv_vision_and_watch_are_one_orientation_only(self):
        for size in ((1280, 800), (1440, 900), (2560, 1600), (2880, 1800)):
            self.assertEqual(["Mac"], titles(*size, "mac"))
            self.assertEqual([], titles(size[1], size[0], "mac"))
        self.assertEqual([], titles(1080, 1920, "tv"))
        self.assertEqual([], titles(2160, 3840, "vision"))
        self.assertEqual([], titles(514, 422, "watch"))

    def test_a_size_shared_by_two_kinds_is_told_apart_by_the_kind(self):
        self.assertEqual(["Apple TV"], titles(3840, 2160, "tv"))
        self.assertEqual(["Apple Vision Pro"], titles(3840, 2160, "vision"))
        self.assertEqual(["Apple TV", "Apple Vision Pro"], titles(3840, 2160))

    def test_a_size_no_device_lists_is_refused(self):
        for size in ((1080, 1920), (1291, 2796), (1, 1), (0, 0), (2048, 2733)):
            self.assertEqual([], titles(*size))


class ReportTests(unittest.TestCase):
    def test_images_of_one_size_are_counted_together_and_named(self):
        rows = report([image(1290, 2796), image(1290, 2796), image(1290, 2796)])
        self.assertEqual(1, len(rows))
        row = rows[0]
        self.assertEqual(("accepted", 3, "APPLE-SHOT-IPHONE-DYNAMIC-ISLAND-LARGE"), (row["state"], row["count"], row["class"]))
        self.assertIn("3 枚（1290×2796）", row["message"])
        self.assertIn("として扱えます", row["message"])
        self.assertTrue(row["source_url"].startswith("https://") and row["verified_on"])

    def test_two_sizes_in_one_folder_are_reported_apart(self):
        rows = report([image(1290, 2796), image(1179, 2556)])
        self.assertEqual({"APPLE-SHOT-IPHONE-DYNAMIC-ISLAND-LARGE", "APPLE-SHOT-IPHONE-DYNAMIC-ISLAND-MEDIUM"},
                         {row["class"] for row in rows})

    def test_the_12_9_inch_size_is_named_beside_the_13_inch_one(self):
        row = report([image(2048, 2732, "ipad")])[0]
        self.assertEqual(("APPLE-SHOT-IPAD-13", ["APPLE-SHOT-IPAD-129"]), (row["class"], row["also"]))
        self.assertIn('12.9" display', row["message"])

    def test_a_size_apple_does_not_list_is_refused_without_a_guess(self):
        row = report([image(1080, 1920)])[0]
        self.assertEqual("rejected", row["state"])
        self.assertNotIn("class", row)
        self.assertIn("扱えません", row["message"])
        self.assertIn("公式ページにこの寸法はありません", row["message"])

    def test_a_refused_size_names_up_to_two_listed_sizes_close_to_it(self):
        row = report([image(1180, 2556)])[0]
        self.assertEqual("rejected", row["state"])
        self.assertNotIn("class", row)
        self.assertEqual([(1179, 2556), (1170, 2532)], [(near["width"], near["height"]) for near in row["nearest"]])
        self.assertIn("近い公式サイズ: 1179×2556（iPhone with Dynamic Island (medium display)）", row["message"])

    def test_an_ipad_size_in_the_iphone_folder_is_refused_and_says_whose_size_it_is(self):
        row = report([image(2064, 2752, "iphone")])[0]
        self.assertEqual("rejected", row["state"])
        self.assertIn('iPad 13" display', row["message"])
        self.assertEqual("rejected", report([image(1290, 2796, "ipad")])[0]["state"])

    def test_the_mac_folder_takes_the_four_mac_sizes_and_refuses_a_portrait_one(self):
        rows = report([image(*size, "mac") for size in ((1280, 800), (1440, 900), (2560, 1600), (2880, 1800))])
        self.assertEqual(["accepted"] * 4, [row["state"] for row in rows])
        self.assertEqual({"APPLE-SHOT-MAC"}, {row["class"] for row in rows})
        self.assertEqual("rejected", report([image(1600, 2560, "mac")])[0]["state"])
        self.assertEqual("rejected", report([image(1290, 2796, "mac")])[0]["state"])

    def test_an_iphone_duo_size_is_accepted_as_any_listed_size(self):
        # No page read says App Store Connect does not take iPhone Duo screenshots yet, so no waiting state is shown.
        for size in ((1398, 2034), (2853, 2007)):
            row = report([image(*size)])[0]
            self.assertEqual(("accepted", "APPLE-SHOT-IPHONE-DUO"), (row["state"], row["class"]))

    def test_google_play_folders_are_not_judged(self):
        self.assertEqual([], report([image(1080, 1920, "phone"), image(1024, 500, "feature"), image(512, 512, "icon")]))

    def test_each_language_is_reported_apart(self):
        rows = report([image(1290, 2796, locale="ja"), image(1290, 2796, locale="en-US")])
        self.assertEqual(["en-US", "ja"], [row["locale"] for row in rows])


class NearestTests(unittest.TestCase):
    def test_candidates_come_only_from_the_data_and_keep_the_orientation_and_kind(self):
        classes, _ = size_classes()
        listed = {tuple(size) for item in classes for size in item["sizes"]}
        for size, kind in (((1180, 2556), "iphone"), ((2556, 1180), "iphone"), ((2050, 2750), "ipad"),
                           ((1000, 1000), None), ((1300, 820), "mac")):
            found = nearest(*size, kind, classes)
            self.assertEqual(2, len(found), size)
            self.assertTrue(all((w, h) in listed for w, h, _ in found), size)
        self.assertEqual((2556, 1179), nearest(2556, 1180, "iphone", classes)[0][:2])
        self.assertEqual([(2048, 2732), (2064, 2752)], [item[:2] for item in nearest(2050, 2750, "ipad", classes)])
        self.assertEqual([], nearest(0, 0, "iphone", classes))
        self.assertEqual([], nearest(1000, 1000, "iphone", []))


class RequiredGapsTests(unittest.TestCase):
    def gaps(self, images, devices=None, default="ja", classes=None, problem=None):
        return required_gaps(images, classes, default, devices, problem)

    def test_a_medium_iphone_image_meets_the_iphone_requirement(self):
        result = self.gaps([image(1179, 2556), image(1290, 2796)], "phone")
        self.assertEqual(("pass", [], []), (result["state"], result["gaps"], result["warnings"]))

    def test_large_only_is_blocked(self):
        result = self.gaps([image(1290, 2796), image(1290, 2796)])
        self.assertEqual("blocked", result["state"])
        self.assertEqual(1, len(result["gaps"]))
        self.assertIn("ja：", result["gaps"][0])
        self.assertIn("1179×2556", result["gaps"][0])

    def test_the_size_counts_not_the_folder(self):
        self.assertEqual("pass", self.gaps([image(1179, 2556, "iphone")])["state"])
        self.assertEqual("pass", self.gaps([image(2556, 1179, "ipad")])["state"])
        # A medium-named folder holding only the large size does not meet the requirement.
        self.assertEqual("blocked", self.gaps([image(1290, 2796, "iphone-medium")])["state"])

    def test_each_language_with_iphone_images_and_the_default_language_need_the_medium_size(self):
        result = self.gaps([image(1179, 2556, locale="ja"), image(1290, 2796, locale="en-US")])
        self.assertEqual(["en-US："], [gap[:6] for gap in result["gaps"]])
        # The default language is required even with no iPhone image of its own.
        result = self.gaps([image(1179, 2556, locale="en-US")], "phone")
        self.assertEqual(["ja："], [gap[:3] for gap in result["gaps"]])

    def test_each_answer(self):
        self.assertEqual("blocked", self.gaps([image(2064, 2752, "ipad")], "phone")["state"])
        tablet = self.gaps([image(2064, 2752, "ipad")], "tablet")
        self.assertEqual(("pass", []), (tablet["state"], tablet["warnings"]))
        self.assertEqual("blocked", self.gaps([image(1179, 2556)], "tablet")["state"])
        both = self.gaps([image(1179, 2556), image(2048, 2732, "ipad")], "both")
        self.assertEqual("pass", both["state"])
        missing = self.gaps([image(1179, 2556), image(1668, 2420, "ipad")], "both")
        self.assertEqual("blocked", missing["state"])
        self.assertIn("iPad", missing["gaps"][0])
        for devices in (None, "", "pending"):
            unanswered = self.gaps([], devices)
            self.assertEqual(("unverified", []), (unanswered["state"], unanswered["gaps"]), devices)
            self.assertEqual("pass", self.gaps([image(1179, 2556)], devices)["state"], devices)

    def test_an_answer_that_disagrees_with_the_images_is_a_warning(self):
        result = self.gaps([image(1179, 2556), image(2064, 2752, "ipad")], "phone")
        self.assertEqual(("pass", []), (result["state"], result["gaps"]))
        self.assertEqual(1, len(result["warnings"]))
        self.assertIn("iPadの画像があります", result["warnings"][0])
        # iPhone images under an iPad-only answer still need the medium size, and the mismatch is named.
        result = self.gaps([image(1290, 2796), image(2064, 2752, "ipad")], "tablet")
        self.assertEqual("blocked", result["state"])
        self.assertTrue(result["warnings"])

    def test_unreadable_or_stale_data_never_blocks(self):
        classes, _ = size_classes()
        for problem_classes, problem in (([], None), ([], "読めません")):
            result = self.gaps([image(1290, 2796)], "both", classes=problem_classes, problem=problem)
            self.assertEqual(("unverified", []), (result["state"], result["gaps"]))
            self.assertTrue(result["unverified"])
        stale = [{**item, "stale": True} for item in classes]
        result = self.gaps([image(1290, 2796)], "both", classes=stale)
        self.assertEqual(("unverified", []), (result["state"], result["gaps"]))
        self.assertTrue(any("再確認" in note for note in result["unverified"]))
        without = [item for item in classes if item["id"] != "APPLE-SHOT-IPHONE-DYNAMIC-ISLAND-MEDIUM"]
        self.assertEqual("unverified", self.gaps([image(1290, 2796)], "phone", classes=without)["state"])
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "sizes.json"
            path.write_text("{", encoding="utf-8")
            broken, problem = size_classes(date(2026, 12, 9), path)
        self.assertEqual("unverified", self.gaps([image(1290, 2796)], "phone", classes=broken, problem=problem)["state"])


class PlatformRequiredGapsTests(unittest.TestCase):
    def gaps(self, platform, images, devices=None, default="ja", classes=None, problem=None):
        return required_gaps(images, classes, default, devices, problem, platform)

    def test_a_mac_app_needs_one_of_the_four_mac_sizes(self):
        for size in ((1280, 800), (1440, 900), (2560, 1600), (2880, 1800)):
            result = self.gaps("macos", [image(*size, "mac")])
            self.assertEqual(("pass", [], [], []), (result["state"], result["gaps"], result["warnings"], result["unverified"]))
        for size in ((800, 1280), (1600, 1000), (1290, 2796)):
            result = self.gaps("macos", [image(*size, "mac")])
            self.assertEqual("blocked", result["state"], size)
            self.assertEqual(["ja：Macの必須サイズ「Mac」の画像が1枚もありません（例 1280×800）。"], result["gaps"])

    def test_the_mac_answer_is_not_needed_and_each_language_is_judged(self):
        for devices in (None, "mac", "pending"):
            self.assertEqual("pass", self.gaps("macos", [image(1440, 900, "mac")], devices)["state"], devices)
        result = self.gaps("macos", [image(1440, 900, "mac", "en-US")])
        self.assertEqual(["ja："], [gap[:3] for gap in result["gaps"]])
        result = self.gaps("macos", [image(1440, 900, "mac"), image(1440, 900, "mac", "en-US")])
        self.assertEqual("pass", result["state"])

    def test_the_iphone_and_ipad_requirements_stay_with_ios(self):
        # An iPhone size in a Mac pack is not counted and asks for no iPhone size.
        result = self.gaps("macos", [image(1280, 800, "mac"), image(1290, 2796, "mac")])
        self.assertEqual(("pass", []), (result["state"], result["warnings"]))
        # A Mac size in an iOS pack is not counted either.
        result = self.gaps("ios", [image(1280, 800, "iphone")])
        self.assertEqual(("unverified", []), (result["state"], result["gaps"]))

    def test_apple_tv_and_vision_pro_share_a_size_and_each_platform_counts_it_as_its_own(self):
        for platform, title in (("tvos", "Apple TV"), ("visionos", "Apple Vision Pro")):
            self.assertEqual("pass", self.gaps(platform, [image(3840, 2160, "tv")])["state"], platform)
            result = self.gaps(platform, [image(2160, 3840, "tv")])
            self.assertEqual("blocked", result["state"], platform)
            self.assertIn(f"{title}の必須サイズ「{title}」", result["gaps"][0])
        self.assertEqual("pass", self.gaps("tvos", [image(1920, 1080, "tv")])["state"])
        self.assertEqual("blocked", self.gaps("visionos", [image(1920, 1080, "tv")])["state"])

    def test_apple_watch_needs_one_size_and_the_same_size_in_every_language(self):
        for size in ((422, 514), (410, 502), (416, 496), (396, 484), (368, 448), (312, 390)):
            self.assertEqual("pass", self.gaps("watchos", [image(*size, "watch")])["state"], size)
        self.assertEqual("blocked", self.gaps("watchos", [image(514, 422, "watch")])["state"])
        same = [image(396, 484, "watch"), image(396, 484, "watch", "en-US")]
        self.assertEqual("pass", self.gaps("watchos", same)["state"])
        differ = self.gaps("watchos", [image(396, 484, "watch"), image(410, 502, "watch", "en-US")])
        self.assertEqual("blocked", differ["state"])
        self.assertEqual(["Apple Watchの画像の寸法が言語によって違います（396×484、410×502）。"
                          "Appleの公式ページは、すべての言語で同じ寸法を使うよう求めています。"], differ["gaps"])
        # The page's rule is across languages: two sizes within one language alone are not judged.
        self.assertEqual("pass", self.gaps("watchos", [image(396, 484, "watch"), image(410, 502, "watch")])["state"])

    def test_an_iphone_duo_image_alone_does_not_meet_the_iphone_requirement(self):
        result = self.gaps("ios", [image(1398, 2034)], "phone")
        self.assertEqual("blocked", result["state"])
        self.assertIn("medium", result["gaps"][0])
        self.assertEqual("pass", self.gaps("ios", [image(1398, 2034), image(1179, 2556)], "phone")["state"])

    def test_unreadable_stale_or_missing_data_never_blocks_any_platform(self):
        classes, _ = size_classes()
        cases = {"ios": image(1179, 2556), "macos": image(1280, 800, "mac"), "tvos": image(1920, 1080, "tv"),
                 "visionos": image(3840, 2160, "vision"), "watchos": image(396, 484, "watch")}
        self.assertEqual(set(screenshot_sizes.PLATFORM_KINDS), set(cases))
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "sizes.json"
            path.write_text("{", encoding="utf-8")
            broken, broken_problem = size_classes(date(2026, 12, 10), path)
        for platform, shot in cases.items():
            for problem_classes, problem in (([], None), (broken, broken_problem), (classes, "読めません")):
                result = self.gaps(platform, [shot], "both", classes=problem_classes, problem=problem)
                self.assertEqual(("unverified", []), (result["state"], result["gaps"]), platform)
                self.assertTrue(result["unverified"], platform)
            stale = [{**item, "stale": True} for item in classes]
            result = self.gaps(platform, [shot], "both", classes=stale)
            self.assertEqual(("unverified", []), (result["state"], result["gaps"]), platform)
            self.assertTrue(all("再確認" in note for note in result["unverified"]), platform)
            # Without a required entry for a kind (or with the flag lost), that kind is not judged: never "not required".
            for without in ([item for item in classes if not item["required"]],
                            [{**item, "required": False} for item in classes]):
                result = self.gaps(platform, [shot], "both", classes=without)
                self.assertEqual(("unverified", []), (result["state"], result["gaps"]), platform)
                self.assertTrue(any("必須サイズの資料が未確認" in note for note in result["unverified"]), platform)

    def test_a_read_older_than_180_days_is_unverified_for_every_platform(self):
        today = date.fromisoformat(next(entry["verified_on"] for entry in entries() if entry.get("required")))
        fresh, _ = size_classes(today + timedelta(days=180))
        old, _ = size_classes(today + timedelta(days=181))
        for platform, shot in (("macos", image(1280, 800, "mac")), ("tvos", image(1920, 1080, "tv")),
                               ("visionos", image(3840, 2160, "vision")), ("watchos", image(396, 484, "watch"))):
            self.assertEqual("pass", self.gaps(platform, [shot], classes=fresh)["state"], platform)
            result = self.gaps(platform, [shot], classes=old)
            self.assertEqual(("unverified", []), (result["state"], result["gaps"]), platform)

    def test_a_platform_apple_does_not_list_is_refused(self):
        for platform in ("android", "ipados", ""):
            with self.assertRaises(ValueError):
                self.gaps(platform, [image(1179, 2556)])


class DataStateTests(unittest.TestCase):
    def rows(self, payload, today=date(2026, 12, 9)):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "sizes.json"
            if payload is not None:
                path.write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")
            classes, problem = size_classes(today, path)
        return report([image(1290, 2796)], classes, problem)

    def entry(self, **changes):
        return {"id": "X", "kind": "iphone", "status": "verified", "title": "Test size", "sizes": [[1290, 2796]],
                "source_url": "https://example.com/sizes", "verified_on": "2026-12-01", **changes}

    def test_unreadable_data_is_unverified_never_accepted(self):
        for payload in (None, "{", {"other": []}, {"screenshot_sizes": "x"}, {"screenshot_sizes": []}):
            row = self.rows(payload)[0]
            self.assertEqual("unverified", row["state"], payload)
            self.assertIn("未確認", row["message"])
            self.assertNotIn("class", row)

    def test_an_unverified_or_broken_entry_states_no_size(self):
        for changes in ({"status": "unverified"}, {"verified_on": "2027-01-01"}, {"verified_on": "soon"},
                        {"sizes": [[1290, "2796"]]}, {"sizes": []}, {"sizes": [[1290, 2796, 3]]}, {"kind": None}):
            self.assertEqual("unverified", self.rows({"screenshot_sizes": [self.entry(**changes)]})[0]["state"], changes)

    def test_a_read_older_than_180_days_is_still_used_but_marked_stale(self):
        payload = {"screenshot_sizes": [self.entry()]}
        self.assertEqual("accepted", self.rows(payload, date(2027, 5, 30))[0]["state"])
        row = self.rows(payload, date(2027, 5, 31))[0]
        self.assertEqual(("stale", "X"), (row["state"], row["class"]))
        self.assertIn("再確認", row["message"])


if __name__ == "__main__":
    unittest.main()
