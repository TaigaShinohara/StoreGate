"""Check the optional App Store header, search result and universal images in a release pack against Apple's page.

The values are the ones read from Apple's page (data/store-creative-assets.json). Only what the file itself states is
checked: extension, pixel size, aspect ratio and, for PNG, whether it has an alpha channel. None of the three images is
required, so an image that is not there is never reported. Where the artwork sits relative to the safe area is not
judged: it depends on what the image shows, so it is shown as a reminder for a person to check. Nothing is saved and
nothing is sent."""
import json
from datetime import datetime, timezone
from pathlib import Path

from assets import inspect_png

DATA = Path(__file__).resolve().parent.parent / "data" / "store-creative-assets.json"
FOLDER = Path("02_images") / "creative"
STALE_DAYS = 180
# A guard against reading something enormous into memory. It is not a store rule.
READ_LIMIT = 64 * 1024 * 1024
UNREADABLE = "ヘッダー・検索アートの規格の資料を読み込めません。規格は未確認です。公式ページで確認してください。"
MANUAL = ["ヘッダー・検索アートは任意です。置かれていないことは問題として扱いません。",
          "画像の見た目（文字やロゴが安全領域の内側にあるか、端末で切れないか）は、この検査では見ていません。目で確認してください。",
          "端末ごとにどこが切れるかは、Appleが公開していないため、この検査では扱いません。"]
SOF = set(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}


def specs(today=None, path=DATA):
    """(verified entries keyed by placement, stale, problem). An entry that is not verified is left out."""
    today = today or datetime.now(timezone.utc).date()
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))["creative_assets"]
        if not isinstance(raw, list):
            raise ValueError()
    except (OSError, ValueError, KeyError, TypeError):
        return {}, False, UNREADABLE
    result, stale = {}, False
    for entry in raw:
        try:
            if not isinstance(entry, dict) or entry.get("status") != "verified":
                continue
            seen = datetime.strptime(entry["verified_on"], "%Y-%m-%d").date()
            exact = entry.get("exact_size")
            low, high = entry.get("min_size"), entry.get("max_size")
            sizes = [exact] if exact else [low, high]
            if (seen > today or entry["placement"] in result or not isinstance(entry["title"], str)
                    or not exact and not (low and high) or entry["alpha"] is not False
                    or any(type(n) is not int or n <= 0 for size in sizes for n in size)
                    or len(entry["aspect"]) != 2 or not entry["extensions"]):
                raise ValueError()
            result[entry["placement"]] = {
                "id": entry["id"], "placement": entry["placement"], "title": entry["title"],
                "aspect": tuple(entry["aspect"]), "exact": tuple(exact) if exact else None,
                "min": tuple(low) if low else None, "max": tuple(high) if high else None,
                "extensions": [str(item).lower() for item in entry["extensions"]],
                "safe_area": entry.get("safe_area"),
                "source_url": entry.get("source_url", ""), "verified_on": entry["verified_on"]}
            stale |= (today - seen).days > STALE_DAYS
        except (KeyError, TypeError, ValueError):
            continue
    return result, stale, None if result else UNREADABLE


def jpeg_size(data):
    """(width, height) from the first frame header of a JPEG, or ValueError."""
    if data[:2] != b"\xff\xd8":
        raise ValueError("JPEG signature")
    offset = 2
    while offset + 4 <= len(data):
        if data[offset] != 0xFF:
            raise ValueError("JPEG marker")
        marker = data[offset + 1]
        if marker == 0xFF:
            offset += 1
            continue
        if marker in SOF:
            if offset + 9 > len(data):
                break
            height = int.from_bytes(data[offset + 5:offset + 7], "big")
            width = int.from_bytes(data[offset + 7:offset + 9], "big")
            if not width or not height:
                raise ValueError("JPEG dimensions")
            return width, height
        if marker == 0xDA or marker == 0xD9:
            break
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:
            offset += 2
            continue
        offset += 2 + int.from_bytes(data[offset + 2:offset + 4], "big")
    raise ValueError("incomplete JPEG")


def row(name, state, message, **extra):
    return {"name": name, "state": state, "message": message, **extra}


