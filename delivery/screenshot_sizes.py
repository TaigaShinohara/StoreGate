"""Which Apple device size a screenshot can be treated as, judged from its pixel size alone.

App Store Connect accepts a screenshot only at the exact sizes its help page lists for a device size, and a wrong size
fails after the upload, during processing. The sizes are the ones read from Apple's page
(data/store-screenshot-sizes.json). A size the page does not list is refused: nothing is rounded, rotated or guessed.

The data names Apple's device sizes, not the API's ScreenshotDisplayType: no page read so far ties a pixel size to a
display type, so none is stated."""
import json
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data" / "store-screenshot-sizes.json"
STALE_DAYS = 180
# The kind of device each Apple listing folder is for. A folder holds one kind; which size of that kind is not fixed.
SLOT_KIND = {"iphone": "iphone", "iphone-medium": "iphone", "ipad": "ipad", "mac": "mac"}
UNREADABLE = "Appleの画像サイズの資料を読み込めません。寸法は未確認です。公式ページで確認してください。"
# The kinds of device each App Store Connect platform takes screenshots for, in the order they are reported. Which
# device size of a kind is required is in the data (required: true), tied to Apple's page, not here.
PLATFORM_KINDS = {"ios": ("iphone", "ipad"), "macos": ("mac",), "tvos": ("tv",), "visionos": ("vision",),
                  "watchos": ("watch",)}
DEVICE_LABEL = {"iphone": "iPhone", "ipad": "iPad", "mac": "Mac", "tv": "Apple TV", "vision": "Apple Vision Pro",
                "watch": "Apple Watch"}
# The supported_devices answer (intake) and the kinds of device it covers. Only iOS has more than one kind to choose.
ANSWER_KINDS = {"phone": {"iphone"}, "tablet": {"ipad"}, "both": {"iphone", "ipad"}}
NEAREST = 2


def size_classes(today=None, path=DATA):
    """(device sizes in data order, problem). A verified entry keeps its sizes; any other entry is left out."""
    today = today or datetime.now(timezone.utc).date()
    try:
        entries = json.loads(Path(path).read_text(encoding="utf-8"))["screenshot_sizes"]
        if not isinstance(entries, list):
            raise ValueError()
    except (OSError, ValueError, KeyError, TypeError):
        return [], UNREADABLE
    classes = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("status") != "verified":
            continue
        try:
            seen = datetime.strptime(entry["verified_on"], "%Y-%m-%d").date()
            sizes = [(width, height) for width, height in entry["sizes"]]
            if (seen > today or not sizes or not isinstance(entry["id"], str) or not isinstance(entry["kind"], str)
                    or any(type(n) is not int or n <= 0 for size in sizes for n in size)):
                raise ValueError()
        except (KeyError, TypeError, ValueError):
            continue
        classes.append({"id": entry["id"], "kind": entry["kind"], "title": entry.get("title", entry["id"]),
                        "sizes": sizes, "source_url": entry.get("source_url", ""), "verified_on": entry["verified_on"],
                        "stale": (today - seen).days > STALE_DAYS, "required": entry.get("required") is True,
                        "same_size": entry.get("same_size_across_locales") is True})
    return classes, None if classes else UNREADABLE


def classify(width, height, kind=None, classes=None):
    """The device sizes that list exactly this pixel size, in data order: the first is the one to use, the rest also
    list it. Empty when no device size lists it. With a kind, only device sizes of that kind are considered."""
    if classes is None:
        classes, _ = size_classes()
    return [item for item in classes
            if (kind is None or item["kind"] == kind) and (width, height) in item["sizes"]]


def report(images, classes=None, problem=None):
    """Rows saying, per language and listing folder, how many screenshots of which pixel size can be treated as which
    device size, and which cannot. `images` are the ones assets.inspect_images accepted. Nothing here changes whether a
    release is ready: the rows are a report."""
    if classes is None:
        classes, problem = size_classes()
    groups = {}
    for image in images:
        key = (image["locale"], image["slot"], image["width"], image["height"])
        groups[key] = groups.get(key, 0) + 1
    rows = []
    for (locale, slot, width, height), count in sorted(groups.items()):
        kind = SLOT_KIND.get(slot)
        row = {"locale": locale, "slot": slot, "width": width, "height": height, "count": count}
        head = f"{locale} / {slot}：{count} 枚（{width}×{height}）"
        if kind is None:
            continue
        if problem:
            rows.append({**row, "state": "unverified", "message": f"{head}は未確認です。{problem}"})
            continue
        matches = classify(width, height, kind, classes)
        if not matches:
            others = classify(width, height, None, classes)
            reason = (f"この寸法は「{others[0]['title']}」のもので、この枠（{slot}）の端末の寸法ではありません。"
                      if others else "Appleの公式ページにこの寸法はありません。")
            near = nearest(width, height, kind, classes)
            hint = ("近い公式サイズ: " + "、".join(f"{w}×{h}（{title}）" for w, h, title in near) + "。") if near else ""
            rows.append({**row, "state": "rejected",
                         "nearest": [{"width": w, "height": h, "title": title} for w, h, title in near],
                         "message": f"{head}は、Appleのどの画面サイズとしても扱えません。{reason}{hint}"
                                    "推測で当てはめず、公式ページの寸法で書き出し直してください。"})
            continue
        first = matches[0]
        message = f"{head}は「{first['title']}」として扱えます。"
        if len(matches) > 1:
            message += "同じ寸法は「" + "」「".join(item["title"] for item in matches[1:]) + "」にも載っています。"
        if first["stale"]:
            message += f"（{first['verified_on']} 確認。古いため公式ページで再確認してください）"
        rows.append({**row, "state": "stale" if first["stale"] else "accepted", "class": first["id"],
                     "title": first["title"], "also": [item["id"] for item in matches[1:]],
                     "source_url": first["source_url"], "verified_on": first["verified_on"], "message": message})
    return rows


