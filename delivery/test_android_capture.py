import argparse
import hashlib
import io
import json
import os
import re
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from datetime import date
from pathlib import Path
from unittest.mock import patch

import android_capture
import play_sizes
from android_capture import allowed_shape, valid_package, valid_serial
from assets import inspect_images
from storegate import database, execute

PNG = b"\x89PNG\r\n\x1a\n"
ADB = "/fake/sdk/platform-tools/adb"
EMULATOR = "emulator-5554"
PHONE = "R5CT123ABCD"
APP = "com.example.sample"
ROOMY = (1080, 2400)  # Inside the phone range and the tablet range of data/store-play-screenshot-rules.json.
STANDARD = object()


def chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png(width, height, color=2):
    data = PNG + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color, 0, 0, 0))
    return data + chunk(b"IDAT", zlib.compress(b"")) + chunk(b"IEND", b"")


LISTING = """List of devices attached
emulator-5554          device product:sdk_gphone64_arm64 model:sdk_gphone64_arm64 device:emu64a transport_id:1
R5CT123ABCD            device usb:1-1 product:phone_x model:Phone_X device:phone_xr transport_id:2
0123456789ABCDEF       unauthorized usb:1-2 transport_id:3
emulator-5556          offline transport_id:4
????????????           no permissions (user in plugdev group; are your udev rules wrong?); usb:1-3
192.168.0.5:5555       device product:x model:Y device:z transport_id:5

"""


def listing(*rows):
    return "List of devices attached\n" + "".join(f"{serial:<22} {state}\n" for serial, state in rows) + "\n"


class FakeAdb:
    """A stand-in for subprocess.run that answers like adb and keeps every call. `rows` are the (serial, state) pairs that
    `devices -l` lists; `props` answers `getprop`; `pids` and `pid_code` answer `pidof`; `picture` is what `screencap` writes
    (None writes nothing) and `screencap_code` its exit code; `raises` maps the first word of a call to an exception."""
    def __init__(self, rows=((EMULATOR, "device"),), client=41, build="36.0.2-14143358", props=None, pids=f"4242\n", pid_code=0,
                 picture=STANDARD, screencap_code=0, screencap_error="", raises=None, devices_text=None):
        self.rows, self.client, self.build = rows, client, build
        self.props = {"sys.boot_completed": "1", "ro.build.version.sdk": "35", **(props or {})}
        self.pids, self.pid_code = pids, pid_code
        self.picture = png(*ROOMY) if picture is STANDARD else picture
        self.screencap_code, self.screencap_error, self.raises = screencap_code, screencap_error, raises or {}
        self.devices_text = devices_text
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), kwargs))
        args = argv[5:]
        key = args[2] if args[:1] == ["-s"] else args[0]
        if key in self.raises:
            raise self.raises[key]
        done = lambda code=0, out="", err="": subprocess.CompletedProcess(argv, code, out.encode() if kwargs.get("stdout") == subprocess.PIPE else None, err.encode())
        if args == ["version"]:
            return done(0, f"Android Debug Bridge version 1.0.{self.client}\nVersion {self.build}\nInstalled as {ADB}\nRunning on Darwin 27.2.0 (arm64)\n")
        if args == ["devices", "-l"]:
            return done(0, self.devices_text if self.devices_text is not None else listing(*self.rows))
        if args[2:4] == ["shell", "getprop"]:
            return done(0, self.props[args[4]] + "\n")
        if args[2:4] == ["shell", "pidof"]:
            return done(self.pid_code, self.pids)
        if args[2:] == ["exec-out", "screencap", "-p"]:
            if self.picture is not None and self.screencap_code == 0:
                kwargs["stdout"].write(self.picture)
            return done(self.screencap_code, "", self.screencap_error)
        raise AssertionError(f"unexpected adb call {args}")

    def args(self):
        """The arguments of every call, after the program and the fixed server address."""
        return [argv[5:] for argv, _ in self.calls]


class FakeConnection:
    def __init__(self, reply):
        self.reply, self.sent = reply, []

    def __enter__(self):
        return self

    def __exit__(self, *error):
        return False

    def settimeout(self, seconds):
        pass

    def sendall(self, data):
        self.sent.append(data)

    def makefile(self, mode):
        return io.BytesIO(self.reply)


def server_reply(version=41):
    return b"OKAY0004" + f"{version:04x}".encode()


def running_server(version=41):
    return patch("android_capture.socket.create_connection", return_value=FakeConnection(server_reply(version)))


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

    def run_shot(self, fake, server=41, **kwargs):
        options = dict(serial=EMULATOR, out=self.out, app=None, workspace=self.workspace, root=self.playbook)
        with patch("android_capture.find_adb", return_value=Path(ADB)), patch("android_capture.subprocess.run", fake), running_server(server):
            return android_capture.shot(**{**options, **kwargs})


class InputTests(unittest.TestCase):
    def test_serials_are_what_adb_prints_and_never_start_with_a_dash(self):
        for good in (EMULATOR, PHONE, "192.168.0.5:5555", "adb-R5CT123ABCD-AbCdEf._adb-tls-connect._tcp", "0123456789ABCDEF"):
            self.assertTrue(valid_serial(good), good)
        for bad in ("", "-s", "--help", "-e", EMULATOR + "\n", EMULATOR + " ", "a b", "$(id)", f"{EMULATOR};reboot", "a/b", "a*", "????????????",
                    "x" * 129, None, 5, "０１２３", "émulator-5554"):
            self.assertFalse(valid_serial(bad), repr(bad))

    def test_package_names_are_dotted_words_and_nothing_else(self):
        for good in (APP, "com.android.settings", "a.b", "com.example.my_app2", "Com.Example.App"):
            self.assertTrue(valid_package(good), good)
        for bad in ("", "app", "com..example", ".com.example", "com.example.", "com.example-app.x", "1com.example", "com.1example",
                    "com.example.app\n", "com.example.app ", "com.example;id", "com.example/app", "$(id).x", None, 7,
                    "com." + "a" * 252, "com.exämple"):
            self.assertFalse(valid_package(bad), repr(bad))
        self.assertTrue(valid_package("com." + "a" * 251))

    def test_an_emulator_is_told_from_a_phone_by_its_serial_and_the_ports_an_emulator_has(self):
        for serial in ("emulator-5554", "emulator-5556", "emulator-5682", "emulator-5584"):
            self.assertEqual("emulator", android_capture.kind_of(serial), serial)
        for serial in (PHONE, "emulator-5555", "emulator-5552", "emulator-5684", "emulator-9999", "emulator-55540", "xemulator-5554",
                       "emulator-5554x", "192.168.0.5:5555"):
            self.assertEqual("physical", android_capture.kind_of(serial), serial)


