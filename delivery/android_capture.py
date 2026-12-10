"""Take a screenshot from an Android emulator or phone that adb already sees, into a folder the person names (stages A1 to A3).

This is the Android side of device-capture. Stage A1 lists the connected devices and takes one PNG; it changes nothing on the
device. Stage A2 (--language with --recreate) first sets the app's own language on an emulator, takes the picture and puts the
language back. Stage A3 gives --language more than once: one picture per language, each in a folder of its own, and the
language put back once at the end (see `take_languages`). Stage A6 (--drop-alpha) writes, beside each picture, a copy without
its alpha channel when every pixel is opaque (see `no_alpha`); the picture itself is never changed. Nothing here boots an emulator, starts or stops an app, installs, uninstalls, pushes,
pulls, reboots or erases anything, and it never starts, stops or replaces the adb server: a server that is not running is
reported and left alone, and so is one whose version differs from the SDK's adb (an adb client replaces such a server, which
would take it from Android Studio and every other tool using it).

Every call is the SDK's own `adb` at a path found in the SDK folders (never in PATH), with an argument list, a timeout, an
environment built from scratch and no shell. A call runs only when it has exactly one of the shapes in `allowed_shape`, and a
device serial, a package name or a list of language tags is checked against a pattern first. `-s <serial>` is always given,
because adb refuses to guess among several devices. A phone (a serial that is not `emulator-<port>`) is used only when the person
says so with --allow-physical, and its language is never changed.

The pictures go only to the folder given with --out, which is outside the StoreGate workspace and repository and is not a store
pack. A file is never replaced. Nothing is saved in StoreGate: the result names paths, sizes and hashes, and nothing is stored
or sent."""
import hashlib
import os
import re
import signal
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

from assets import inspect_png
from device_capture import (FILE_LIMIT, LANGUAGES_MAX, NEARLY_ONE_COLOR, UNCHECKED, WAIT_MAX, canonical_language, check_content,
                            check_language_folders, check_out, identical_languages, next_name)
import no_alpha
import play_sizes

HOST, PORT = "127.0.0.1", 5037
# The adb server's protocol version, as the client prints it ("Android Debug Bridge version 1.0.41") and as the server answers
# to `host:version` (hex). A client that meets a server of another version kills it and starts its own.
CLIENT_VERSION = re.compile(r"Android Debug Bridge version 1\.0\.(\d+)")
BUILD_VERSION = re.compile(r"^Version (\S{1,60})$", re.M)
# adb's serials: a USB serial, `192.168.0.5:5555`, `adb-<id>-<id>._adb-tls-connect._tcp`, `emulator-5554`. Never a leading `-`.
SERIAL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
EMULATOR = re.compile(r"emulator-([0-9]{4})")
# An emulator's console port is an even number from 5554 to 5682 and adb's is one more (Android Emulator command line page).
EMULATOR_PORTS = range(5554, 5683, 2)
PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+")
PACKAGE_MAX = 255
PROPERTIES = ("ro.build.version.sdk", "sys.boot_completed")
PIDS = re.compile(r"[0-9]+(?:\s+[0-9]+)*")
# The app's own languages (stage A2). Android 13 (API 33) added them (developer.android.com/guide/topics/resources/app-languages);
# `cmd locale get-app-locales` and `set-app-locales` are read from the platform's source and were run on a real emulator on
# 2026-12-09 (docs/DEVICE-CAPTURE.md), not from a published contract. A tag is checked by shape only: the device stores a tag
# that names no real language as it is, so what it reads back is the only check.
LOCALE_API = 33
LOCALE_TAG = r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8}){0,7}"
LOCALE_TAGS_MAX = 20
LOCALE_LIST = re.compile(LOCALE_TAG + "(?:," + LOCALE_TAG + "){0,%d}" % (LOCALE_TAGS_MAX - 1))
APP_LOCALES = re.compile(r"Locales for (\S{1,255}) for user [0-9]{1,5} are \[([^\[\]]{0,1000})\]")
UNKNOWN_PACKAGE = "Unknown package"
# Seconds between setting the language and the picture. Read on a real emulator on 2026-12-09 (API 35, Settings app, a Mac with a
# load average near 2): the picture is black at once, still changing 1 second later, and the same from 2 seconds on. 5 leaves room.
WAIT_DEFAULT = 5
DEVICE_LIST_HEADER = "List of devices attached"
OPTIONS = re.compile(r"([a-z_]+):(\S+)")
NO_ADB = ("AndroidのSDKのadbが見つかりません。Android Studioなどで SDK Platform-Tools を入れ、環境変数 ANDROID_HOME か "
          "~/Library/Android/sdk に置いてください。PATHは探しません。")
NO_SERVER = ("adbサーバーが動いていません。このコマンドはadbサーバーを起動しません。Android Studioを開くか、自分で "
             "`adb start-server` を実行してから、もう一度実行してください。")


