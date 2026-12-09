"""Take a screenshot from an iOS Simulator that is already running, into a folder the person names.

Stage 1 lists the running simulators and takes one PNG. Stage 2 adds --language: with --relaunch the app, which must be
running already, is restarted in that language, the PNG is taken, and the app is started again without the language.
Nothing here installs, deletes, erases or boots anything. A simulator or an app that is not running is reported and left
alone, and the app is restarted only when --relaunch is given.

Every call to the system is `xcrun simctl <subcommand> ...` with a fixed program path and an argument list, never a
shell. A call runs only when it has exactly one of the shapes in `allowed_shape` (a flag or a trailing argument that is not
listed there is refused), every value that came from outside (a device ID, an app ID, a language) is checked against a
pattern first, and every call has a timeout. What a shot can change on the device, the status bar and the running app,
is put back in a `finally`; when that fails the result says how to put it back by hand.

The pictures go only to the folder given with --out, which is outside the StoreGate workspace and repository and is not
a store pack (07_submission, 02_images). Nothing is saved in StoreGate: the result names paths, sizes and hashes, and
nothing is stored or sent."""
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

from assets import inspect_png
import screenshot_sizes

XCRUN = "/usr/bin/xcrun"
# The simctl subcommands this module may call, each only in the shapes of `allowed_shape`. None of them boots, installs,
# erases or deletes anything; `launch` restarts an app that is already running, and only on request.
ALLOWED = ("list", "io", "status_bar", "spawn", "launch", "get_app_container")
UDID = re.compile(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}")
APP_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,154}")
# A language tag: language, then an optional script (Hans) and an optional region (JP, 419). Nothing else is accepted.
LANGUAGE = re.compile(r"([A-Za-z]{2,3})(?:-([A-Za-z]{4}))?(?:-([A-Za-z]{2}|[0-9]{3}))?")
LOCALE = re.compile(r"[a-z]{2,3}_[A-Z]{2}")
REGION_ONLY = re.compile(r"[a-z]{2,3}-[A-Z]{2}")
PACK_FOLDERS = ("07_submission", "02_images")
FILE_LIMIT = 64 * 1024 * 1024
MAX_SHOTS = 99
WAIT_DEFAULT = 3
WAIT_MAX = 120
LANGUAGE_LIST_LIMIT = 20
# What Apple's own Simulator shows in a store photo: the same fixed values on every device, set once and cleared.
TIDY = ["--time", "9:41", "--dataNetwork", "wifi", "--wifiMode", "active", "--wifiBars", "3", "--cellularMode", "active",
        "--cellularBars", "4", "--operatorName", "", "--batteryState", "charged", "--batteryLevel", "100"]
NO_XCODE = "Xcodeのコマンド（xcrun simctl）を実行できません。Xcodeを入れ、`xcode-select -p` が通る状態にしてください。"


def valid_udid(value):
    return isinstance(value, str) and UDID.fullmatch(value) is not None


def valid_app_id(value):
    return isinstance(value, str) and APP_ID.fullmatch(value) is not None


def canonical_language(value):
    """`ja-jp` -> `ja-JP`, `zh-hans` -> `zh-Hans`. None when the text is not a language tag of the accepted shape."""
    match = LANGUAGE.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return None
    base, script, region = match.groups()
    return "-".join([base.lower()] + ([script.capitalize()] if script else []) + ([region.upper()] if region else []))


def default_locale(language):
    """`ja-JP` -> `ja_JP`. Only a language that names a region and nothing else gives one; `ja` or `zh-Hans` do not."""
    return language.replace("-", "_") if REGION_ONLY.fullmatch(language) else None


def valid_language_argument(text):
    """The `(ja-JP)` form `-AppleLanguages` takes. Only the canonical spelling is passed on."""
    return (isinstance(text, str) and len(text) > 2 and text[0] == "(" and text[-1] == ")"
            and canonical_language(text[1:-1]) == text[1:-1])


def allowed_shape(args):
    """Whether `args` is exactly one of the calls this module makes. Anything else, such as a `--console` or `--stdout`
    flag, a command after `spawn`, or another container, is refused before it reaches the system."""
    sub, rest = (args[0], args[1:]) if args else (None, [])
    if sub == "list":
        return rest == ["-j", "devices"]
    if sub == "spawn":
        return len(rest) == 3 and valid_udid(rest[0]) and rest[1:] == ["launchctl", "list"]
    if sub == "get_app_container":
        return len(rest) == 2 and valid_udid(rest[0]) and valid_app_id(rest[1])
    if sub == "status_bar":
        return len(rest) >= 2 and valid_udid(rest[0]) and rest[1:] in (["list"], ["clear"], ["override", *TIDY])
    if sub == "io":
        return (len(rest) == 5 and valid_udid(rest[0]) and rest[1:4] == ["screenshot", "--type=png", "--mask=ignored"]
                and os.path.isabs(rest[4]) and rest[4].endswith(".part"))
    if sub == "launch":
        if len(rest) < 3 or rest[0] != "--terminate-running-process" or not valid_udid(rest[1]) or not valid_app_id(rest[2]):
            return False
        extra = rest[3:]
        if not extra:
            return True
        if extra[:1] != ["-AppleLanguages"] or len(extra) not in (2, 4) or not valid_language_argument(extra[1]):
            return False
        return len(extra) == 2 or (extra[2] == "-AppleLocale" and LOCALE.fullmatch(extra[3]) is not None)
    return False


