"""Take a screenshot from an iOS Simulator that is already running, into a folder the person names.

Stage 1 of the device capture: list the running simulators and take one PNG. Nothing here installs, deletes, erases or
boots anything, and the app is never started: a simulator or an app that is not running is reported and left alone.

Every call to the system is `xcrun simctl <subcommand> ...` with a fixed program path and an argument list, never a
shell. The subcommand is on a short list, every value that came from outside (a device ID, an app ID) is checked against
a pattern first, and every call has a timeout. The one thing a shot can change on the device, the status bar, is put
back in a `finally`; when that fails the result says how to put it back by hand.

The pictures go only to the folder given with --out, which is outside the StoreGate workspace and repository and is not
a store pack (07_submission, 02_images). Nothing is saved in StoreGate: the result names paths, sizes and hashes, and
nothing is stored or sent."""
import hashlib
import json
import re
import subprocess
from pathlib import Path

from assets import inspect_png
import screenshot_sizes

XCRUN = "/usr/bin/xcrun"
# The simctl subcommands this module may call. A later stage adds the ones it needs; none here starts or erases a device.
ALLOWED = ("list", "io", "status_bar", "spawn")
UDID = re.compile(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}")
APP_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,154}")
PACK_FOLDERS = ("07_submission", "02_images")
FILE_LIMIT = 64 * 1024 * 1024
MAX_SHOTS = 99
# What Apple's own Simulator shows in a store photo: the same fixed values on every device, set once and cleared.
TIDY = ["--time", "9:41", "--dataNetwork", "wifi", "--wifiMode", "active", "--wifiBars", "3", "--cellularMode", "active",
        "--cellularBars", "4", "--operatorName", "", "--batteryState", "charged", "--batteryLevel", "100"]
NO_XCODE = "Xcodeのコマンド（xcrun simctl）を実行できません。Xcodeを入れ、`xcode-select -p` が通る状態にしてください。"


def valid_udid(value):
    return isinstance(value, str) and UDID.fullmatch(value) is not None


def valid_app_id(value):
    return isinstance(value, str) and APP_ID.fullmatch(value) is not None


def simctl(args, timeout):
    """(returncode, stdout, stderr) of one `xcrun simctl` call. Only a listed subcommand runs; nothing goes through a shell."""
    if (not args or args[0] not in ALLOWED or not all(isinstance(item, str) and "\0" not in item for item in args)
            or not isinstance(timeout, int) or timeout <= 0):
        raise ValueError("simctlの呼び出しが許可された形ではありません。")
    try:
        done = subprocess.run([XCRUN, "simctl", *args], capture_output=True, encoding="utf-8", errors="replace",
                              timeout=timeout, stdin=subprocess.DEVNULL, shell=False, check=False)
    except FileNotFoundError:
        raise ValueError(NO_XCODE) from None
    except subprocess.TimeoutExpired:
        raise ValueError(f"simctl {args[0]} が{timeout}秒で終わりませんでした。シミュレータの状態を確認してください。") from None
    except OSError:
        raise ValueError(NO_XCODE) from None
    return done.returncode, done.stdout or "", done.stderr or ""


def kind_of(identifier, name):
    """iphone, ipad or other, from the device type the simulator reports."""
    text = str(identifier or name or "").rsplit(".", 1)[-1].lower()
    return "iphone" if text.startswith("iphone") else "ipad" if text.startswith("ipad") else "other"


def booted_devices():
    """The simulators that are running now. This never starts one."""
    code, out, _ = simctl(["list", "-j", "devices"], 20)
    try:
        listed = json.loads(out)["devices"]
        if code or not isinstance(listed, dict):
            raise ValueError()
    except (ValueError, KeyError, TypeError):
        raise ValueError("simctlの一覧を読めませんでした。Xcodeの状態を確認してください。") from None
    found = []
    for runtime, items in listed.items():
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict) or item.get("state") != "Booted" or not valid_udid(item.get("udid")):
                continue
            name = str(item.get("name") or "")
            found.append({"udid": item["udid"], "name": "".join(ch for ch in name if ch.isprintable())[:100],
                          "runtime": str(runtime).rsplit(".", 1)[-1][:60],
                          "kind": kind_of(item.get("deviceTypeIdentifier"), name)})
    return sorted(found, key=lambda device: (device["name"], device["udid"]))


