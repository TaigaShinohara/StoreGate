import argparse
import json
import re
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

import device_capture
from device_capture import TIDY, XCRUN, booted_devices, check_out, next_name, shot, simctl, status_bar_is_clear
from storegate import database, execute

PNG = b"\x89PNG\r\n\x1a\n"
UDID = "0A1B2C3D-4E5F-6789-ABCD-EF0123456789"
OTHER = "FFFFFFFF-0000-1111-2222-333333333333"
APP = "com.example.sample"
IPHONE_LARGE = (1290, 2796)  # Listed by Apple's page for a device size; read from data/store-screenshot-sizes.json.


def chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png(width, height, color=2):
    data = PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, 0))
    return data + chunk(b"IDAT", zlib.compress(b"")) + chunk(b"IEND", b"")


def listing(*devices):
    """What `simctl list -j devices` returns: devices by runtime."""
    runtimes = {}
    for udid, name, state, kind in devices:
        runtimes.setdefault("com.apple.CoreSimulator.SimRuntime.iOS-27-2", []).append(
            {"udid": udid, "name": name, "state": state, "isAvailable": True,
             "deviceTypeIdentifier": f"com.apple.CoreSimulator.SimDeviceType.{kind}"})
    return {"devices": runtimes}


STANDARD = object()


class Fake:
    """A stand-in for subprocess.run that answers like simctl and keeps every call."""
    def __init__(self, devices=None, launchctl=f"123\t0\tUIKitApplication:{APP}[0xabc][rb-legacy]\n", overrides="",
                 shot=0, override=0, clear=0, picture=STANDARD, raises=None):
        self.devices = devices if devices is not None else [(UDID, "iPhone 17 Pro Max", "Booted", "iPhone-17-Pro-Max")]
        self.launchctl, self.overrides, self.codes = launchctl, overrides, {"shot": shot, "override": override, "clear": clear}
        self.picture = png(*IPHONE_LARGE) if picture is STANDARD else picture
        self.raises = raises or {}
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), kwargs))
        sub = argv[2]
        if sub in self.raises and (sub != "status_bar" or argv[4] in self.raises.get("status_bar_actions", (argv[4],))):
            raise self.raises[sub]
        done = lambda code=0, out="": subprocess.CompletedProcess(argv, code, out, "")
        if sub == "list":
            return done(0, json.dumps(listing(*self.devices)))
        if sub == "spawn":
            return done(0, self.launchctl)
        if sub == "status_bar":
            action = argv[4]
            return done(self.codes[{"list": "override", "override": "override", "clear": "clear"}[action]] if action != "list" else 0,
                        self.overrides if action == "list" else "")
        if sub == "io":
            if self.codes["shot"] == 0 and self.picture is not None:
                Path(argv[-1]).write_bytes(self.picture)
            return done(self.codes["shot"])
        raise AssertionError(f"unexpected simctl {sub}")

    def subs(self):
        return [(argv[2], argv[4] if argv[2] == "status_bar" else None) for argv, _ in self.calls]