def simctl(args, timeout):
    """(returncode, stdout, stderr) of one `xcrun simctl` call. Only a call of an allowed shape runs; nothing goes through a shell."""
    if (not args or args[0] not in ALLOWED or not all(isinstance(item, str) and "\0" not in item for item in args)
            or not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0 or not allowed_shape(args)):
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


def installed_bundle(udid, app):
    """The installed .app folder of the app, from the simulator. Read only: nothing is installed or changed."""
    code, out, _ = simctl(["get_app_container", udid, app], 15)
    line = out.strip()
    if code or not line or "\n" in line or "\0" in line:
        raise ValueError("アプリの場所を取得できませんでした。そのシミュレータにアプリが入っているか確認してください。")
    path = Path(line)
    if not path.is_absolute() or path.suffix != ".app" or not path.is_dir():
        raise ValueError("アプリの場所を取得できませんでした。そのシミュレータにアプリが入っているか確認してください。")
    return path


def app_languages(bundle):
    """The languages the app ships, from the `<language>.lproj` folders in its bundle (Base is not a language)."""
    return sorted({entry.name[:-len(".lproj")] for entry in Path(bundle).iterdir()
                   if entry.name.endswith(".lproj") and entry.name != "Base.lproj" and entry.is_dir()})


def match_language(language, available):
    """The folder that would serve `language`: the exact tag, then it without the region, then without the script.
    Case does not matter. None when the app has no folder for it."""
    folders = {name.lower(): name for name in available}
    parts = language.lower().split("-")
    for count in range(len(parts), 0, -1):
        found = folders.get("-".join(parts[:count]))
        if found is not None:
            return found
    return None


def check_app_language(udid, app, language):
    """Refuse a language the app does not ship, before anything is changed: the shot would silently be in another
    language. A folder is no promise that the strings in it are translated."""
    try:
        available = app_languages(installed_bundle(udid, app))
    except OSError:
        raise ValueError("アプリの言語フォルダを読めませんでした。") from None
    folder = match_language(language, available)
    if folder is None:
        shown = "、".join(available[:LANGUAGE_LIST_LIMIT]) + ("…" if len(available) > LANGUAGE_LIST_LIMIT else "")
        raise ValueError(f"そのアプリに言語「{language}」が入っていないため、撮りませんでした。"
                         f"アプリが持つ言語フォルダ: {shown or 'なし'}。別の言語を指定してください。")
    return {"folder": folder, "available": available[:LANGUAGE_LIST_LIMIT]}


def check_language_options(language, relaunch, locale, wait, app):
    """The values of --language, --relaunch, --locale and --wait, before anything else. None when no language was asked for."""
    if language is None:
        if relaunch or locale is not None or wait is not None:
            raise ValueError("--relaunch・--locale・--wait は、--language と一緒に指定してください。")
        return None
    if app is None or not relaunch:
        raise ValueError("--language は、--app（再起動するアプリ）と --relaunch（再起動してよい）の両方と一緒に指定してください。"
                         "言語を切り替えるにはアプリを終了して起動し直す必要があるため、明示したときだけ行います。")
    canonical = canonical_language(language)
    if canonical is None:
        raise ValueError("--language は、ja・en-US・zh-Hans のような言語の形で指定してください。")
    if locale is not None and (not isinstance(locale, str) or LOCALE.fullmatch(locale) is None):
        raise ValueError("--locale は、ja_JP のような形で指定してください。")
    seconds = WAIT_DEFAULT if wait is None else wait
    if isinstance(seconds, bool) or not isinstance(seconds, int) or not 0 <= seconds <= WAIT_MAX:
        raise ValueError(f"--wait は、0〜{WAIT_MAX}秒の整数で指定してください。")
    return {"app": app, "language": canonical, "locale": locale if locale is not None else default_locale(canonical),
            "locale_given": locale is not None, "wait": seconds}