def list_devices():
    devices = booted_devices()
    notes = ["起動中のシミュレータだけを出します。このコマンドはシミュレータを起動しません。"]
    if not devices:
        notes.append("起動中のシミュレータがありません。Xcodeのシミュレータを自分で起動し、撮る画面まで進めてください。")
    return {"devices": devices, "count": len(devices), "notes": notes}


def app_running(udid, app):
    """Whether the app is running on the simulator, read from the simulator's own process list. It is not started."""
    code, out, _ = simctl(["spawn", udid, "launchctl", "list"], 15)
    if code:
        raise ValueError("起動中のアプリの一覧を読めませんでした。シミュレータの状態を確認してください。")
    # The simulator lists a running app as `UIKitApplication:<bundle ID>[...]`. Not checked against this Xcode yet.
    return f"UIKitApplication:{app}[" in out


def check_out(out, workspace, root):
    """The folder the pictures go to. It may already hold files; none is replaced."""
    path = Path(out).expanduser()
    if path.is_symlink():
        raise ValueError("出力先にリンクは指定できません。")
    resolved = path.resolve()
    for guarded in (Path(workspace).resolve(), Path(root).resolve()):
        if resolved == guarded or guarded in resolved.parents:
            raise ValueError("出力先は、StoreGateの作業領域とリポジトリの外のフォルダにしてください。")
    if any(part in PACK_FOLDERS for part in resolved.parts):
        raise ValueError("出力先は、素材パック（07_submission・02_images）の中には指定できません。"
                         "撮影した画像は、確認してから自分でパックへ入れてください。")
    if resolved.exists() and not resolved.is_dir():
        raise ValueError("出力先はフォルダにしてください。")
    if not resolved.exists() and not resolved.parent.is_dir():
        raise ValueError("出力先の親フォルダが見つかりません。")
    return resolved


def next_name(folder):
    for number in range(1, MAX_SHOTS + 1):
        if not (folder / f"{number:02d}.png").exists():
            return f"{number:02d}.png"
    raise ValueError(f"出力先に{MAX_SHOTS}枚あります。別のフォルダを指定してください。")


def status_bar_is_clear(text):
    """Whether `status_bar list` says nothing is overridden. Anything else is taken as someone's own overrides, which a
    clear afterwards would erase, so the tidy is not applied."""
    stripped = text.strip()
    return not stripped or re.fullmatch(r"(?i)(there are )?no (status bar )?overrides?( set| active| in effect)?\.?", stripped) is not None


def restore_status_bar(udid, bar):
    """Clear the tidy status bar when it was changed. Says how to do it by hand when that fails."""
    if not bar["changed"]:
        return
    try:
        code, _, _ = simctl(["status_bar", udid, "clear"], 15)
        bar["restored"] = code == 0
    except ValueError:
        bar["restored"] = False
    if not bar["restored"]:
        bar["restore_command"] = f"xcrun simctl status_bar {udid} clear"


def shoot(udid, folder, tidy, bar):
    """Take one PNG into `folder`. `bar` is updated as the status bar changes, so the caller always knows what is owed."""
    part = None
    created = not folder.exists()
    try:
        if tidy:
            code, listed, _ = simctl(["status_bar", udid, "list"], 15)
            if code:
                raise ValueError("ステータスバーの状態を読めなかったので、変更せずに中止しました。")
            if not status_bar_is_clear(listed):
                raise ValueError("このシミュレータにはステータスバーの上書きが残っています。消すと元に戻せないため、"
                                 "変更せずに中止しました。`--clean-status-bar` なしで撮るか、自分で消してから実行してください。")
            bar["changed"] = True  # From here a clear is owed, even when the override call itself fails part way.
            code, _, _ = simctl(["status_bar", udid, "override", *TIDY], 15)
            if code:
                raise ValueError("ステータスバーを整えられませんでした。")
        folder.mkdir(exist_ok=True)
        part = folder / f".shot-{udid[:8]}.part"
        part.unlink(missing_ok=True)
        code, _, _ = simctl(["io", udid, "screenshot", "--type=png", "--mask=ignored", str(part)], 30)
        if code or not part.is_file():
            raise ValueError("画面を撮れませんでした。シミュレータが起動していて、画面が表示されているか確認してください。")
        if part.stat().st_size > FILE_LIMIT:
            raise ValueError("画像が大きすぎます。")
        data = part.read_bytes()
        try:
            width, height, _, alpha = inspect_png(data)
        except ValueError:
            raise ValueError("撮れたファイルがPNGとして読めませんでした。") from None
        name = next_name(folder)
        target = folder / name
        if target.exists():
            raise ValueError("同じ名前のファイルが同時にできたため、上書きせずに中止しました。もう一度実行してください。")
        part.rename(target)
        part = None
        return {"name": name, "path": str(target), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                "width": width, "height": height, "alpha": alpha}
    finally:
        if part is not None:
            part.unlink(missing_ok=True)
        if created and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


