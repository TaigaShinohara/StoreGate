"""Take a screenshot from an Android emulator or phone that adb already sees, into a folder the person names (stage A1).

This is the Android side of device-capture. Stage A1 lists the connected devices and takes one PNG. It changes nothing on the
device: no language, no status bar, no setting. Nothing here boots an emulator, starts or stops an app, installs, uninstalls,
pushes, pulls, reboots or erases anything, and it never starts, stops or replaces the adb server: a server that is not running
is reported and left alone, and so is one whose version differs from the SDK's adb (an adb client replaces such a server, which
would take it from Android Studio and every other tool using it).

Every call is the SDK's own `adb` at a path found in the SDK folders (never in PATH), with an argument list, a timeout, an
environment built from scratch and no shell. A call runs only when it has exactly one of the shapes in `allowed_shape`, and a
device serial or a package name is checked against a pattern first. `-s <serial>` is always given, because adb refuses to guess
among several devices. A phone (a serial that is not `emulator-<port>`) is used only when the person says so with
--allow-physical.

The pictures go only to the folder given with --out, which is outside the StoreGate workspace and repository and is not a store
pack. A file is never replaced. Nothing is saved in StoreGate: the result names paths, sizes and hashes, and nothing is stored
or sent."""
import hashlib
import os
import re
import socket
import stat
import subprocess
from pathlib import Path

from assets import inspect_png
from device_capture import FILE_LIMIT, check_out, next_name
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
    return len(rest) == 3 and rest[:2] == ["shell", "pidof"] and valid_package(rest[2])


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


def refuse_ios_options(clean_status_bar, language, relaunch, locale, wait, require_system_language=False,
                       open_url=None, open_wait=None):
    """The options of the simulator command that Android does not take yet. Refused before anything is called."""
    given = [name for name, value in (("--clean-status-bar", clean_status_bar), ("--language", language),
                                      ("--relaunch", relaunch), ("--locale", locale), ("--wait", wait),
                                      ("--require-system-language", require_system_language),
                                      ("--open-url", open_url), ("--open-wait", open_wait is not None)) if value]
    if given:
        raise ValueError("、".join(given) + " は、Androidではまだ使えません。Androidでは今のところ、端末の画面を1枚撮るだけで、"
                         "言語やステータスバーは変えません。")


def shot(serial, out, app, workspace, root, allow_physical=False):
    """The whole command for one shot. Nothing is changed on the device, and nothing is written unless the checks pass."""
    if not valid_serial(serial):
        raise ValueError("--device は、`device-capture list --platform android` に出た端末のシリアルを指定してください。")
    if app is not None and not valid_package(app):
        raise ValueError("--app は、パッケージ名の形（com.example.app のように、ピリオドでつないだ英数字とアンダースコア）にしてください。")
    folder = check_out(out, workspace, root)
    adb_path = find_adb()
    info = check_server(adb_path)
    device = next((item for item in connected_devices(adb_path) if item["serial"] == serial), None)
    if device is None:
        raise ValueError("その端末はadbにつながっていません。このコマンドはエミュレータを起動せず、端末にもつながりません。"
                         "`device-capture list --platform android` で確認し、エミュレータを自分で起動してください。")
    if device["state"] != "device":
        raise ValueError(f"その端末の状態は「{device['state']}」で、撮れる状態ではありません。"
                         "起動が終わるのを待つか、実機は端末側でデバッグを許可してください。")
    if device["needs_allow_physical"] and not allow_physical:
        raise ValueError("その端末は実機（エミュレータではない端末）です。画面に通知や個人情報が写ることがあるため、"
                         "実機を撮るときだけ --allow-physical を付けてください。")
    if read_property(adb_path, serial, "sys.boot_completed") != "1":
        raise ValueError("その端末は、まだ起動が終わっていません。ホーム画面が出てから、もう一度実行してください。")
    level = read_property(adb_path, serial, "ro.build.version.sdk")
    notes = []
    if app is not None:
        if not app_running(adb_path, serial, app):
            raise ValueError("そのアプリは、この端末で起動していません。このコマンドはアプリを起動しません。"
                             "自分で起動し、撮る画面まで進めてから実行してください。")
    else:
        notes.append("--app がないため、アプリが起動しているかは確認していません。")
    file = grab(adb_path, serial, folder)
    size = play_sizes.describe_play_size(file["width"], file["height"], file["color_type"], file["alpha"], file["bytes"])
    notes.append("端末の設定や表示は変えていません。ステータスバー（時刻・電波・電池）や通知は、写ったままです。")
    notes.extend(size["form"]["problems"])
    if device["kind"] == "physical":
        notes.append("実機の画面を撮りました。通知やアカウント名など、個人情報が写っていないか、画像を開いて確かめてください。")
    notes.append("撮った画像は素材パックには入れていません。確認してから自分でパックへ入れてください。")
    return {"device": {**device, "api_level": int(level) if level.isdigit() else None}, "app": app, "file": file,
            "size": size, "adb": info, "notes": notes}