def valid_serial(value):
    return isinstance(value, str) and SERIAL.fullmatch(value) is not None


def valid_package(value):
    return isinstance(value, str) and len(value) <= PACKAGE_MAX and PACKAGE.fullmatch(value) is not None


def kind_of(serial):
    """emulator for `emulator-<port>` with a port an emulator can have, otherwise physical (a phone, a tablet, a watch)."""
    match = EMULATOR.fullmatch(serial)
    return "emulator" if match is not None and int(match.group(1)) in EMULATOR_PORTS else "physical"


def valid_locale_list(value):
    """`ja` or `en-GB,ja`: language tags of the shape Android prints, separated by commas, and nothing else."""
    return isinstance(value, str) and LOCALE_LIST.fullmatch(value) is not None


def allowed_shape(args):
    """Whether `args` is exactly one of the calls this module makes. Anything else, such as `install`, `shell` with another
    command, `connect`, `kill-server` or a call without `-s`, is refused before it reaches adb."""
    if not isinstance(args, list):
        return False
    if args in (["version"], ["devices", "-l"]):
        return True
    if len(args) < 4 or args[0] != "-s" or not valid_serial(args[1]):
        return False
    rest = args[2:]
    if rest == ["exec-out", "screencap", "-p"]:
        return True
    if len(rest) == 3 and rest[:2] == ["shell", "getprop"]:
        return rest[2] in PROPERTIES
    if len(rest) == 3 and rest[:2] == ["shell", "pidof"]:
        return valid_package(rest[2])
    if rest[:4] == ["shell", "cmd", "locale", "get-app-locales"]:
        return len(rest) == 5 and valid_package(rest[4])
    if rest[:4] == ["shell", "cmd", "locale", "set-app-locales"]:
        # Without `--locales` the app's own languages are cleared (it follows the device's language again).
        if len(rest) == 5:
            return valid_package(rest[4])
        return len(rest) == 7 and valid_package(rest[4]) and rest[5] == "--locales" and valid_locale_list(rest[6])
    return False


def trusted(path):
    """Why this file is not used as the adb of the SDK, or None when it is: it has to be a plain file named adb that can be run,
    belongs to this user or to root, and cannot be written by the group or by others."""
    try:
        resolved = path.resolve(strict=True)
        status = resolved.stat()
    except (OSError, RuntimeError):
        return "見つかりません"
    if resolved.name != "adb" or not resolved.is_file():
        return "adbという名前の通常のファイルではありません"
    if not os.access(resolved, os.X_OK):
        return "実行できません"
    if status.st_uid not in (os.getuid(), 0) or stat.S_IMODE(status.st_mode) & 0o022:
        return "持ち主またはグループ・他の人の書き込み権限が安全ではありません"
    return None


def find_adb(environ=None, home=None):
    """The adb of the SDK, from ANDROID_HOME, ANDROID_SDK_ROOT and `~/Library/Android/sdk`, the first that has one. PATH is
    not searched: another adb there could be a different version, which would replace the running server."""
    environ = os.environ if environ is None else environ
    default = (Path(home) if home is not None else Path.home()) / "Library" / "Android" / "sdk"
    folders = [Path(environ[name]) for name in ("ANDROID_HOME", "ANDROID_SDK_ROOT") if environ.get(name)] + [default]
    problems = []
    for folder in folders:
        candidate = folder / "platform-tools" / "adb"
        why = trusted(candidate)
        if why is None:
            return candidate.resolve()
        problems.append(f"{candidate}: {why}")
    raise ValueError(NO_ADB + " 探した場所: " + " ／ ".join(problems))


def clean_text(text, limit=200):
    return "".join(ch for ch in text if ch.isprintable() or ch == " ")[:limit]


def adb(adb_path, args, timeout, stdout_file=None):
    """(returncode, stdout, stderr) of one adb call. Only a call of an allowed shape runs; nothing goes through a shell. With
    `stdout_file` (a file opened for writing) the output goes straight into it and stdout comes back empty."""
    if (not allowed_shape(args) or not all(isinstance(item, str) and "\0" not in item for item in args)
            or not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0):
        raise ValueError("adbの呼び出しが許可された形ではありません。")
    home = os.environ.get("HOME") or str(Path.home())
    try:
        done = subprocess.run([str(adb_path), "-H", HOST, "-P", str(PORT), *args], timeout=timeout, stdin=subprocess.DEVNULL,
                              stdout=stdout_file if stdout_file is not None else subprocess.PIPE, stderr=subprocess.PIPE,
                              shell=False, check=False, env={"HOME": home, "PATH": "/usr/bin:/bin"})
    except FileNotFoundError:
        raise ValueError(NO_ADB) from None
    except subprocess.TimeoutExpired:
        raise ValueError(f"adb {args[2] if args[:1] == ['-s'] else args[0]} が{timeout}秒で終わりませんでした。"
                         "端末の状態を確認してください。") from None
    except OSError:
        raise ValueError(NO_ADB) from None
    return (done.returncode, (done.stdout or b"").decode("utf-8", errors="replace"),
            (done.stderr or b"").decode("utf-8", errors="replace"))