class Folders(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.playbook = self.root / "playbook"
        self.playbook.mkdir()
        self.out = self.root / "shots"

    def run_shot(self, fake, **kwargs):
        options = dict(udid=UDID, out=self.out, app=None, tidy=False, workspace=self.workspace, root=self.playbook)
        with patch("device_capture.subprocess.run", fake):
            return shot(**{**options, **kwargs})


class InputTests(unittest.TestCase):
    def test_device_ids_are_uuids_and_nothing_else(self):
        for good in (UDID, UDID.lower()):
            self.assertTrue(device_capture.valid_udid(good))
        for bad in ("", "x", UDID + "\n", UDID + " ", UDID[:-1], UDID + "0", "--help", "$(id)", UDID.replace("-", ""),
                    "0A1B2C3D-4E5F-6789-ABCD-EF012345678G", None, 5, f"{UDID}; rm -rf /", "０A1B2C3D-4E5F-6789-ABCD-EF0123456789"):
            self.assertFalse(device_capture.valid_udid(bad), repr(bad))

    def test_app_ids_are_bundle_id_shaped(self):
        for good in ("com.example.sample", "A1", "com.example.my_app-2"):
            self.assertTrue(device_capture.valid_app_id(good))
        for bad in ("", "-flag", ".hidden", "com example", "com.example;ls", "com.example\n", "$(id)", "a" * 156, "com/example",
                    "アプリ", "`id`", None):
            self.assertFalse(device_capture.valid_app_id(bad), repr(bad))


class RunnerTests(unittest.TestCase):
    def test_only_the_listed_subcommands_run_and_nothing_is_called_otherwise(self):
        with patch("device_capture.subprocess.run") as run:
            for args in (["boot", UDID], ["erase", UDID], ["delete", UDID], ["install", UDID, "/tmp/a.app"], ["uninstall", UDID, APP],
                         ["launch", UDID, APP], ["terminate", UDID, APP], ["shutdown", UDID], ["openurl", UDID, "x://y"],
                         ["--help"], [], ["list\0"], ["list", "a\0b"]):
                with self.subTest(args), self.assertRaises(ValueError):
                    simctl(args, 10)
            for timeout in (0, -1, None, "10", 1.5):
                with self.subTest(timeout), self.assertRaises(ValueError):
                    simctl(["list"], timeout)
            run.assert_not_called()

    def test_every_call_is_a_fixed_program_with_an_argument_list_a_timeout_and_no_shell(self):
        fake = Fake()
        with patch("device_capture.subprocess.run", fake):
            simctl(["list", "-j", "devices"], 20)
        argv, kwargs = fake.calls[0]
        self.assertEqual([XCRUN, "simctl", "list", "-j", "devices"], argv)
        self.assertEqual("/usr/bin/xcrun", XCRUN)
        self.assertEqual(20, kwargs["timeout"])
        self.assertIs(False, kwargs["shell"])
        self.assertEqual(subprocess.DEVNULL, kwargs["stdin"])

    def test_the_source_never_uses_a_shell_or_starts_a_device(self):
        source = Path(device_capture.__file__).read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"shell\\s*=\\s*True|os\\.system|os\\.popen|Popen|check_output|\\bshlex\\b", source))
        self.assertEqual(("list", "io", "status_bar", "spawn"), device_capture.ALLOWED)

    def test_a_missing_tool_a_timeout_and_an_os_error_become_messages_without_a_trace(self):
        cases = ((FileNotFoundError("x"), "xcrun simctl"), (subprocess.TimeoutExpired(["xcrun"], 20), "20秒"), (PermissionError("x"), "xcrun simctl"))
        for error, word in cases:
            with self.subTest(type(error).__name__), patch("device_capture.subprocess.run", side_effect=error), \
                    self.assertRaisesRegex(ValueError, word):
                simctl(["list", "-j", "devices"], 20)


class ListTests(unittest.TestCase):
    def test_only_running_simulators_are_listed_and_none_is_started(self):
        fake = Fake(devices=[(OTHER, "iPad Pro", "Booted", "iPad-Pro-13-inch-M5"), (UDID, "iPhone 17", "Booted", "iPhone-17"),
                             ("11111111-2222-3333-4444-555555555555", "iPhone 16", "Shutdown", "iPhone-16"),
                             ("22222222-2222-3333-4444-555555555555", "Apple Watch", "Booted", "Apple-Watch-Series-11-46mm")])
        with patch("device_capture.subprocess.run", fake):
            result = device_capture.list_devices()
        self.assertEqual(["Apple Watch", "iPad Pro", "iPhone 17"], [item["name"] for item in result["devices"]])
        self.assertEqual({"other", "ipad", "iphone"}, {item["kind"] for item in result["devices"]})
        self.assertEqual(3, result["count"])
        self.assertEqual([("list", None)], fake.subs())

    def test_an_empty_list_says_what_to_do_instead(self):
        with patch("device_capture.subprocess.run", Fake(devices=[])):
            result = device_capture.list_devices()
        self.assertEqual([], result["devices"])
        self.assertTrue(any("自分で起動" in note for note in result["notes"]))

    def test_a_device_with_a_bad_id_or_a_hostile_name_is_cleaned_or_left_out(self):
        fake = Fake(devices=[("not-a-uuid", "x", "Booted", "iPhone-17"), (UDID, "iPhone\x1b[31m " + "x" * 200, "Booted", "iPhone-17")])
        with patch("device_capture.subprocess.run", fake):
            devices = booted_devices()
        self.assertEqual([UDID], [item["udid"] for item in devices])
        self.assertNotIn("\x1b", devices[0]["name"])
        self.assertLessEqual(len(devices[0]["name"]), 100)

    def test_an_unreadable_answer_is_an_error(self):
        for out, code in (("not json", 0), ('{"devices": []}', 1), ('{"devices": [1]}', 0), ("{}", 0), ('{"devices": 3}', 0)):
            fake = lambda argv, **kw: subprocess.CompletedProcess(argv, code, out, "")
            with self.subTest(out), patch("device_capture.subprocess.run", fake):
                if out == '{"devices": []}' and code == 0:
                    continue
                with self.assertRaisesRegex(ValueError, "一覧を読めません"):
                    booted_devices()