class ShapeTests(unittest.TestCase):
    def test_exactly_the_calls_the_module_makes_are_allowed(self):
        for args in (["version"], ["devices", "-l"], ["-s", EMULATOR, "exec-out", "screencap", "-p"],
                     ["-s", PHONE, "shell", "getprop", "ro.build.version.sdk"], ["-s", PHONE, "shell", "getprop", "sys.boot_completed"],
                     ["-s", EMULATOR, "shell", "pidof", APP]):
            self.assertTrue(allowed_shape(args), args)

    def test_everything_else_is_refused(self):
        s = ["-s", EMULATOR]
        for args in ([], ["devices"], ["devices", "-l", "extra"], ["version", "-v"], ["install", "a.apk"], ["-s", EMULATOR, "install", "a.apk"],
                     [*s, "uninstall", APP], [*s, "push", "a", "/sdcard/a"], [*s, "pull", "/sdcard/a"], [*s, "reboot"], [*s, "root"],
                     ["connect", "192.168.0.5"], ["disconnect"], ["kill-server"], ["start-server"], ["emu", "kill"], [*s, "emu", "kill"],
                     [*s, "shell"], [*s, "shell", "id"], [*s, "shell", "rm", "-rf", "/sdcard"], [*s, "shell", "getprop"],
                     [*s, "shell", "getprop", "ro.serialno"], [*s, "shell", "getprop", "ro.build.version.sdk", "x"],
                     [*s, "shell", "pidof"], [*s, "shell", "pidof", APP, "extra"], [*s, "shell", "pidof", "a;reboot"],
                     [*s, "shell", "pidof", "-s", APP], [*s, "shell", "cmd", "locale", "get-app-locales", APP],
                     [*s, "shell", "cmd", "locale", "set-app-locales", APP, "--locales", "ja"], [*s, "shell", "am", "start", APP],
                     [*s, "shell", "screencap", "-p"], [*s, "exec-out"], [*s, "exec-out", "screencap"], [*s, "exec-out", "screencap", "-p", "/sdcard/a.png"],
                     [*s, "exec-out", "screencap", "-d", "1", "-p"], [*s, "exec-out", "cat", "/sdcard/a"], ["exec-out", "screencap", "-p"],
                     ["shell", "getprop", "sys.boot_completed"], ["-e", "exec-out", "screencap", "-p"], ["-d", "exec-out", "screencap", "-p"],
                     ["-e", EMULATOR, "exec-out", "screencap", "-p"], ["-d", EMULATOR, "exec-out", "screencap", "-p"],
                     ["-S", EMULATOR, "exec-out", "screencap", "-p"], ["x", EMULATOR, "exec-out", "screencap", "-p"],
                     ["-t", "1", "exec-out", "screencap", "-p"], ["--serial", EMULATOR, "exec-out", "screencap", "-p"],
                     ["-s", "-e", "exec-out", "screencap", "-p"], ["-s", "", "exec-out", "screencap", "-p"], ["-s", "a b", "exec-out", "screencap", "-p"],
                     ["-H", "example.com", "devices", "-l"], ["-P", "5038", "devices", "-l"], ["-L", "tcp:1", "devices", "-l"],
                     ["devices", "-l", "-s", EMULATOR], ("devices", "-l"), "devices -l", None, [None], [5], ["devices", b"-l"]):
            self.assertFalse(allowed_shape(args), args)

    def test_the_source_never_uses_a_shell_and_never_starts_or_changes_a_device(self):
        source = Path(android_capture.__file__).read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"shell\s*=\s*True|os\.system|os\.popen|Popen|check_output|\bshlex\b", source))
        self.assertIsNone(re.search(r"""["'](install|uninstall|push|pull|reboot|root|connect|disconnect|kill-server|start-server|emu|remount|sideload)["']""", source))
        self.assertIsNone(re.search(r"os\.environ\[|ANDROID_SERIAL|ADB_SERVER_SOCKET", source.replace('environ[name]', '')))


class RunnerTests(unittest.TestCase):
    def test_a_call_that_is_not_an_allowed_shape_never_reaches_the_program(self):
        with patch("android_capture.subprocess.run") as run:
            for args in (["install", "a.apk"], ["-s", EMULATOR, "reboot"], ["kill-server"], ["start-server"], ["connect", "10.0.0.1"], [],
                         ["devices", "-l\0"], ["-s", EMULATOR + "\0", "exec-out", "screencap", "-p"], "devices", None):
                with self.subTest(args), self.assertRaises(ValueError):
                    android_capture.adb(Path(ADB), args, 10)
            for timeout in (0, -1, None, "10", 1.5, True):
                with self.subTest(timeout), self.assertRaises(ValueError):
                    android_capture.adb(Path(ADB), ["devices", "-l"], timeout)
            run.assert_not_called()

    def test_every_call_is_the_sdk_adb_at_a_fixed_server_address_with_a_list_a_timeout_and_no_shell(self):
        fake = FakeAdb()
        with patch("android_capture.subprocess.run", fake):
            android_capture.adb(Path(ADB), ["-s", EMULATOR, "shell", "getprop", "sys.boot_completed"], 15)
        argv, kwargs = fake.calls[0]
        self.assertEqual([ADB, "-H", "127.0.0.1", "-P", "5037", "-s", EMULATOR, "shell", "getprop", "sys.boot_completed"], argv)
        self.assertEqual(15, kwargs["timeout"])
        self.assertIs(False, kwargs["shell"])
        self.assertEqual(subprocess.DEVNULL, kwargs["stdin"])

    def test_the_environment_is_built_from_scratch_and_carries_nothing_that_could_pick_another_device_or_server(self):
        fake = FakeAdb()
        dirty = {"HOME": "/Users/someone", "PATH": "/opt/other:/usr/bin", "ANDROID_SERIAL": "emulator-5556", "ADB_SERVER_SOCKET": "tcp:other:5037",
                 "ANDROID_ADB_SERVER_ADDRESS": "other", "ANDROID_ADB_SERVER_PORT": "9", "ADB_TRACE": "all", "ANDROID_HOME": "/elsewhere"}
        with patch.dict("android_capture.os.environ", dirty, clear=True), patch("android_capture.subprocess.run", fake):
            android_capture.adb(Path(ADB), ["devices", "-l"], 15)
        self.assertEqual({"HOME": "/Users/someone", "PATH": "/usr/bin:/bin"}, fake.calls[0][1]["env"])

    def test_a_missing_adb_a_timeout_and_an_os_error_become_messages_without_a_trace(self):
        cases = ((FileNotFoundError("x"), "adbが見つかりません"), (subprocess.TimeoutExpired([ADB], 15), "15秒"), (PermissionError("x"), "adbが見つかりません"))
        for error, word in cases:
            with self.subTest(type(error).__name__), patch("android_capture.subprocess.run", side_effect=error), \
                    self.assertRaisesRegex(ValueError, word):
                android_capture.adb(Path(ADB), ["devices", "-l"], 15)


class FindAdbTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def sdk(self, name, mode=0o755):
        folder = self.root / name / "platform-tools"
        folder.mkdir(parents=True)
        program = folder / "adb"
        program.write_bytes(b"#!/bin/sh\n")
        program.chmod(mode)
        return self.root / name, program

    def test_the_first_sdk_that_has_an_adb_is_used_in_the_documented_order(self):
        home = self.root / "home"
        default = home / "Library" / "Android" / "sdk" / "platform-tools"
        default.mkdir(parents=True)
        (default / "adb").write_bytes(b"x")
        (default / "adb").chmod(0o755)
        first, first_adb = self.sdk("first")
        second, second_adb = self.sdk("second")
        self.assertEqual(first_adb, android_capture.find_adb({"ANDROID_HOME": str(first), "ANDROID_SDK_ROOT": str(second)}, home))
        self.assertEqual(second_adb, android_capture.find_adb({"ANDROID_SDK_ROOT": str(second)}, home))
        self.assertEqual(default / "adb", android_capture.find_adb({}, home))
        self.assertEqual(second_adb, android_capture.find_adb({"ANDROID_HOME": str(self.root / "none"), "ANDROID_SDK_ROOT": str(second)}, home))

    def test_the_path_is_never_searched(self):
        other, _ = self.sdk("elsewhere")
        with self.assertRaisesRegex(ValueError, "PATHは探しません"):
            android_capture.find_adb({"PATH": str(other / "platform-tools")}, self.root / "empty-home")

    def test_a_link_to_the_adb_is_followed_to_the_real_file(self):
        sdk, program = self.sdk("real")
        link = self.root / "linked" / "platform-tools"
        link.mkdir(parents=True)
        (link / "adb").symlink_to(program)
        self.assertEqual(program, android_capture.find_adb({"ANDROID_HOME": str(self.root / "linked")}, self.root / "h"))

    def test_a_file_that_cannot_be_trusted_as_the_sdk_adb_is_refused_with_the_reason(self):
        cases = (("実行できません", self.sdk("noexec", 0o644)[0]), ("書き込み権限が安全ではありません", self.sdk("groupw", 0o775)[0]),
                 ("書き込み権限が安全ではありません", self.sdk("otherw", 0o757)[0]))
        for word, sdk in cases:
            with self.subTest(sdk.name), self.assertRaisesRegex(ValueError, word):
                android_capture.find_adb({"ANDROID_HOME": str(sdk)}, self.root / "h")
        renamed = self.root / "renamed" / "platform-tools"
        renamed.mkdir(parents=True)
        (renamed / "tool").write_bytes(b"x")
        (renamed / "tool").chmod(0o755)
        (renamed / "adb").symlink_to(renamed / "tool")
        with self.assertRaisesRegex(ValueError, "adbという名前"):
            android_capture.find_adb({"ANDROID_HOME": str(self.root / "renamed")}, self.root / "h")
        folder = self.root / "folder" / "platform-tools" / "adb"
        folder.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "通常のファイル"):
            android_capture.find_adb({"ANDROID_HOME": str(self.root / "folder")}, self.root / "h")

    def test_nothing_found_says_where_it_looked(self):
        with self.assertRaisesRegex(ValueError, "見つかりません.*platform-tools"):
            android_capture.find_adb({"ANDROID_HOME": str(self.root / "none")}, self.root / "h")

    def test_an_adb_owned_by_someone_else_is_refused(self):
        sdk, _ = self.sdk("owned")
        with patch("android_capture.os.getuid", return_value=os.getuid() + 1000), self.assertRaisesRegex(ValueError, "安全ではありません"):
            android_capture.find_adb({"ANDROID_HOME": str(sdk)}, self.root / "h")


class ServerTests(unittest.TestCase):
    def check(self, fake, **server):
        with patch("android_capture.subprocess.run", fake), running_server(**server):
            return android_capture.check_server(Path(ADB))

    def test_a_server_of_the_same_version_is_accepted_and_the_adb_is_described(self):
        fake = FakeAdb()
        info = self.check(fake)
        self.assertEqual({"path": ADB, "protocol_version": 41, "version": "36.0.2-14143358"}, info)
        self.assertEqual([["version"]], fake.args())

    def test_the_server_is_asked_only_for_its_version(self):
        connection = FakeConnection(server_reply())
        with patch("android_capture.socket.create_connection", return_value=connection) as connect:
            self.assertEqual(41, android_capture.server_version())
        connect.assert_called_once_with(("127.0.0.1", 5037), timeout=2)
        self.assertEqual([b"000chost:version"], connection.sent)

    def test_no_server_is_reported_and_never_started(self):
        fake = FakeAdb()
        with patch("android_capture.subprocess.run", fake), patch("android_capture.socket.create_connection", side_effect=ConnectionRefusedError()), \
                self.assertRaisesRegex(ValueError, "起動しません.*start-server"):
            android_capture.check_server(Path(ADB))
        self.assertEqual([["version"]], fake.args())

    def test_a_server_of_another_version_is_refused_because_adb_would_replace_it(self):
        with self.assertRaisesRegex(ValueError, "版42.*版41.*入れ替え"):
            self.check(FakeAdb(), version=42)

    def test_an_answer_that_is_not_a_version_is_refused(self):
        for reply in (b"", b"FAIL0004", b"OKAY", b"OKAY0004zz", b"OKAY00ffab"):
            with self.subTest(reply), patch("android_capture.socket.create_connection", return_value=FakeConnection(reply)), \
                    self.assertRaisesRegex(ValueError, "版を読めませんでした"):
                android_capture.server_version()
        with patch("android_capture.socket.create_connection", side_effect=OSError("no route")), self.assertRaisesRegex(ValueError, "版を読めませんでした"):
            android_capture.server_version()

    def test_an_adb_whose_version_cannot_be_read_is_refused_before_the_server_is_asked(self):
        class Odd(FakeAdb):
            def __call__(self, argv, **kwargs):
                self.calls.append((list(argv), kwargs))
                return subprocess.CompletedProcess(argv, 0, b"something else\n", b"")
        with patch("android_capture.subprocess.run", Odd()), patch("android_capture.socket.create_connection") as connect, \
                self.assertRaisesRegex(ValueError, "adbの版を読めませんでした"):
            android_capture.check_server(Path(ADB))
        connect.assert_not_called()