def server_version(timeout=2):
    """The adb server's protocol version, asked over its socket. This never starts a server and never talks to a device."""
    try:
        with socket.create_connection((HOST, PORT), timeout=timeout) as connection:
            connection.settimeout(timeout)
            connection.sendall(b"000chost:version")
            reader = connection.makefile("rb")
            if reader.read(4) != b"OKAY":
                raise ValueError()
            size = int(reader.read(4), 16)
            payload = reader.read(size)
            if len(payload) != size:
                raise ValueError()
            return int(payload, 16)
    except ConnectionRefusedError:
        raise ValueError(NO_SERVER) from None
    except (OSError, ValueError):
        raise ValueError("adbサーバーの版を読めませんでした。別のプログラムがポート5037を使っていないか確認してください。") from None


def check_server(adb_path):
    """Refuse unless an adb server is running and has the version of the SDK's adb. Returns what to show about adb."""
    code, out, _ = adb(adb_path, ["version"], 10)
    client = CLIENT_VERSION.search(out)
    if code or client is None:
        raise ValueError("adbの版を読めませんでした。SDKのadbを確認してください。")
    server = server_version()
    if server != int(client.group(1)):
        raise ValueError(f"動いているadbサーバー（版{server}）とSDKのadb（版{client.group(1)}）の版が違います。"
                         "このまま実行すると、adbが動いているサーバーを止めて入れ替えてしまい、Android Studioなど他のものが"
                         "切れるため、実行しませんでした。サーバーを自分で止めるか、同じ版のadbにそろえてから実行してください。")
    build = BUILD_VERSION.search(out)
    return {"path": str(adb_path), "protocol_version": server, "version": build.group(1) if build else None}


def connected_devices(adb_path):
    """The devices adb lists, from `adb devices -l`. This never starts an emulator or connects to anything."""
    code, out, _ = adb(adb_path, ["devices", "-l"], 15)
    lines = out.splitlines()
    heads = [number for number, line in enumerate(lines) if line.strip() == DEVICE_LIST_HEADER]
    if code or not heads:
        raise ValueError("adbの端末一覧を読めませんでした。adbの状態を確認してください。")
    found = []
    for line in lines[heads[0] + 1:]:
        words = line.split()
        if len(words) < 2 or not valid_serial(words[0]):
            continue
        state = "no permissions" if words[1:3] == ["no", "permissions"] else clean_text(words[1], 40)
        options = {key: clean_text(value, 60) for key, value in OPTIONS.findall(" ".join(words[2:]))}
        kind = kind_of(words[0])
        found.append({"serial": words[0], "state": state, "kind": kind, "usable": state == "device",
                      "needs_allow_physical": kind == "physical", "model": options.get("model"),
                      "product": options.get("product"), "device": options.get("device")})
    return sorted(found, key=lambda item: (item["kind"], item["serial"]))


def list_devices():
    adb_path = find_adb()
    info = check_server(adb_path)
    devices = connected_devices(adb_path)
    notes = ["adbが見ている端末だけを出します。このコマンドはエミュレータを起動せず、adbサーバーも起動しません。"]
    if not devices:
        notes.append("adbが見ている端末がありません。エミュレータを自分で起動するか、実機をUSBでつないでデバッグを許可してください。")
    if any(item["state"] != "device" for item in devices):
        notes.append("状態が `device` でない端末は撮れません（offlineは起動中か切断、unauthorizedは端末側でデバッグの許可が必要）。")
    if any(item["needs_allow_physical"] for item in devices):
        notes.append("実機は `shot` に --allow-physical を付けたときだけ撮ります。画面に通知や個人情報が写ることがあるためです。")
    return {"devices": devices, "count": len(devices), "adb": info, "notes": notes}


def read_property(adb_path, serial, name):
    code, out, _ = adb(adb_path, ["-s", serial, "shell", "getprop", name], 15)
    if code:
        raise ValueError("端末の状態を読めませんでした。端末がつながっているか確認してください。")
    return out.strip()


def app_running(adb_path, serial, package):
    """Whether the app has a process on the device, from `pidof`. The app is not started."""
    code, out, _ = adb(adb_path, ["-s", serial, "shell", "pidof", package], 15)
    if PIDS.fullmatch(out.strip()) is not None:
        return True
    if code in (0, 1) and not out.strip():
        return False
    raise ValueError("アプリが起動しているかを確かめられませんでした（この端末では pidof が使えないのかもしれません）。")


