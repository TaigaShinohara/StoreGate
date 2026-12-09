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
                        "stale": (today - seen).days > STALE_DAYS})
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
            rows.append({**row, "state": "rejected",
                         "message": f"{head}は、Appleのどの画面サイズとしても扱えません。{reason}"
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