def launch_app(udid, app, language=None, locale=None):
    """Restart the running app, with the language given or, without one, as the simulator itself would start it."""
    args = ["launch", "--terminate-running-process", udid, app]
    if language is not None:
        args += ["-AppleLanguages", f"({language})"]
        if locale is not None:
            args += ["-AppleLocale", locale]
    code, _, _ = simctl(args, 30)
    if code:
        raise ValueError("アプリを再起動できませんでした。")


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


def restore_app(udid, app, state):
    """Start the app again without a language when it was restarted with one. Says how to do it by hand when that fails."""
    if not state["changed"]:
        return
    try:
        launch_app(udid, app)
        state["restored"] = True
    except ValueError:
        state["restored"] = False
    if not state["restored"]:
        state["restore_command"] = f"xcrun simctl launch --terminate-running-process {udid} {app}"


def shoot(udid, folder, tidy, bar, plan=None, state=None):
    """Take one PNG into `folder`. `bar` and `state` are updated as the status bar and the app change, so the caller
    always knows what is owed."""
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
        if plan is not None:
            state["changed"] = True  # From here a restart is owed: the app may be stopped even when the launch then fails.
            launch_app(udid, plan["app"], plan["language"], plan["locale"])
            time.sleep(plan["wait"])
            if not app_running(udid, plan["app"]):
                raise ValueError("言語を指定して再起動したアプリが、起動した状態になっていません。")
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


def put_back(udid, bar, plan, state):
    """Undo what the shot changed on the device: the app first, then the status bar. Each is tried even if the other fails."""
    try:
        if plan is not None:
            restore_app(udid, plan["app"], state)
    finally:
        restore_status_bar(udid, bar)


def take(udid, out, tidy, plan=None):
    """Take one PNG into `out`; the status bar and the app are put back whether the shot worked or not. Returns the file,
    the status bar's story and the app's. A failure that also could not put something back says how to, in the same message."""
    bar = {"requested": tidy, "changed": False, "restored": None}
    state = {"changed": False, "restored": None}
    try:
        file = shoot(udid, Path(out), tidy, bar, plan, state)
    except BaseException as error:
        put_back(udid, bar, plan, state)
        owed = [command for command in (state.get("restore_command"), bar.get("restore_command")) if command]
        if isinstance(error, ValueError) and owed:
            raise ValueError(f"{error} さらに、元に戻せなかったものがあります。次を実行して戻してください: " + " ; ".join(owed)) from None
        raise
    put_back(udid, bar, plan, state)
    return file, bar, state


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


def shot(udid, out, app, tidy, workspace, root, language=None, relaunch=False, locale=None, wait=None):
    """The whole command for one shot. Nothing is changed unless the checks before it pass."""
    if not valid_udid(udid):
        raise ValueError("--device は、`device-capture list` に出た端末ID（UUID）を指定してください。")
    if app is not None and not valid_app_id(app):
        raise ValueError("--app は、バンドルIDの形（英数字・ピリオド・ハイフン・アンダースコア）にしてください。")
    plan = check_language_options(language, relaunch, locale, wait, app)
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
    shipped = check_app_language(device["udid"], app, plan["language"]) if plan is not None else None
    file, bar, state = take(device["udid"], folder, tidy, plan)
    if bar["changed"] and bar["restored"]:
        notes.append("ステータスバーを撮影のために整え、撮影後に元に戻しました。")
    if bar["changed"] and not bar["restored"]:
        notes.append("ステータスバーを元に戻せませんでした。次を実行して戻してください: " + bar["restore_command"])
    if plan is not None:
        notes.append(f"アプリを「{plan['language']}」で再起動してから撮りました。撮れたのは再起動直後の画面で、"
                     "再起動前に開いていた画面には戻りません。")
        if state["restored"]:
            notes.append("撮影後、アプリを言語の指定なしで再起動し直しました。言語は元に戻っています（画面は起動直後の状態です）。")
        else:
            notes.append("アプリを元の言語で再起動し直せませんでした。次を実行して戻してください: " + state["restore_command"])
        if plan["locale"] is None:
            notes.append("地域（--locale）を渡していないため、日付や数値の形式はシミュレータの設定のままです。")
        notes.append("シミュレータ本体の言語は変えていません。キーボードや権限のダイアログなど、システムの画面は元の言語のままです。")
    notes.append("撮った画像は素材パックには入れていません。確認してから自分でパックへ入れてください。")
    result = {"device": device, "app": app, "file": file, "size": describe_size(file["width"], file["height"], device["kind"]),
              "status_bar": bar, "notes": notes}
    if plan is not None:
        language_result = {"requested": plan["language"], "locale": plan["locale"], "matched_folder": shipped["folder"],
                           "app_languages": shipped["available"], "wait_seconds": plan["wait"], "relaunched": True,
                           "restored": state["restored"]}
        if state.get("restore_command"):
            language_result["restore_command"] = state["restore_command"]
        result["language"] = language_result
    return result