def nearest(width, height, kind=None, classes=None, limit=NEAREST):
    """Up to `limit` listed sizes closest to this one, with the device size that lists each first: the aspect ratio
    decides, in steps of 0.01 (most current iPhone sizes share nearly one ratio), then the nearest pixel count. Only
    sizes from the data are offered, and only as a hint: the image itself stays refused."""
    if classes is None:
        classes, _ = size_classes()
    if width <= 0 or height <= 0:
        return []
    ratio = width / height
    seen, candidates = set(), []
    for item in classes:
        if kind is not None and item["kind"] != kind:
            continue
        for w, h in item["sizes"]:
            if (w, h) in seen:
                continue
            seen.add((w, h))
            candidates.append((int(abs(w / h - ratio) * 100), abs(w * h - width * height), w, h, item["title"]))
    candidates.sort(key=lambda entry: entry[:2])
    return [(w, h, title) for _, _, w, h, title in candidates[:limit]]


def required_gaps(images, classes=None, default_locale=None, supported_devices=None, problem=None, platform="ios"):
    """Whether each language has the screenshot sizes Apple's page names as required for this platform, judged from the
    pixel size of each image, never from its folder. `images` are the ones assets.inspect_images accepted; `platform` is
    a key of PLATFORM_KINDS; `supported_devices` is the intake answer, read only for iOS (phone, tablet, both, or
    anything else for not answered): a Mac, Apple TV, Apple Vision Pro or Apple Watch app has one kind of device. The
    required device size of a kind is the one the data marks required, and an image counts only when a device size of
    this platform's kinds lists its pixel size.

    state is "blocked" when a required size is missing, or when the page asks for one size across languages and the
    languages differ; "unverified" when something could not be judged (unreadable or stale data, no required size in
    the data, or no iOS answer and no iPhone or iPad image); otherwise "pass". A mismatch between the answer and the
    images is a warning, never a block. This only reads."""
    kinds = PLATFORM_KINDS.get(platform)
    if kinds is None:
        raise ValueError(f"{platform} の掲載画像の必須サイズは判定できません。")
    if classes is None:
        classes, problem = size_classes()
    result = {"state": "pass", "gaps": [], "warnings": [], "unverified": []}
    if problem or not classes:
        result.update(state="unverified", unverified=[problem or UNREADABLE])
        return result
    found = {kind: {} for kind in kinds}  # kind -> locale -> ids of the device sizes the images can be treated as
    shapes = {kind: {} for kind in kinds}  # kind -> locale -> pixel sizes of those images
    for image in images:
        for item in classify(image["width"], image["height"], None, classes):
            if item["kind"] in found:
                found[item["kind"]].setdefault(image["locale"], set()).add(item["id"])
                shapes[item["kind"]].setdefault(image["locale"], set()).add((image["width"], image["height"]))
    labels = "・".join(DEVICE_LABEL[kind] for kind in kinds)
    answered = set(kinds) if len(kinds) == 1 else ANSWER_KINDS.get(supported_devices)
    if answered is None and not any(found.values()):
        result.update(state="unverified", unverified=[
            f"対象端末（{labels}）が未回答で、{labels}の画像もないため、必須サイズは判定していません。"])
        return result
    for kind in kinds:
        if answered is not None and kind not in answered and found[kind]:
            result["warnings"].append(
                f"対象端末の回答は{'・'.join(DEVICE_LABEL[k] for k in kinds if k in answered)}ですが、"
                f"{DEVICE_LABEL[kind]}の画像があります。回答か素材のどちらかを見直してください。")
        if not (answered and kind in answered) and not found[kind]:
            continue
        required = next((item for item in classes if item["kind"] == kind and item.get("required")), None)
        if required is None or required["stale"]:
            when = f"（{required['verified_on']} 確認。古いため公式ページで再確認してください）" if required else ""
            result["unverified"].append(f"{DEVICE_LABEL[kind]}の必須サイズの資料が未確認です{when}。判定していません。")
            continue
        locales = ([default_locale] if default_locale else []) + sorted(set(found[kind]) - {default_locale})
        width, height = required["sizes"][0]
        for locale in locales:
            if required["id"] not in found[kind].get(locale, set()):
                result["gaps"].append(
                    f"{locale}：{DEVICE_LABEL[kind]}の必須サイズ「{required['title']}」の画像が1枚もありません"
                    f"（例 {width}×{height}）。")
        used = sorted({size for sizes in shapes[kind].values() for size in sizes})
        if required.get("same_size") and len(shapes[kind]) > 1 and len(used) > 1:
            result["gaps"].append(
                f"{DEVICE_LABEL[kind]}の画像の寸法が言語によって違います（"
                + "、".join(f"{w}×{h}" for w, h in used)
                + "）。Appleの公式ページは、すべての言語で同じ寸法を使うよう求めています。")
    result["state"] = "blocked" if result["gaps"] else "unverified" if result["unverified"] else "pass"
    return result