class ListTests(unittest.TestCase):
    def listed(self, fake, **server):
        with patch("android_capture.find_adb", return_value=Path(ADB)), patch("android_capture.subprocess.run", fake), running_server(**server):
            return android_capture.list_devices()

    def test_the_connected_devices_are_listed_with_their_state_and_kind(self):
        result = self.listed(FakeAdb(devices_text=LISTING))
        by_serial = {item["serial"]: item for item in result["devices"]}
        self.assertEqual(5, result["count"])
        self.assertEqual({"emulator-5554", "emulator-5556", "R5CT123ABCD", "0123456789ABCDEF", "192.168.0.5:5555"}, set(by_serial))
        emulator = by_serial["emulator-5554"]
        self.assertEqual(("device", "emulator", True, False), (emulator["state"], emulator["kind"], emulator["usable"], emulator["needs_allow_physical"]))
        self.assertEqual(("sdk_gphone64_arm64", "emu64a"), (emulator["model"], emulator["device"]))
        phone = by_serial["R5CT123ABCD"]
        self.assertEqual(("device", "physical", True, True, "Phone_X"), (phone["state"], phone["kind"], phone["usable"], phone["needs_allow_physical"], phone["model"]))
        self.assertEqual("unauthorized", by_serial["0123456789ABCDEF"]["state"])
        self.assertFalse(by_serial["0123456789ABCDEF"]["usable"])
        self.assertEqual("offline", by_serial["emulator-5556"]["state"])
        self.assertEqual(["emulator", "emulator", "physical", "physical", "physical"], [item["kind"] for item in result["devices"]])
        self.assertEqual({"path": ADB, "protocol_version": 41, "version": "36.0.2-14143358"}, result["adb"])

    def test_a_row_with_a_serial_adb_does_not_print_properly_is_left_out(self):
        result = self.listed(FakeAdb(devices_text=LISTING))
        self.assertNotIn("????????????", json.dumps(result))

    def test_text_before_the_header_and_blank_lines_are_ignored(self):
        text = "* daemon not running; starting now at tcp:5037\n* daemon started successfully\n" + listing((EMULATOR, "device"))
        self.assertEqual([EMULATOR], [item["serial"] for item in self.listed(FakeAdb(devices_text=text))["devices"]])

    def test_no_device_says_so_and_how_to_get_one(self):
        result = self.listed(FakeAdb(rows=()))
        self.assertEqual(0, result["count"])
        self.assertTrue(any("見ている端末がありません" in note for note in result["notes"]))

    def test_the_notes_say_a_phone_needs_the_flag_and_a_device_that_is_not_ready_cannot_be_taken(self):
        notes = " ".join(self.listed(FakeAdb(devices_text=LISTING))["notes"])
        self.assertIn("--allow-physical", notes)
        self.assertIn("unauthorized", notes)
        self.assertNotIn("--allow-physical", " ".join(self.listed(FakeAdb(rows=((EMULATOR, "device"),)))["notes"]))

    def test_a_list_that_cannot_be_read_is_an_error(self):
        for text in ("", "error: something\n"):
            with self.subTest(text), self.assertRaisesRegex(ValueError, "一覧を読めませんでした"):
                self.listed(FakeAdb(devices_text=text))

    def test_listing_only_asks_adb_for_its_version_and_the_device_list(self):
        fake = FakeAdb()
        self.listed(fake)
        self.assertEqual([["version"], ["devices", "-l"]], fake.args())

    def test_without_a_server_nothing_is_started_and_no_device_is_asked(self):
        fake = FakeAdb()
        with patch("android_capture.find_adb", return_value=Path(ADB)), patch("android_capture.subprocess.run", fake), \
                patch("android_capture.socket.create_connection", side_effect=ConnectionRefusedError()), self.assertRaisesRegex(ValueError, "start-server"):
            android_capture.list_devices()
        self.assertNotIn(["devices", "-l"], fake.args())


class OutTests(Folders):
    def test_an_output_folder_inside_the_workspace_the_playbook_or_a_pack_is_refused_before_adb_is_called(self):
        for out, word in ((self.workspace / "shots", "外のフォルダ"), (self.playbook / "shots", "外のフォルダ"),
                          (self.root / "07_submission", "素材パック"), (self.root / "x" / "02_images" / "a", "素材パック")):
            fake = FakeAdb()
            with self.subTest(out), self.assertRaisesRegex(ValueError, word):
                self.run_shot(fake, out=out)
            self.assertEqual([], fake.calls)

    def test_a_link_a_file_and_a_missing_parent_are_refused(self):
        real = self.root / "real"
        real.mkdir()
        link = self.root / "link"
        link.symlink_to(real)
        file = self.root / "file"
        file.write_text("x")
        for out, word in ((link, "リンク"), (file, "フォルダにしてください"), (self.root / "no" / "shots", "親フォルダ")):
            with self.subTest(out), self.assertRaisesRegex(ValueError, word):
                self.run_shot(FakeAdb(), out=out)