def grab(adb_path, serial, folder):
    """Take one PNG into `folder`: created when missing, and removed again when nothing ends up in it."""
    part = None
    created = not folder.exists()
    try:
        folder.mkdir(exist_ok=True)
        part = folder / f".shot-{hashlib.sha256(serial.encode()).hexdigest()[:8]}.part"
        part.unlink(missing_ok=True)
        try:
            handle = open(part, "xb")  # Never `w`: a link planted at this name must not be followed into another file.
        except OSError:
            raise ValueError("一時ファイルを新しく作れませんでした（同じ名前のファイルがあるか、書き込めません）。出力先を確認してください。") from None
        with handle:
            code, _, error = adb(adb_path, ["-s", serial, "exec-out", "screencap", "-p"], 30, stdout_file=handle)
        size = part.stat().st_size if part.is_file() else 0
        if code or not size:
            raise ValueError("画面を撮れませんでした。端末が起動していて、画面が表示されているか確認してください。"
                             + (f"（adb: {clean_text(error)}）" if error.strip() else ""))
        if size > FILE_LIMIT:
            raise ValueError("画像が大きすぎます。")
        data = part.read_bytes()
        try:
            width, height, color, alpha = inspect_png(data)
        except ValueError:
            raise ValueError("撮れたファイルがPNGとして読めませんでした。"
                             + (f"（adb: {clean_text(error)}）" if error.strip() else "")) from None
        name = next_name(folder)
        target = folder / name
        if target.exists():
            raise ValueError("同じ名前のファイルが同時にできたため、上書きせずに中止しました。もう一度実行してください。")
        part.rename(target)
        part = None
        return {"name": name, "path": str(target), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                "width": width, "height": height, "color_type": color, "alpha": alpha}
    finally:
        if part is not None:
            part.unlink(missing_ok=True)
        if created and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


def refuse_ios_options(clean_status_bar, relaunch, locale, require_system_language=False, open_url=None, open_wait=None):
    """The options of the simulator command that Android does not take. Refused before anything is called."""
    given = [name for name, value in (("--clean-status-bar", clean_status_bar), ("--relaunch", relaunch), ("--locale", locale),
                                      ("--require-system-language", require_system_language), ("--open-url", open_url),
                                      ("--open-wait", open_wait is not None)) if value]
    if not given:
        return
    hint = ""
    if "--relaunch" in given:
        hint += " --relaunch はiOSシミュレータの再起動のための指定です。Androidで言語を変えるときは --recreate を使います。"
    if "--locale" in given:
        hint += " 地域は、--language に en-GB のように地域まで含めた言語タグで渡します。"
    raise ValueError("、".join(given) + " は、Androidでは使えません。Androidで使えるのは、--language（"
                     f"{LANGUAGES_MAX}個まで）・--recreate・--wait だけで、ステータスバーは変えません。" + hint)


def check_language_options(language, recreate, wait, app):
    """The values of --language (once or several times), --recreate and --wait, before anything else. None when no language
    was asked for, otherwise the plan: the app, the languages in their canonical spelling and in the order given (`items`), and
    the seconds to wait after each is set."""
    if language is None or (isinstance(language, (list, tuple)) and not language):
        if recreate or wait is not None:
            raise ValueError("--recreate・--wait は、--language と一緒に指定してください。")
        return None
    if app is None or not recreate:
        raise ValueError("--language は、--app（言語を変えるアプリ）と --recreate（画面が作り直されてよい）の両方と一緒に指定してください。"
                         "Androidではアプリを再起動せず、端末に残るアプリ別言語の設定を変えて画面を作り直させます。撮影後に元の値へ戻しますが、"
                         "変えること自体を明示したときだけ行います。")
    asked = [language] if isinstance(language, str) else language
    if not isinstance(asked, (list, tuple)):
        raise ValueError("--language は、ja・en-US・zh-Hans のような言語の形で指定してください。")
    if any(isinstance(entry, str) and "=" in entry for entry in asked):
        raise ValueError("Androidでは、--language に「言語=地域」の形は使えません。地域まで含めた en-GB のような言語タグを指定してください。")
    tags = [canonical_language(entry) for entry in asked]
    if None in tags:
        raise ValueError("--language は、ja・en-US・zh-Hans のような言語の形で指定してください。")
    if len(tags) > LANGUAGES_MAX:
        raise ValueError(f"--language は、1回に{LANGUAGES_MAX}個までです。言語ごとに設定を変えて待つので、分けて実行してください。")
    repeated = sorted({tag for tag in tags if tags.count(tag) > 1})
    if repeated:
        raise ValueError("--language に同じ言語が重複しています（大文字小文字の違いは同じ言語として数えます）: " + "、".join(repeated))
    seconds = WAIT_DEFAULT if wait is None else wait
    if isinstance(seconds, bool) or not isinstance(seconds, int) or not 0 <= seconds <= WAIT_MAX:
        raise ValueError(f"--wait は、0〜{WAIT_MAX}秒の整数で指定してください。")
    return {"app": app, "items": [{"language": tag} for tag in tags], "wait": seconds}