def take(udid, out, tidy):
    """Take one PNG into `out`; the status bar is put back whether the shot worked or not. Returns the file and the
    status bar's story. A failure that also could not put the bar back says how to, in the same message."""
    bar = {"requested": tidy, "changed": False, "restored": None}
    try:
        file = shoot(udid, Path(out), tidy, bar)
    except BaseException as error:
        restore_status_bar(udid, bar)
        if isinstance(error, ValueError) and bar.get("restore_command"):
            raise ValueError(f"{error} さらに、ステータスバーを元に戻せませんでした。次を実行して戻してください: "
                             f"{bar['restore_command']}") from None
        raise
    restore_status_bar(udid, bar)
    return file, bar


def describe_size(width, height, kind):
    """Which Apple device size this pixel size can be treated as, from the sizes read from Apple's page."""
    classes, problem = screenshot_sizes.size_classes()
    if problem:
        return {"state": "unverified", "message": problem, "classes": []}
    wanted = kind if kind in ("iphone", "ipad") else None
    matches = screenshot_sizes.classify(width, height, wanted, classes)
    if not matches:
        return {"state": "not_listed", "classes": [],
                "message": f"{width}×{height} は、Appleの公式ページに載っている画面サイズにありません。"
                           "推測で当てはめません。別の機種のシミュレータで撮り直すか、公式ページの寸法を確認してください。"}
    first = matches[0]
    return {"state": "stale" if first["stale"] else "listed",
            "classes": [{"id": item["id"], "title": item["title"]} for item in matches],
            "message": f"{width}×{height} は「{first['title']}」として扱えます。"
                       + ("（確認から日数がたっています。公式ページで再確認してください）" if first["stale"] else "")}


def shot(udid, out, app, tidy, workspace, root):
    """The whole command for one shot. Nothing is changed unless the checks before it pass."""
    if not valid_udid(udid):
        raise ValueError("--device は、`device-capture list` に出た端末ID（UUID）を指定してください。")
    if app is not None and not valid_app_id(app):
        raise ValueError("--app は、バンドルIDの形（英数字・ピリオド・ハイフン・アンダースコア）にしてください。")
    folder = check_out(out, workspace, root)
    device = next((item for item in booted_devices() if item["udid"].lower() == udid.lower()), None)
    if device is None:
        raise ValueError("その端末は起動中のシミュレータにありません。このコマンドは起動しません。"
                         "`device-capture list` で確認し、シミュレータを自分で起動してください。")
    notes = []
    if app is not None:
        if not app_running(device["udid"], app):
            raise ValueError("そのアプリは、このシミュレータで起動していません。このコマンドはアプリを起動しません。"
                             "自分で起動し、撮る画面まで進めてから実行してください。")
    else:
        notes.append("--app がないため、アプリが起動しているかは確認していません。")
    file, bar = take(device["udid"], folder, tidy)
    if bar["changed"] and bar["restored"]:
        notes.append("ステータスバーを撮影のために整え、撮影後に元に戻しました。")
    if bar["changed"] and not bar["restored"]:
        notes.append("ステータスバーを元に戻せませんでした。次を実行して戻してください: " + bar["restore_command"])
    notes.append("撮った画像は素材パックには入れていません。確認してから自分でパックへ入れてください。")
    return {"device": device, "app": app, "file": file, "size": describe_size(file["width"], file["height"], device["kind"]),
            "status_bar": bar, "notes": notes}