class ShotTests(Folders):
    def test_one_shot_asks_adb_exactly_these_questions_and_each_call_to_the_device_names_it(self):
        fake = FakeAdb()
        result = self.run_shot(fake, app=APP)
        self.assertEqual([["version"], ["devices", "-l"], ["-s", EMULATOR, "shell", "getprop", "sys.boot_completed"],
                          ["-s", EMULATOR, "shell", "getprop", "ro.build.version.sdk"], ["-s", EMULATOR, "shell", "pidof", APP],
                          ["-s", EMULATOR, "exec-out", "screencap", "-p"]], fake.args())
        for argv, kwargs in fake.calls:
            self.assertEqual([ADB, "-H", "127.0.0.1", "-P", "5037"], argv[:5])
            self.assertIs(False, kwargs["shell"])
            self.assertIn("timeout", kwargs)
        data = (self.out / "01.png").read_bytes()
        self.assertEqual(png(*ROOMY), data)
        self.assertEqual({"name": "01.png", "path": str(self.out.resolve() / "01.png"), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                          "width": 1080, "height": 2400, "color_type": 2, "alpha": False}, result["file"])
        self.assertEqual((EMULATOR, "emulator", 35), (result["device"]["serial"], result["device"]["kind"], result["device"]["api_level"]))
        self.assertEqual(APP, result["app"])
        self.assertEqual(["01.png"], sorted(path.name for path in self.out.iterdir()))

    def test_without_an_app_the_result_says_the_app_was_not_checked_and_pidof_is_not_called(self):
        fake = FakeAdb()
        result = self.run_shot(fake)
        self.assertTrue(any("起動しているかは確認していません" in note for note in result["notes"]))
        self.assertNotIn("pidof", json.dumps(fake.args()))

    def test_the_notes_say_nothing_on_the_device_was_changed_and_that_the_pack_was_not_touched(self):
        notes = " ".join(self.run_shot(FakeAdb())["notes"])
        self.assertIn("変えていません", notes)
        self.assertIn("素材パックには入れていません", notes)

    def test_the_next_shot_takes_the_next_number_and_nothing_is_replaced(self):
        self.out.mkdir()
        (self.out / "01.png").write_bytes(b"mine")
        (self.out / "03.png").write_bytes(b"also mine")
        self.assertEqual("02.png", self.run_shot(FakeAdb())["file"]["name"])
        self.assertEqual("04.png", self.run_shot(FakeAdb())["file"]["name"])
        self.assertEqual(b"mine", (self.out / "01.png").read_bytes())
        self.assertEqual(b"also mine", (self.out / "03.png").read_bytes())

    def test_a_folder_with_99_pictures_is_refused_and_nothing_is_added(self):
        self.out.mkdir()
        for number in range(1, 100):
            (self.out / f"{number:02d}.png").write_bytes(b"x")
        with self.assertRaisesRegex(ValueError, "99枚"):
            self.run_shot(FakeAdb())
        self.assertEqual(99, len(list(self.out.iterdir())))

    def test_a_number_taken_in_the_meantime_is_never_overwritten(self):
        self.out.mkdir()
        fake = FakeAdb()
        with patch("android_capture.next_name", return_value="01.png"):
            (self.out / "01.png").write_bytes(b"mine")
            with self.assertRaisesRegex(ValueError, "上書きせずに中止"):
                self.run_shot(fake)
        self.assertEqual(b"mine", (self.out / "01.png").read_bytes())
        self.assertEqual(["01.png"], sorted(path.name for path in self.out.iterdir()))

    def test_a_failed_shot_leaves_no_part_file_and_removes_a_folder_it_made(self):
        for fake, word in ((FakeAdb(screencap_code=1, screencap_error="error: closed"), "撮れませんでした.*error: closed"),
                           (FakeAdb(picture=None), "撮れませんでした"), (FakeAdb(picture=b""), "撮れませんでした"),
                           (FakeAdb(picture=b"not a picture"), "PNGとして読めません"),
                           (FakeAdb(picture=png(10, 10)[:-5]), "PNGとして読めません"),
                           (FakeAdb(picture=b"error: no displays\n"), "PNGとして読めません")):
            with self.subTest(word), self.assertRaisesRegex(ValueError, word):
                self.run_shot(fake)
            self.assertFalse(self.out.exists())
        self.out.mkdir()
        with self.assertRaises(ValueError):
            self.run_shot(FakeAdb(picture=b"junk"))
        self.assertEqual([], list(self.out.iterdir()))

    def test_a_picture_over_the_limit_is_refused(self):
        with patch("android_capture.FILE_LIMIT", 10), self.assertRaisesRegex(ValueError, "大きすぎます"):
            self.run_shot(FakeAdb())
        self.assertFalse(self.out.exists())

    def test_a_link_planted_at_the_part_file_name_is_never_followed_into_another_file(self):
        self.out.mkdir()
        victim = self.root / "victim.txt"
        victim.write_text("keep me")
        part = self.out / f".shot-{hashlib.sha256(EMULATOR.encode()).hexdigest()[:8]}.part"
        part.symlink_to(victim)
        fake = FakeAdb()
        with patch("pathlib.Path.unlink"), self.assertRaisesRegex(ValueError, "一時ファイルを新しく作れませんでした"):
            self.run_shot(fake)
        self.assertEqual("keep me", victim.read_text())
        self.assertNotIn(["-s", EMULATOR, "exec-out", "screencap", "-p"], fake.args())

    def test_an_interrupt_leaves_no_part_file_and_no_folder(self):
        with self.assertRaises(KeyboardInterrupt):
            self.run_shot(FakeAdb(raises={"exec-out": KeyboardInterrupt()}))
        self.assertFalse(self.out.exists())

    def test_a_device_that_is_not_connected_is_refused_and_no_device_call_is_made(self):
        fake = FakeAdb()
        with self.assertRaisesRegex(ValueError, "つながっていません.*起動せず"):
            self.run_shot(fake, serial="emulator-5560")
        self.assertEqual([["version"], ["devices", "-l"]], fake.args())
        self.assertFalse(self.out.exists())

    def test_a_device_that_is_not_ready_is_refused_with_its_state(self):
        for state in ("offline", "unauthorized", "no permissions", "recovery", "bootloader"):
            fake = FakeAdb(rows=((EMULATOR, state),))
            with self.subTest(state), self.assertRaisesRegex(ValueError, f"「{state.split()[0]}"):
                self.run_shot(fake)
            self.assertNotIn(["-s", EMULATOR, "exec-out", "screencap", "-p"], fake.args())

    def test_a_phone_is_refused_without_allow_physical_and_taken_with_it(self):
        fake = FakeAdb(rows=((PHONE, "device"),))
        with self.assertRaisesRegex(ValueError, "--allow-physical"):
            self.run_shot(fake, serial=PHONE)
        self.assertEqual([["version"], ["devices", "-l"]], fake.args())
        self.assertFalse(self.out.exists())
        with_flag = self.run_shot(FakeAdb(rows=((PHONE, "device"),)), serial=PHONE, allow_physical=True)
        self.assertEqual("physical", with_flag["device"]["kind"])
        self.assertTrue(any("個人情報" in note for note in with_flag["notes"]))
        self.assertTrue((self.out / "01.png").is_file())

    def test_allow_physical_does_not_let_an_odd_serial_pass_as_an_emulator(self):
        fake = FakeAdb(rows=(("emulator-5555", "device"),))
        with self.assertRaisesRegex(ValueError, "--allow-physical"):
            self.run_shot(fake, serial="emulator-5555")

    def test_the_flag_changes_nothing_for_an_emulator(self):
        without = self.run_shot(FakeAdb())
        self.assertFalse(any("個人情報" in note for note in without["notes"]))
        self.assertEqual("02.png", self.run_shot(FakeAdb(), allow_physical=True)["file"]["name"])

    def test_a_device_that_has_not_finished_booting_is_refused(self):
        for value in ("", "0", "2"):
            fake = FakeAdb(props={"sys.boot_completed": value})
            with self.subTest(value), self.assertRaisesRegex(ValueError, "起動が終わっていません"):
                self.run_shot(fake)
            self.assertNotIn(["-s", EMULATOR, "exec-out", "screencap", "-p"], fake.args())

    def test_an_app_that_is_not_running_is_refused_and_not_started(self):
        for fake in (FakeAdb(pids="", pid_code=1), FakeAdb(pids="", pid_code=0)):
            with self.subTest(fake.pid_code), self.assertRaisesRegex(ValueError, "起動していません.*起動しません"):
                self.run_shot(fake, app=APP)
            self.assertNotIn(["-s", EMULATOR, "exec-out", "screencap", "-p"], fake.args())
            self.assertFalse(self.out.exists())

    def test_two_processes_count_as_running_and_a_pidof_that_does_not_exist_is_an_error_not_a_guess(self):
        self.assertEqual(APP, self.run_shot(FakeAdb(pids="123 456\n"), app=APP)["app"])
        with self.assertRaisesRegex(ValueError, "確かめられませんでした"):
            self.run_shot(FakeAdb(pids="/system/bin/sh: pidof: not found\n", pid_code=127), app=APP)

    def test_a_bad_serial_or_package_is_refused_before_anything_runs(self):
        for kwargs, word in (({"serial": "-s"}, "--device"), ({"serial": "a b"}, "--device"), ({"serial": ""}, "--device"),
                             ({"app": "app"}, "--app"), ({"app": "a;b.c"}, "--app"), ({"app": ""}, "--app")):
            fake = FakeAdb()
            with self.subTest(kwargs), self.assertRaisesRegex(ValueError, word):
                self.run_shot(fake, **kwargs)
            self.assertEqual([], fake.calls)

    def test_a_server_that_is_not_running_or_of_another_version_stops_the_shot_before_any_device_call(self):
        fake = FakeAdb()
        with patch("android_capture.find_adb", return_value=Path(ADB)), patch("android_capture.subprocess.run", fake), \
                patch("android_capture.socket.create_connection", side_effect=ConnectionRefusedError()), self.assertRaisesRegex(ValueError, "start-server"):
            android_capture.shot(EMULATOR, self.out, None, self.workspace, self.playbook)
        self.assertEqual([["version"]], fake.args())
        fake = FakeAdb()
        with self.assertRaisesRegex(ValueError, "版が違います"):
            self.run_shot(fake, server=40)
        self.assertEqual([["version"]], fake.args())
        self.assertFalse(self.out.exists())

    def test_the_size_is_judged_against_google_plays_ranges_and_the_picture_is_never_changed(self):
        result = self.run_shot(FakeAdb(picture=png(1080, 2400)))
        self.assertEqual("listed", result["size"]["state"])
        self.assertEqual(["phone", "tablet"], [slot["kind"] for slot in result["size"]["slots"]])
        self.assertTrue(result["size"]["form"]["ok"])
        wide = self.run_shot(FakeAdb(picture=png(300, 700)))
        self.assertEqual("not_listed", wide["size"]["state"])
        self.assertEqual(png(300, 700), (self.out / "02.png").read_bytes())

    def test_a_picture_with_alpha_is_taken_unchanged_and_the_notes_say_google_play_does_not_take_it(self):
        result = self.run_shot(FakeAdb(picture=png(1080, 2400, color=6)))
        self.assertTrue(result["file"]["alpha"])
        self.assertFalse(result["size"]["form"]["ok"])
        self.assertTrue(any("アルファ" in note and "変換しません" in note for note in result["notes"]))
        self.assertEqual(png(1080, 2400, color=6), (self.out / "01.png").read_bytes())

    def test_the_result_holds_no_picture_and_no_file_content(self):
        text = json.dumps(self.run_shot(FakeAdb(), app=APP), ensure_ascii=False)
        self.assertNotIn("IHDR", text)
        self.assertLess(len(text), 5000)