class OutTests(Folders):
    def test_the_folder_is_outside_the_workspace_the_playbook_and_the_store_packs(self):
        for bad in (self.workspace, self.workspace / "s", self.playbook, self.playbook / "s"):
            with self.subTest(bad), self.assertRaisesRegex(ValueError, "外のフォルダ"):
                check_out(bad, self.workspace, self.playbook)
        for part in ("07_submission", "02_images"):
            with self.subTest(part), self.assertRaisesRegex(ValueError, "素材パック"):
                check_out(self.root / "pack" / part / "screenshots", self.workspace, self.playbook)

    def test_a_link_a_file_and_a_missing_parent_are_refused_and_a_folder_with_files_is_fine(self):
        link = self.root / "link"
        link.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "リンク"):
            check_out(link, self.workspace, self.playbook)
        (self.root / "file").write_text("x")
        with self.assertRaisesRegex(ValueError, "フォルダ"):
            check_out(self.root / "file", self.workspace, self.playbook)
        with self.assertRaisesRegex(ValueError, "親フォルダ"):
            check_out(self.root / "nope" / "shots", self.workspace, self.playbook)
        self.out.mkdir()
        (self.out / "01.png").write_bytes(b"mine")
        self.assertEqual(self.out.resolve(), check_out(self.out, self.workspace, self.playbook))

    def test_names_count_up_and_stop_at_the_limit(self):
        self.out.mkdir()
        self.assertEqual("01.png", next_name(self.out))
        (self.out / "01.png").write_bytes(b"x")
        (self.out / "03.png").write_bytes(b"x")
        self.assertEqual("02.png", next_name(self.out))
        for number in range(1, 100):
            (self.out / f"{number:02d}.png").write_bytes(b"x")
        with self.assertRaisesRegex(ValueError, "99枚"):
            next_name(self.out)


class StatusBarTests(unittest.TestCase):
    def test_only_an_empty_answer_counts_as_nothing_overridden(self):
        for text in ("", "  \n", "No overrides", "There are no status bar overrides."):
            self.assertTrue(status_bar_is_clear(text), repr(text))
        for text in ("Time: 9:41", "time = 9:41\nbatteryLevel = 100", "Overrides: 1", "something else entirely"):
            self.assertFalse(status_bar_is_clear(text), repr(text))