def read_app_locales(adb_path, serial, package):
    """The languages the device holds for the app: empty when the app follows the device's language. The exit code is not
    trusted: for a package the device does not have, `cmd locale` says so in its output and still exits 0."""
    code, out, _ = adb(adb_path, ["-s", serial, "shell", "cmd", "locale", "get-app-locales", package], 15)
    text = out.strip()
    if text.startswith(UNKNOWN_PACKAGE):
        raise ValueError("そのアプリは、この端末にインストールされていません。パッケージ名を確認してください。")
    match = APP_LOCALES.fullmatch(text)
    tags = None
    if not code and match is not None and match.group(1) == package:
        tags = match.group(2).split(",") if match.group(2) else []
    if tags is None or len(tags) > LOCALE_TAGS_MAX or (tags and not valid_locale_list(",".join(tags))):
        raise ValueError("アプリの言語の設定を読めませんでした（この端末の `cmd locale` が想定と違うのかもしれません）。")
    return tags


def write_app_locales(adb_path, serial, package, tags):
    """Set the languages the device holds for the app; an empty list clears them. What the device then holds is only known by
    reading it back: the call says nothing when it works."""
    args = ["-s", serial, "shell", "cmd", "locale", "set-app-locales", package]
    if tags:
        args += ["--locales", ",".join(tags)]
    code, out, _ = adb(adb_path, args, 15)
    if code or out.strip().startswith(UNKNOWN_PACKAGE):
        raise ValueError("アプリの言語を設定できませんでした。")


def same_locales(left, right):
    return [item.lower() for item in left] == [item.lower() for item in right]


def show_locales(tags):
    return "、".join(tags) if tags else "なし（端末の言語に従う）"


def quoted(text):
    return text if re.fullmatch(r"[A-Za-z0-9_@%+=:,./-]+", text) else "'" + text.replace("'", "'\\''") + "'"


def restore_command(adb_path, serial, package, tags):
    """The command that puts the app's languages back by hand."""
    words = [quoted(str(adb_path)), "-s", serial, "shell", "cmd", "locale", "set-app-locales", package]
    return " ".join(words + (["--locales", ",".join(tags)] if tags else []))


def terminate(number, frame):
    raise SystemExit(128 + number)


def catch_signals():
    """Make a terminate or hang-up signal unwind like an interrupt, so the language is put back when the command is stopped.
    The earlier handlers are returned; nothing is changed away from the main thread, where handlers cannot be set."""
    saved = {}
    for number in (signal.SIGTERM, signal.SIGHUP):
        try:
            saved[number] = signal.signal(number, terminate)
        except ValueError:
            pass
    return saved


def release_signals(saved):
    for number, handler in saved.items():
        if handler is not None:
            signal.signal(number, handler)


def put_back(adb_path, serial, package, original, state):
    """Put the app's languages back to what they were and read them again to be sure. Says how to do it by hand when that fails."""
    if not state["changed"]:
        return
    try:
        write_app_locales(adb_path, serial, package, original)
        state["restored"] = same_locales(read_app_locales(adb_path, serial, package), original)
    except ValueError:
        state["restored"] = False
    if not state["restored"]:
        state["restore_command"] = restore_command(adb_path, serial, package, original)