def check_file(path, spec):
    """One image's result: accepted, rejected or unreadable. A fact the file cannot show is never guessed."""
    path = Path(path)
    result = {"file": path.name}
    extension = path.suffix.lower()
    listed = "、".join(spec["extensions"])
    checks = [row("extension", "accepted", f"拡張子 {extension} は受け付けられます。") if extension in spec["extensions"]
              else row("extension", "rejected", f"拡張子 {extension or '（なし）'} は、この枠では受け付けられません。{listed} にしてください。")]
    try:
        if path.stat().st_size > READ_LIMIT:
            raise ValueError("too large")
        data = path.read_bytes()
        if not data:
            raise ValueError("empty file")
        alpha = None
        if extension in (".jpg", ".jpeg"):
            width, height = jpeg_size(data)
        elif extension == ".png":
            width, height, _, alpha = inspect_png(data)
        else:
            raise ValueError("extension not read")
    except (OSError, ValueError) as error:
        if extension not in (".png", ".jpg", ".jpeg"):
            return {**result, "state": "rejected", "checks": checks}
        checks.append(row("header", "unreadable",
                          "画像のヘッダーを読み取れません。寸法は未確認です。書き出し直してください。", reason=str(error)))
        return {**result, "state": "unreadable", "checks": checks}
    extra = {"width": width, "height": height}
    if spec["exact"]:
        expected = spec["exact"]
        checks.append(row("size", "accepted", f"寸法 {width}×{height} は規格どおりです。", **extra)
                      if (width, height) == expected else
                      row("size", "rejected", f"寸法 {width}×{height} は規格の {expected[0]}×{expected[1]} と一致しません"
                                              "（1ピクセルでも違うと受け付けられません）。", **extra))
    else:
        (low_w, low_h), (high_w, high_h) = spec["min"], spec["max"]
        ratio_w, ratio_h = spec["aspect"]
        inside = low_w <= width <= high_w and low_h <= height <= high_h
        ratio = width * ratio_h == height * ratio_w
        if inside and ratio:
            checks.append(row("size", "accepted", f"寸法 {width}×{height} は {ratio_w}:{ratio_h} で、"
                                                  f"{low_w}×{low_h} 〜 {high_w}×{high_h} の範囲内です。", **extra))
        else:
            why = []
            if not ratio:
                why.append(f"縦横比が {ratio_w}:{ratio_h} ではありません")
            if not inside:
                why.append(f"{low_w}×{low_h} 〜 {high_w}×{high_h} の範囲外です")
            checks.append(row("size", "rejected", f"寸法 {width}×{height} は{'、'.join(why)}。", **extra))
    if alpha:
        checks.append(row("alpha", "rejected", "透明（アルファチャンネル）が含まれています。Appleはアルファチャンネルや透明を受け付けません。"
                                               "不透明なPNGで書き出し直してください。"))
    elif alpha is False:
        checks.append(row("alpha", "accepted", "アルファチャンネルはありません。"))
    states = {item["state"] for item in checks}
    return {**result, "state": "rejected" if "rejected" in states else "accepted", "checks": checks}


def safe_area_note(spec):
    area = spec["safe_area"]
    if not area:
        return None
    where = f"x {area['x']}、y {area['y']}、{area['width']}×{area['height']}"
    scope = ("（最大サイズ {0}×{1} のときの値。小さい画像での値はAppleのページに書かれていません）".format(*area["canvas"])
             if area.get("max_only") else f"（{area['canvas'][0]}×{area['canvas'][1]} の画像での値）")
    return f"{spec['title']}：文字やロゴなどの要の部分が、安全領域（{where}）の内側にあるか、目で確認してください{scope}。"


def check(pack, today=None, path=DATA):
    """The report for the images placed under <pack>/02_images/creative/{header,search,universal}. Nothing placed is
    state "none", never a problem. A pack that is not a folder is an error for the caller to show."""
    root = Path(pack).expanduser()
    if not root.is_dir():
        raise ValueError("素材パックのフォルダを指定してください。")
    root = root.resolve()
    table, stale, problem = specs(today, path)
    folder = root / FOLDER
    placements, extra_folders, files_seen = [], [], 0
    if folder.is_dir():
        extra_folders = sorted(item.name for item in folder.iterdir()
                               if item.is_dir() and item.name not in {"header", "search", "universal"})
        for name in ("header", "search", "universal"):
            place = folder / name
            if not place.is_dir():
                continue
            files = sorted(item for item in place.rglob("*")
                           if item.is_file() and not item.name.startswith(".")
                           and item.resolve().is_relative_to(root))
            if not files:
                continue
            files_seen += len(files)
            spec = table.get(name)
            if not spec:
                placements.append({"placement": name, "state": "unverified", "files": [
                    {"file": item.name, "state": "unverified",
                     "checks": [row("specs", "unverified", f"この枠の規格は未確認です。{problem or '公式ページで確認してください。'}")]}
                    for item in files]})
                continue
            results = [check_file(item, spec) for item in files]
            states = {item["state"] for item in results}
            placements.append({"placement": name, "title": spec["title"], "files": results,
                               "state": next(s for s in ("rejected", "unreadable", "accepted") if s in states),
                               "source_url": spec["source_url"], "verified_on": spec["verified_on"]})
    states = {item["state"] for item in placements}
    overall = next((s for s in ("rejected", "unreadable", "unverified", "accepted") if s in states), "none")
    notes = list(MANUAL)
    for item in placements:
        if item.get("title"):
            note = safe_area_note(table[item["placement"]])
            if note:
                notes.append(note)
    if extra_folders:
        notes.append("未登録のフォルダは検査していません。" + "、".join(extra_folders))
    if placements and stale:
        notes.append("規格は確認から180日以上たっています。古いため公式ページで再確認してください。")
    if overall == "none":
        notes.insert(0, f"{FOLDER.as_posix()}/header・search・universal に画像は置かれていません。")
    verified = sorted(spec["verified_on"] for spec in table.values())
    return {"state": overall, "placements": placements, "notes": notes,
            "source_url": next(iter(table.values()))["source_url"] if table else "",
            "verified_on": verified[0] if verified else None}