class ShotTests(Folders):
    def test_one_shot_without_the_tidy_touches_nothing_on_the_device(self):
        fake = Fake()
        result = self.run_shot(fake)
        self.assertEqual([("list", None), ("io", None)], fake.subs())
        picture = self.out / "01.png"
        self.assertEqual(picture.read_bytes(), png(*IPHONE_LARGE))
        self.assertEqual(str(picture.resolve()), str(Path(result["file"]["path"]).resolve()))
        self.assertEqual((1290, 2796), (result["file"]["width"], result["file"]["height"]))
        self.assertEqual(len(picture.read_bytes()), result["file"]["bytes"])
        import hashlib
        self.assertEqual(hashlib.sha256(picture.read_bytes()).hexdigest(), result["file"]["sha256"])
        self.assertEqual({"requested": False, "changed": False, "restored": None}, result["status_bar"])
        self.assertEqual(["01.png"], sorted(path.name for path in self.out.iterdir()))
        self.assertTrue(any("パックには入れていません" in note for note in result["notes"]))

    def test_the_screenshot_command_is_a_png_without_the_display_mask_and_goes_to_a_temporary_name(self):
        fake = Fake()
        self.run_shot(fake)
        argv = [call for call, _ in fake.calls if call[2] == "io"][0]
        self.assertEqual(["io", UDID, "screenshot", "--type=png", "--mask=ignored"], argv[2:7])
        self.assertTrue(argv[-1].startswith(str(self.out.resolve())) and argv[-1].endswith(".part"))
        self.assertTrue(argv[-1].startswith("/"))

    def test_every_call_has_the_fixed_program_a_listed_subcommand_a_timeout_and_no_shell(self):
        fake = Fake()
        self.run_shot(fake, app=APP, tidy=True)
        for argv, kwargs in fake.calls:
            self.assertEqual([XCRUN, "simctl"], argv[:2])
            self.assertIn(argv[2], device_capture.ALLOWED)
            self.assertTrue(all(isinstance(item, str) for item in argv))
            self.assertIs(False, kwargs.get("shell"))
            self.assertGreater(kwargs["timeout"], 0)

    def test_the_size_is_judged_from_apples_page_and_a_size_it_does_not_list_is_not_guessed(self):
        self.assertEqual("listed", self.run_shot(Fake())["size"]["state"])
        self.assertTrue(self.run_shot(Fake(), out=self.root / "b")["size"]["classes"])
        odd = self.run_shot(Fake(picture=png(1000, 1000)), out=self.root / "c")["size"]
        self.assertEqual(("not_listed", []), (odd["state"], odd["classes"]))
        self.assertIn("推測で当てはめません", odd["message"])

    def test_the_tidy_is_set_before_the_shot_and_cleared_after_it(self):
        fake = Fake()
        result = self.run_shot(fake, tidy=True)
        self.assertEqual([("list", None), ("status_bar", "list"), ("status_bar", "override"), ("io", None), ("status_bar", "clear")],
                         fake.subs())
        override = [argv for argv, _ in fake.calls if argv[2] == "status_bar" and argv[4] == "override"][0]
        self.assertEqual(["status_bar", UDID, "override", *TIDY], override[2:])
        self.assertEqual({"requested": True, "changed": True, "restored": True}, result["status_bar"])
        self.assertTrue(any("元に戻しました" in note for note in result["notes"]))

    def test_the_tidy_is_cleared_when_the_shot_fails_in_every_way(self):
        cases = (("simctl exits non-zero", Fake(shot=1)),
                 ("no file appears", Fake(picture=None)),
                 ("not a png", Fake(picture=b"hello")),
                 ("times out", Fake(raises={"io": subprocess.TimeoutExpired(["xcrun"], 30)})),
                 ("tool vanishes", Fake(raises={"io": FileNotFoundError("x")})),
                 ("override half applied", Fake(override=1)))
        for label, fake in cases:
            out = self.root / label.replace(" ", "-")
            with self.subTest(label), self.assertRaises(ValueError):
                self.run_shot(fake, out=out, tidy=True)
            self.assertEqual(("status_bar", "clear"), fake.subs()[-1], label)
            self.assertFalse(out.exists(), label)

    def test_the_tidy_is_cleared_when_the_run_is_interrupted(self):
        fake = Fake(raises={"io": KeyboardInterrupt()})
        with self.assertRaises(KeyboardInterrupt):
            self.run_shot(fake, tidy=True)
        self.assertEqual(("status_bar", "clear"), fake.subs()[-1])

    def test_a_clear_that_fails_says_how_to_clear_by_hand_after_a_good_shot(self):
        result = self.run_shot(Fake(clear=1), tidy=True)
        self.assertEqual({"requested": True, "changed": True, "restored": False,
                          "restore_command": f"xcrun simctl status_bar {UDID} clear"}, result["status_bar"])
        self.assertTrue(any(f"xcrun simctl status_bar {UDID} clear" in note for note in result["notes"]))
        self.assertTrue((self.out / "01.png").is_file())

    def test_a_clear_that_fails_says_how_to_clear_by_hand_after_a_failed_shot(self):
        for fake in (Fake(shot=1, clear=1), Fake(shot=1, raises={"status_bar": subprocess.TimeoutExpired(["xcrun"], 15),
                                                                "status_bar_actions": ("clear",)})):
            with self.subTest(), self.assertRaisesRegex(ValueError, f"xcrun simctl status_bar {UDID} clear"):
                self.run_shot(fake, tidy=True, out=self.root / "x")

    def test_overrides_someone_else_set_are_not_touched(self):
        fake = Fake(overrides="Time: 10:00")
        with self.assertRaisesRegex(ValueError, "上書きが残っています"):
            self.run_shot(fake, tidy=True)
        self.assertEqual([("list", None), ("status_bar", "list")], fake.subs())
        self.assertFalse(self.out.exists())

    def test_an_unreadable_status_bar_stops_before_any_change(self):
        class NoList(Fake):
            def __call__(self, argv, **kwargs):
                if argv[2] == "status_bar" and argv[4] == "list":
                    self.calls.append((list(argv), kwargs))
                    return subprocess.CompletedProcess(argv, 1, "", "")
                return super().__call__(argv, **kwargs)
        fake = NoList()
        with self.assertRaisesRegex(ValueError, "変更せずに中止"):
            self.run_shot(fake, tidy=True)
        self.assertNotIn(("status_bar", "override"), fake.subs())
        self.assertNotIn(("status_bar", "clear"), fake.subs())

    def test_a_device_that_is_not_running_is_never_started(self):
        for fake in (Fake(devices=[]), Fake(devices=[(OTHER, "iPhone", "Booted", "iPhone-17")]),
                     Fake(devices=[(UDID, "iPhone", "Shutdown", "iPhone-17")])):
            with self.subTest(), self.assertRaisesRegex(ValueError, "起動しません"):
                self.run_shot(fake)
            self.assertEqual([("list", None)], fake.subs())
            self.assertFalse(self.out.exists())

    def test_a_lower_case_id_matches_and_the_listed_id_is_what_is_passed_on(self):
        fake = Fake()
        self.run_shot(fake, udid=UDID.lower())
        self.assertEqual(UDID, [argv for argv, _ in fake.calls if argv[2] == "io"][0][3])

    def test_an_app_that_is_not_running_is_never_started_and_nothing_is_changed(self):
        fake = Fake(launchctl="1\t0\tUIKitApplication:com.example.other[0x1]\n")
        with self.assertRaisesRegex(ValueError, "起動していません"):
            self.run_shot(fake, app=APP, tidy=True)
        self.assertEqual([("list", None), ("spawn", None)], fake.subs())
        self.assertFalse(self.out.exists())

    def test_an_app_whose_id_starts_the_same_is_not_taken_for_the_one_asked_for(self):
        fake = Fake(launchctl=f"1\t0\tUIKitApplication:{APP}2[0x1]\n")
        with self.assertRaisesRegex(ValueError, "起動していません"):
            self.run_shot(fake, app=APP)

    def test_an_app_that_is_running_is_checked_and_the_shot_goes_on(self):
        fake = Fake()
        result = self.run_shot(fake, app=APP)
        self.assertEqual(APP, result["app"])
        self.assertEqual([("list", None), ("spawn", None), ("io", None)], fake.subs())
        spawn = [argv for argv, _ in fake.calls if argv[2] == "spawn"][0]
        self.assertEqual(["spawn", UDID, "launchctl", "list"], spawn[2:])
        self.assertFalse(any("確認していません" in note for note in result["notes"]))

    def test_without_an_app_the_result_says_the_app_was_not_checked(self):
        self.assertTrue(any("確認していません" in note for note in self.run_shot(Fake())["notes"]))

    def test_bad_values_are_refused_before_any_call(self):
        for kwargs in ({"udid": "x"}, {"udid": f"{UDID};id"}, {"app": "com.example;id"}, {"app": "-flag"}, {"app": ""},
                       {"out": self.workspace / "s"}, {"out": self.root / "07_submission" / "s"}):
            fake = Fake()
            with self.subTest(kwargs), self.assertRaises(ValueError):
                self.run_shot(fake, **kwargs)
            self.assertEqual([], fake.calls)

    def test_a_picture_is_never_replaced_and_a_leftover_part_file_is_not_kept(self):
        self.out.mkdir()
        (self.out / "01.png").write_bytes(b"mine")
        result = self.run_shot(Fake())
        self.assertEqual("02.png", result["file"]["name"])
        self.assertEqual(b"mine", (self.out / "01.png").read_bytes())
        self.assertEqual(["01.png", "02.png"], sorted(path.name for path in self.out.iterdir()))

    def test_a_failed_shot_into_a_folder_that_exists_leaves_it_as_it_was(self):
        self.out.mkdir()
        (self.out / "01.png").write_bytes(b"mine")
        with self.assertRaises(ValueError):
            self.run_shot(Fake(shot=1))
        self.assertEqual(["01.png"], sorted(path.name for path in self.out.iterdir()))

    def test_the_result_holds_no_picture_and_no_file_content(self):
        text = json.dumps(self.run_shot(Fake()), ensure_ascii=False)
        self.assertNotIn("IHDR", text)
        self.assertLess(len(text), 4000)


class CommandTests(Folders):
    def call(self, **kwargs):
        with database(self.workspace) as db:
            return execute(self.workspace, db, argparse.Namespace(command="device-capture", **kwargs))

    def counts(self):
        with database(self.workspace) as db:
            return {name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
                    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}

    def test_list_and_shot_run_through_the_command_and_save_nothing_in_storegate(self):
        before = self.counts()
        with patch("device_capture.subprocess.run", Fake()):
            listed = self.call(device_action="list")["device_capture"]
            taken = self.call(device_action="shot", device=UDID, out=str(self.out), app=APP, clean_status_bar=True)["device_capture"]
        self.assertEqual(1, listed["count"])
        self.assertEqual("01.png", taken["file"]["name"])
        self.assertEqual({"requested": True, "changed": True, "restored": True}, taken["status_bar"])
        self.assertEqual(before, self.counts())

    def test_the_command_refuses_an_output_folder_inside_the_workspace(self):
        with patch("device_capture.subprocess.run", Fake()), self.assertRaisesRegex(ValueError, "外のフォルダ"):
            self.call(device_action="shot", device=UDID, out=str(self.workspace / "shots"), app=None, clean_status_bar=False)


if __name__ == "__main__":
    unittest.main()