def take_languages(adb_path, serial, folder, plan, original, taken):
    """One picture of the app in each language asked for. Each language is set, read back, waited on and shot in turn, and the
    app's languages are put back to `original` once at the end, whether it worked or not (an interrupt and a terminate signal
    included). One language goes into `folder` itself; several go into a folder each under it. What is taken is added to `taken`
    as it goes and is never deleted, so a failure part way still says what was kept. The way to put the languages back by hand
    is printed before anything is changed, for a stop that cannot be caught. A failure says in the same message what could not
    be put back and how to."""
    package, items = plan["app"], plan["items"]
    many = len(items) > 1
    command = restore_command(adb_path, serial, package, original)
    state = {"changed": False, "restored": None, "applied": {}}
    saved = catch_signals()
    made = many and not folder.exists()
    try:
        try:
            if many:
                try:
                    folder.mkdir(exist_ok=True)
                except OSError:
                    raise ValueError("出力先のフォルダを作れませんでした。書き込めるか確認してください。") from None
            print(f"[device-capture] アプリ「{package}」の言語を一時的に変えます。変える前の値: {show_locales(original)}。"
                  f"途中で強制終了したときは、次で元に戻せます: {command}", file=sys.stderr, flush=True)
            for item in items:
                language = item["language"]
                try:
                    state["changed"] = True  # From here a restore is owed: the language may be set even when the call then fails.
                    write_app_locales(adb_path, serial, package, [language])
                    applied = read_app_locales(adb_path, serial, package)
                    if not same_locales(applied, [language]):
                        raise ValueError(f"アプリの言語を「{language}」に設定しましたが、読み戻すと「{show_locales(applied)}」でした。"
                                         "端末が設定を受け付けなかったため、撮らずに中止しました。")
                    time.sleep(plan["wait"])
                    if not app_running(adb_path, serial, package):
                        raise ValueError("言語を変えた後、アプリが起動した状態ではなくなりました（落ちた可能性があります）。")
                    file = grab(adb_path, serial, folder / language if many else folder)
                except ValueError as error:
                    if many:
                        raise ValueError(f"言語「{language}」の撮影で止まりました。{error}") from None
                    raise
                state["applied"][language] = applied
                taken.append({"language": language, **file} if many else file)
        except BaseException as error:
            put_back(adb_path, serial, package, original, state)
            kept = "、".join(file["path"] for file in taken)
            if taken and not isinstance(error, ValueError):
                print(f"[device-capture] 中断しました。ここまでに撮れた画像は、削除せずに残してあります: {kept}", file=sys.stderr, flush=True)
            if isinstance(error, ValueError):
                notes = []
                if taken:
                    notes.append(f"ここまでに撮れた画像は、削除せずに残してあります: {kept}。")
                if state.get("restore_command"):
                    notes.append("さらに、アプリの言語を元に戻せませんでした。次を実行して戻してください: " + state["restore_command"])
                if notes:
                    raise ValueError(f"{error} " + " ".join(notes)) from None
            raise
        put_back(adb_path, serial, package, original, state)
        return state
    finally:
        release_signals(saved)
        if made and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


def language_notes(plan, original, state):
    """What the person has to know about a language shot: what was changed on the device, what was put back, what was not checked."""
    languages = [item["language"] for item in plan["items"]]
    names = "、".join(f"「{language}」" for language in languages)
    recreated = ("設定を変えると画面（Activity）が作り直されます。作り直した後に今の画面が残るかどうかはアプリによるため、"
                 "撮った画像で確かめてください。")
    if len(languages) == 1:
        notes = [f"アプリの言語を「{languages[0]}」にしてから撮りました。端末に残るアプリ別言語の設定を一時的に変えたもので、アプリは再起動していません。"
                 + recreated]
        if state["restored"]:
            notes.append(f"撮影後、アプリの言語を元の値（{show_locales(original)}）に戻して、読み戻して確かめました。"
                         "このとき画面がもう一度作り直されます。")
        if same_locales(original, languages):
            notes.append("このアプリは、撮る前からその言語に設定されていました。")
    else:
        notes = [f"アプリの言語を{names}の順に、1つずつ設定して撮りました。端末に残るアプリ別言語の設定を一時的に変えたもので、アプリは再起動していません。"
                 "設定を変えるたびに画面（Activity）が作り直されます。作り直した後に今の画面が残るかどうかはアプリによるため、"
                 "撮った画像で確かめてください。画像は、言語ごとのフォルダに入れました。"]
        if state["restored"]:
            notes.append(f"全部撮り終えた後、アプリの言語を元の値（{show_locales(original)}）に1回だけ戻して、読み戻して確かめました。"
                         "このとき画面がもう一度作り直されます。")
        already = [language for language in languages if same_locales(original, [language])]
        if already:
            notes.append("、".join(f"「{language}」" for language in already) + " は、撮る前からその言語に設定されていました。")
    if not state["restored"]:
        notes.append("アプリの言語を元に戻せませんでした。次を実行して戻してください: " + state["restore_command"])
    notes.append("アプリがその言語を持っているかは確認していません。持っていない言語を指定しても端末は何も言わず、アプリの既定の言語のまま表示されます。"
                 "撮った画像で確かめてください。")
    notes.append("端末全体の言語は変えていません。キーボードや権限のダイアログなど、アプリの外の表示は端末の言語のままです。"
                 "ステータスバー（時刻・電波・電池）や通知も、変えていないので写ったままです。")
    return notes


def identical_notes(files):
    """A note when pictures of different languages are the same file, byte for byte. A language the app does not have is shown
    in its default one, so such a pair is the way to notice it; a pair that differs proves nothing, because the clock in the
    status bar changes the file."""
    identical = identical_languages(files) if len(files) > 1 else []
    if not identical:
        return [], []
    return identical, ["言語が違うのに、同じ画像になったものがあります: "
                       + " / ".join("、".join(f"「{language}」" for language in group) for group in identical)
                       + "。アプリがその言語を持っていないと、端末は何も言わずアプリの既定の言語で表示するため、同じ画像になります。"
                       "文字のない画面を撮ったときも、同じ画像になることがあります。"]