class PlaySizeTests(unittest.TestCase):
    def kinds(self, width, height, **kwargs):
        result = play_sizes.describe_play_size(width, height, kwargs.get("color", 2), kwargs.get("alpha", False), kwargs.get("size", 1000))
        return result["state"], [slot["kind"] for slot in result["slots"]]

    def test_the_phone_range_edges(self):
        for size, expected in (((320, 568), ("listed", ["phone"])), ((319, 568), ("not_listed", [])), ((320, 736), ("listed", ["phone"])),
                               ((320, 737), ("not_listed", [])), ((1080, 2484), ("listed", ["phone", "tablet"])), ((1080, 2485), ("not_listed", [])),
                               ((1670, 3840), ("listed", ["phone", "tablet"])), ((1669, 3841), ("not_listed", [])),
                               ((3840, 1670), ("listed", ["phone", "tablet"])), ((1670, 3841), ("listed", ["tablet"])),
                               ((3840, 3840), ("listed", ["phone", "tablet"])), ((568, 320), ("listed", ["phone"])), ((320, 320), ("listed", ["phone"]))):
            with self.subTest(size):
                self.assertEqual(expected, self.kinds(*size))

    def test_the_tablet_range_edges(self):
        for size, expected in (((1079, 1080), ("listed", ["phone"])), ((1080, 1080), ("listed", ["phone", "tablet"])),
                               ((4000, 4000), ("listed", ["tablet"])), ((7680, 7680), ("listed", ["tablet"])), ((7681, 7680), ("not_listed", [])),
                               ((7680, 7681), ("not_listed", [])), ((7680, 3340), ("listed", ["tablet"])), ((7680, 3339), ("not_listed", [])),
                               ((1080, 7680), ("not_listed", []))):
            with self.subTest(size):
                self.assertEqual(expected, self.kinds(*size))

    def test_a_size_outside_every_range_says_why_for_each_range_and_does_not_round(self):
        result = play_sizes.describe_play_size(300, 800, 2, False, 1000)
        self.assertEqual([], result["slots"])
        self.assertIn("300×800", result["message"])
        self.assertIn("320に届かない", result["message"])
        self.assertIn("2.3倍を超える", result["message"])
        self.assertIn("拡大・切り抜きもしません", result["message"])

    def test_the_message_does_not_pretend_a_pixel_size_tells_the_device_type(self):
        message = play_sizes.describe_play_size(1080, 2400, 2, False, 1000)["message"]
        self.assertIn("画素数からは決められません", message)
        self.assertIn("Wear OS", message)

    def test_the_file_form_is_a_24_bit_png_without_alpha_within_8_mb(self):
        limit = 8 * 1024 * 1024
        for color, alpha, size, ok in ((2, False, 1, True), (2, False, limit, True), (2, False, limit + 1, False), (6, True, 1, False),
                                       (4, True, 1, False), (2, True, 1, False), (0, False, 1, False), (3, False, 1, False)):
            with self.subTest((color, alpha, size)):
                form = play_sizes.describe_play_size(1080, 2400, color, alpha, size)["form"]
                self.assertIs(ok, form["ok"])
                self.assertEqual(ok, form["problems"] == [])
        self.assertIn("アルファ", play_sizes.describe_play_size(1080, 2400, 6, True, 1)["form"]["problems"][0])
        self.assertIn("8 MB", play_sizes.describe_play_size(1080, 2400, 2, False, limit + 1)["form"]["problems"][0])

    def test_data_that_cannot_be_read_or_is_not_verified_states_no_range(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "rules.json"
            for text in ("", "{", "[]", '{"screenshot_rules": 5}', '{"screenshot_rules": []}'):
                path.write_text(text)
                with self.subTest(text):
                    result = play_sizes.describe_play_size(1080, 2400, 2, False, 1, path=path)
                    self.assertEqual(("unverified", []), (result["state"], result["slots"]))
                    self.assertIn("未確認", result["message"])
            self.assertEqual("unverified", play_sizes.describe_play_size(1080, 2400, 2, False, 1, path=Path(folder) / "none.json")["state"])

    def test_an_entry_that_is_unverified_dated_in_the_future_or_malformed_is_left_out(self):
        good = {"id": "A", "kind": "phone", "status": "verified", "title": "phone", "min_side": 320, "max_side": 3840, "max_ratio": 2.3,
                "verified_on": "2026-12-09"}
        today = date(2026, 12, 20)
        for change in ({"status": "unverified"}, {"verified_on": "2027-01-01"}, {"verified_on": "yesterday"}, {"min_side": "320"}, {"min_side": True},
                       {"min_side": 0}, {"min_side": 4000}, {"max_ratio": 0.5}, {"max_ratio": True}, {"max_ratio": "2.3"}, {"max_ratio": 1000}, {"id": 3},
                       {"title": None}):
            with tempfile.TemporaryDirectory() as folder, self.subTest(change):
                path = Path(folder) / "rules.json"
                path.write_text(json.dumps({"screenshot_rules": [{**good, **change}]}))
                self.assertEqual({}, play_sizes.load_rules(today, path)[0])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "rules.json"
            path.write_text(json.dumps({"screenshot_rules": [good, {**good, "id": "B", "max_side": 10}]}))
            self.assertEqual("A", play_sizes.load_rules(today, path)[0]["phone"]["id"])

    def test_old_data_is_still_used_but_marked_stale(self):
        result = play_sizes.describe_play_size(1080, 2400, 2, False, 1, today=date(2027, 6, 30))
        self.assertEqual("stale", result["state"])
        self.assertIn("日数がたっています", result["message"])

    def test_the_data_file_names_its_source_and_the_day_it_was_read(self):
        entries = json.loads(play_sizes.DATA.read_text(encoding="utf-8"))["screenshot_rules"]
        self.assertEqual({"phone", "tablet", "format"}, {entry["kind"] for entry in entries})
        for entry in entries:
            self.assertEqual("verified", entry["status"])
            self.assertTrue(entry["source_url"].startswith("https://support.google.com/"))
            self.assertRegex(entry["verified_on"], r"^\d{4}-\d{2}-\d{2}$")
        rules, problem = play_sizes.load_rules(date(2026, 12, 9))
        self.assertIsNone(problem)
        self.assertEqual({"phone", "tablet", "format"}, set(rules))


class DriftTests(Folders):
    """delivery/assets.py keeps Google Play's numbers as plain constants. The same sizes have to be accepted or refused by
    both, or one of them is out of date."""
    def accepted_by_assets(self, slot, width, height, color):
        pack = self.root / f"pack-{slot}-{width}-{height}-{color}"
        manifest = pack / "07_submission" / "image-manifest.json"
        manifest.parent.mkdir(parents=True)
        path = pack / "02_images" / "screenshots" / "google-play" / slot / "frame-01.png"
        path.parent.mkdir(parents=True)
        data = png(width, height, color)
        path.write_bytes(data)
        manifest.write_text(json.dumps({"images": [{"file": str(path.relative_to(pack)), "width": width, "height": height,
                                                    "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}]}))
        images, _ = inspect_images(pack, "android", ["ja"], "ja", {})
        return any(image["slot"] == slot for image in images)

    def test_the_phone_range_is_the_same_as_the_one_in_assets(self):
        for size in ((320, 568), (319, 568), (320, 736), (320, 737), (1670, 3840), (1669, 3841), (3840, 1670), (1080, 2484), (1080, 2485),
                     (3840, 3840), (3841, 3841), (1080, 3840)):
            with self.subTest(size):
                self.assertEqual(self.accepted_by_assets("phone", *size, 2), "phone" in self.kinds(*size))

    def test_the_tablet_range_is_the_same_as_the_one_in_assets_inside_the_ratio_limit(self):
        for size in ((1080, 1080), (1079, 1080), (7680, 7680), (7681, 7680), (4000, 4000), (7680, 3340), (1080, 2400), (2000, 1100)):
            with self.subTest(size):
                for slot in ("tablet-7", "tablet-10"):
                    self.assertEqual(self.accepted_by_assets(slot, *size, 2), "tablet" in self.kinds(*size))

    def test_the_file_form_is_the_same_as_the_one_in_assets(self):
        for color, alpha in ((2, False), (6, True), (4, True), (0, False), (3, False)):
            with self.subTest(color):
                self.assertEqual(self.accepted_by_assets("phone", 1080, 2400, color),
                                 play_sizes.describe_play_size(1080, 2400, color, alpha, 1)["form"]["ok"])

    @staticmethod
    def kinds(width, height):
        return [slot["kind"] for slot in play_sizes.describe_play_size(width, height, 2, False, 1)["slots"]]


class CommandTests(Folders):
    def call(self, **kwargs):
        options = {"command": "device-capture", "platform": "android", "clean_status_bar": False, "language": None, "relaunch": False,
                   "locale": None, "wait": None, "allow_physical": False, **kwargs}
        with database(self.workspace) as db:
            return execute(self.workspace, db, argparse.Namespace(**options))

    def counts(self):
        with database(self.workspace) as db:
            return {name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
                    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}

    def under_fakes(self, fake):
        return (patch("android_capture.find_adb", return_value=Path(ADB)), patch("android_capture.subprocess.run", fake), running_server())

    def test_list_and_shot_run_through_the_command_and_save_nothing_in_storegate(self):
        before = self.counts()
        one, two, three = self.under_fakes(FakeAdb())
        with one, two, three:
            listed = self.call(device_action="list")["device_capture"]
            taken = self.call(device_action="shot", device=EMULATOR, out=str(self.out), app=APP)["device_capture"]
        self.assertEqual(1, listed["count"])
        self.assertEqual("01.png", taken["file"]["name"])
        self.assertEqual(before, self.counts())

    def test_a_phone_needs_the_flag_through_the_command_too(self):
        one, two, three = self.under_fakes(FakeAdb(rows=((PHONE, "device"),)))
        with one, two, three:
            with self.assertRaisesRegex(ValueError, "--allow-physical"):
                self.call(device_action="shot", device=PHONE, out=str(self.out), app=None)
            self.assertEqual("physical", self.call(device_action="shot", device=PHONE, out=str(self.out), app=None, allow_physical=True)["device_capture"]["device"]["kind"])

    def test_the_options_of_the_simulator_command_are_refused_for_android_before_anything_is_called(self):
        fake = FakeAdb()
        one, two, three = self.under_fakes(fake)
        with one, two, three:
            for extra in ({"clean_status_bar": True}, {"language": ["ja"], "relaunch": True}, {"relaunch": True}, {"locale": "ja_JP"}, {"wait": 3},
                          {"require_system_language": True}, {"open_url": ["myapp://screen"]}, {"open_wait": 0}):
                with self.subTest(extra), self.assertRaisesRegex(ValueError, "Androidではまだ使えません"):
                    self.call(device_action="shot", device=EMULATOR, out=str(self.out), app=APP, **extra)
        self.assertEqual([], fake.calls)
        self.assertFalse(self.out.exists())

    def test_allow_physical_is_refused_for_ios_and_a_command_without_a_platform_is_ios(self):
        with self.assertRaisesRegex(ValueError, "--platform android"):
            self.call(device_action="shot", platform="ios", device="0A1B2C3D-4E5F-6789-ABCD-EF0123456789", out=str(self.out), app=None, allow_physical=True)
        for options in ({"platform": None}, {}):
            options = {"command": "device-capture", "device_action": "shot", "device": "not a udid", "out": str(self.out), "app": None, "clean_status_bar": False,
                        "language": None, "relaunch": False, "locale": None, "wait": None, **{k: v for k, v in options.items() if v is not None}}
            with database(self.workspace) as db, self.assertRaisesRegex(ValueError, "UUID"):
                execute(self.workspace, db, argparse.Namespace(**options))


class CliTests(unittest.TestCase):
    """The real command line, with adb left alone: every case here stops before adb is called."""
    def run_cli(self, *args):
        with tempfile.TemporaryDirectory() as directory:
            env = {**os.environ, "STOREGATE_WORKSPACE_DIR": str(Path(directory) / "ws"), "ANDROID_HOME": str(Path(directory) / "none"),
                   "ANDROID_SDK_ROOT": "", "HOME": directory}
            done = subprocess.run([sys.executable, str(Path(android_capture.__file__).with_name("storegate.py")), "device-capture", *args],
                                  capture_output=True, encoding="utf-8", env=env, timeout=60, stdin=subprocess.DEVNULL)
        return done.returncode, done.stdout + done.stderr

    def test_the_platform_and_the_physical_flag_exist_and_a_wrong_platform_is_refused_by_the_parser(self):
        code, text = self.run_cli("shot", "--platform", "windows", "--device", EMULATOR, "--out", "/tmp/x")
        self.assertEqual(2, code)
        self.assertIn("--platform", text)
        code, text = self.run_cli("shot", "--platform", "android", "--allow-physical", "--device", "a b", "--out", "/tmp/x")
        self.assertNotEqual(2, code)
        self.assertNotIn("unrecognized", text)
        self.assertIn("--device", text)

    def test_the_simulator_options_are_refused_for_android_by_the_real_command(self):
        code, text = self.run_cli("shot", "--platform", "android", "--device", EMULATOR, "--out", "/tmp/x", "--language", "ja", "--relaunch")
        self.assertNotEqual(0, code)
        self.assertIn("Androidではまだ使えません", text)

    def test_the_link_options_are_refused_for_android_by_the_real_command(self):
        for extra in (("--open-url", "myapp://screen"), ("--open-wait", "0")):
            with self.subTest(extra):
                code, text = self.run_cli("shot", "--platform", "android", "--device", EMULATOR, "--out", "/tmp/x", *extra)
                self.assertNotEqual(0, code)
                self.assertIn("Androidではまだ使えません", text)
                self.assertIn(extra[0], text)

    def test_allow_physical_is_refused_for_ios_by_the_real_command(self):
        code, text = self.run_cli("shot", "--device", "0A1B2C3D-4E5F-6789-ABCD-EF0123456789", "--out", "/tmp/x", "--allow-physical")
        self.assertNotEqual(0, code)
        self.assertIn("--platform android", text)

    def test_without_an_sdk_the_list_says_where_it_looked_and_starts_nothing(self):
        code, text = self.run_cli("list", "--platform", "android")
        self.assertNotEqual(0, code)
        self.assertIn("adbが見つかりません", text)


if __name__ == "__main__":
    unittest.main()