def form_notes(files, sizes):
    """What Google Play would refuse in the files. A problem every picture has is said once; one that only some pictures have
    names their languages."""
    found = {}
    for file, size in zip(files, sizes):
        for problem in size["form"]["problems"]:
            found.setdefault(problem, []).append(file.get("language"))
    return [("「" + "」「".join(languages) + "」の画像: " if len(files) > 1 and len(languages) < len(files) else "") + problem
            for problem, languages in found.items()]


def no_alpha_notes(files, asked):
    """What the person has to know about the copies without the alpha channel (--drop-alpha), or how to ask for them when a
    picture has an alpha channel and they were not asked for."""
    many = len(files) > 1
    if not asked:
        if any(file["alpha"] for file in files):
            return ["--drop-alpha を付けると、全画素が不透明な画像に限って、Google Playが受け付ける24ビットPNGの別ファイル（01-no-alpha.png の形の名前）を"
                    "同じフォルダに作ります。元の画像は変えません。"]
        return []
    made = [file for file in files if file["no_alpha"]["state"] == "made"]
    others = [file for file in files if file["no_alpha"]["state"] != "made"]
    notes = []
    if made:
        paths = "、".join((f"「{file['language']}」{file['no_alpha']['path']}" if many else file["no_alpha"]["path"]) for file in made)
        notes.append(f"アルファチャンネルを外した別ファイルを作りました: {paths}。全画素が不透明だったので、背景の色は足していません。"
                     "作った後に読み戻して、寸法が同じこと・アルファなしの24ビットPNGであること・全画素の赤・緑・青が元の画像と同じことを確かめました。"
                     "元の画像は、そのまま残してあります。Google Playには、この別ファイルを使えます。")
    for file in others:
        label = f"「{file['language']}」の画像: " if many else ""
        if file["no_alpha"]["state"] == "not_needed":
            notes.append(label + file["no_alpha"]["reason"])
        else:
            notes.append(f"{label}アルファチャンネルを外した別ファイルは作りませんでした。{file['no_alpha']['reason']}"
                         "元の画像は、そのまま残してあります。")
    return notes


def content_notes(files, plan):
    """What the person has to know about pictures that look like a screen not drawn yet, or that could not be judged. Nothing
    is said about a picture that is `varied`: that check cannot tell a real screen from one that only looks like one."""
    many = len(files) > 1
    blank, unchecked = [], []
    for file in files:
        check, label = file["content_check"], (f"「{file['language']}」" if many else "")
        if check["state"] == "nearly_one_color":
            share = f"{check['dominant_share'] * 100:.2f}%"
            blank.append(f"{label}（{check['dominant_color']}が{share}）" if many else f"{check['dominant_color']}が全体の{share}")
        elif check["state"] == "unchecked":
            unchecked.append(f"{label}（{check['message']}）" if many else check["message"])
    notes = []
    if blank:
        threshold = f"同じ1色が全体の{NEARLY_ONE_COLOR * 100:g}%以上"
        found = (f"次の言語の画像が、ほぼ1色（{threshold}）でした: {'、'.join(blank)}。" if many
                 else f"撮れた画像は、ほぼ1色（{threshold}）でした（{blank[0]}）。")
        if plan is not None:
            each = "言語ごとに、" if many else ""
            advice = (f"{each}言語を変えてから撮るまでの待ちは{plan['wait']}秒でした。--wait を長くして撮り直すと、"
                      "画面が出てから撮れることがあります。")
        else:
            advice = "撮りたい画面が端末に出ているか確認してください。"
        notes.append(found + "画面の作り直し中や、画面が出る前の画像を撮った可能性があります。画像は消さずに残してあります。"
                     "本当にその色の画面なら、そのままで構いません。" + advice)
    if unchecked:
        head = ("判定できなかった画像があります: " + "、".join(unchecked) if many
                else "撮れた画像は、ほぼ1色かどうかを判定できませんでした。" + unchecked[0])
        notes.append(head + " 画像を見て、撮りたい画面になっているか確認してください。")
    return notes


def shot(serial, out, app, workspace, root, allow_physical=False, language=None, recreate=False, wait=None, drop_alpha=False):
    """The whole command for one shot, or for one shot per language. Nothing is changed on the device unless a language was asked
    for and every check before it passed, and nothing is written unless the checks pass. With `drop_alpha`, a copy without the
    alpha channel is written beside each picture once the device is done with (and its language put back): a file of its own,
    and only when every pixel is opaque."""
    if not valid_serial(serial):
        raise ValueError("--device は、`device-capture list --platform android` に出た端末のシリアルを指定してください。")
    if app is not None and not valid_package(app):
        raise ValueError("--app は、パッケージ名の形（com.example.app のように、ピリオドでつないだ英数字とアンダースコア）にしてください。")
    plan = check_language_options(language, recreate, wait, app)
    folder = check_out(out, workspace, root)
    languages = [item["language"] for item in plan["items"]] if plan is not None else []
    if len(languages) > 1:
        check_language_folders(folder, languages, workspace, root)
    adb_path = find_adb()
    info = check_server(adb_path)
    device = next((item for item in connected_devices(adb_path) if item["serial"] == serial), None)
    if device is None:
        raise ValueError("その端末はadbにつながっていません。このコマンドはエミュレータを起動せず、端末にもつながりません。"
                         "`device-capture list --platform android` で確認し、エミュレータを自分で起動してください。")
    if device["state"] != "device":
        raise ValueError(f"その端末の状態は「{device['state']}」で、撮れる状態ではありません。"
                         "起動が終わるのを待つか、実機は端末側でデバッグを許可してください。")
    if plan is not None and device["kind"] != "emulator":
        raise ValueError("言語を変えて撮れるのは、エミュレータだけです。実機のアプリ別言語は、--allow-physical を付けても変えません。"
                         "言語を変えずに撮るときは --language と --recreate を外してください。")
    if device["needs_allow_physical"] and not allow_physical:
        raise ValueError("その端末は実機（エミュレータではない端末）です。画面に通知や個人情報が写ることがあるため、"
                         "実機を撮るときだけ --allow-physical を付けてください。")
    if read_property(adb_path, serial, "sys.boot_completed") != "1":
        raise ValueError("その端末は、まだ起動が終わっていません。ホーム画面が出てから、もう一度実行してください。")
    level = read_property(adb_path, serial, "ro.build.version.sdk")
    api = int(level) if level.isdigit() else None
    if plan is not None and (api is None or api < LOCALE_API):
        raise ValueError("アプリ別の言語はAndroid 13（APIレベル33）以降の機能です。この端末のAPIレベルは"
                         + (f"{api}です。" if api is not None else "読めませんでした。") + "言語を変えずに撮るときは --language と --recreate を外してください。")
    notes = []
    if app is not None:
        if not app_running(adb_path, serial, app):
            raise ValueError("そのアプリは、この端末で起動していません。このコマンドはアプリを起動しません。"
                             "自分で起動し、撮る画面まで進めてから実行してください。")
    else:
        notes.append("--app がないため、アプリが起動しているかは確認していません。")
    if plan is None:
        files, state, original = [grab(adb_path, serial, folder)], None, None
    else:
        original, files = read_app_locales(adb_path, serial, app), []
        state = take_languages(adb_path, serial, folder, plan, original, files)
    for file in files:
        file["content_check"] = check_content(file["path"])
        if drop_alpha:
            file["no_alpha"] = no_alpha.copy_without_alpha(file["path"], file["sha256"])
            if file["no_alpha"]["state"] == "made":
                copy = file["no_alpha"]
                copy["form"] = play_sizes.describe_play_size(copy["width"], copy["height"], copy["color_type"], copy["alpha"], copy["bytes"])["form"]
    sizes = [play_sizes.describe_play_size(file["width"], file["height"], file["color_type"], file["alpha"], file["bytes"]) for file in files]
    size = sizes[0]
    if plan is None:
        notes.append("端末の設定や表示は変えていません。ステータスバー（時刻・電波・電池）や通知は、写ったままです。")
    else:
        notes.extend(language_notes(plan, original, state))
    identical, same_notes = identical_notes(files)
    notes.extend(same_notes)
    if len({(file["width"], file["height"]) for file in files}) > 1:
        notes.append("画像の寸法が言語ごとに違います。撮影の途中で端末の向きや画面を変えていないか確認してください。寸法の判定は、最初の画像のものです。")
    notes.extend(form_notes(files, sizes))
    notes.extend(no_alpha_notes(files, drop_alpha))
    notes.extend(content_notes(files, plan))
    if device["kind"] == "physical":
        notes.append("実機の画面を撮りました。通知やアカウント名など、個人情報が写っていないか、画像を開いて確かめてください。")
    notes.append("撮った画像は素材パックには入れていません。確認してから自分でパックへ入れてください。")
    single = len(files) == 1
    result = {"device": {**device, "api_level": api}, "app": app, **({"file": files[0]} if single else {"files": files}),
              "size": size, "adb": info, "notes": notes}
    if plan is not None:
        summary = {"original": original, "wait_seconds": plan["wait"], "restored": state["restored"]}
        if single:
            result["language"] = {"requested": languages[0], "applied": state["applied"][languages[0]], **summary}
        else:
            result["languages"] = {"items": [{"requested": language, "applied": state["applied"][language]} for language in languages], **summary}
            if identical:
                result["languages"]["identical"] = identical
            blank = [file["language"] for file in files if file["content_check"]["state"] == "nearly_one_color"]
            if blank:
                result["languages"]["nearly_one_color"] = blank
        if state.get("restore_command"):
            result["language" if single else "languages"]["restore_command"] = state["restore_command"]
    return result
