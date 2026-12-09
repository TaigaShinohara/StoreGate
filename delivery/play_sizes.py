"""Whether a screenshot's pixel size and file form are inside what Google Play accepts, judged from the picture alone.

Apple lists exact sizes (screenshot_sizes.py); Google Play states ranges: each side between a minimum and a maximum, the
longer side at most 2.3 times the shorter, a 24-bit PNG without alpha or a JPEG, 8 MB at most. The ranges are the ones read
from Google's page (data/store-play-screenshot-rules.json). A size outside them is reported, never rounded, cropped or
converted. Only the phone range and the Chromebook and tablet range are stated: a pixel size cannot say which device type
a picture is for, and foldable, Wear OS, TV, Automotive OS and XR have rules of their own that are not read into the data."""
import json
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data" / "store-play-screenshot-rules.json"
STALE_DAYS = 180
UNREADABLE = "Google Playの画像サイズの資料を読み込めません。寸法は未確認です。公式ページで確認してください。"
RANGE_KINDS = ("phone", "tablet")
# A 24-bit PNG is 8 bits of red, green and blue and no alpha: PNG colour type 2. Grayscale (0) and palette (3) are not.
PNG_24BIT = 2


def whole(value):
    return type(value) is int and value > 0


def load_rules(today=None, path=DATA):
    """({kind: rule}, problem). Only a verified entry whose numbers are whole and sensible is kept; a later entry for a kind
    already held is ignored. problem is None when at least one range is held."""
    today = today or datetime.now(timezone.utc).date()
    try:
        entries = json.loads(Path(path).read_text(encoding="utf-8"))["screenshot_rules"]
        if not isinstance(entries, list):
            raise ValueError()
    except (OSError, ValueError, KeyError, TypeError):
        return {}, UNREADABLE
    rules = {}
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("status") != "verified" or entry.get("kind") in rules:
            continue
        try:
            seen = datetime.strptime(entry["verified_on"], "%Y-%m-%d").date()
            if seen > today or not isinstance(entry["id"], str) or not isinstance(entry.get("title"), str):
                raise ValueError()
            if entry["kind"] in RANGE_KINDS:
                ratio = entry["max_ratio"]
                if (not whole(entry["min_side"]) or not whole(entry["max_side"]) or entry["min_side"] > entry["max_side"]
                        or isinstance(ratio, bool) or not isinstance(ratio, (int, float)) or not 1 <= ratio <= 100):
                    raise ValueError()
                extra = {"min_side": entry["min_side"], "max_side": entry["max_side"], "ratio": Fraction(str(ratio)),
                         "max_ratio": ratio}
            elif entry["kind"] == "format":
                if not whole(entry["max_bytes"]) or not isinstance(entry["alpha_allowed"], bool):
                    raise ValueError()
                extra = {"max_bytes": entry["max_bytes"], "alpha_allowed": entry["alpha_allowed"]}
            else:
                continue
        except (KeyError, TypeError, ValueError):
            continue
        rules[entry["kind"]] = {"id": entry["id"], "kind": entry["kind"], "title": entry["title"], "extra": extra,
                                "source_url": entry.get("source_url", ""), "verified_on": entry["verified_on"],
                                "stale": (today - seen).days > STALE_DAYS}
    return rules, None if any(kind in rules for kind in RANGE_KINDS) else UNREADABLE


def shortfalls(width, height, rule):
    """What keeps this pixel size out of the range, in words. Empty when it is inside."""
    short, long = sorted((width, height))
    limits = rule["extra"]
    found = []
    if short < limits["min_side"]:
        found.append(f"短い辺（{short}）が{limits['min_side']}に届かない")
    if long > limits["max_side"]:
        found.append(f"長い辺（{long}）が{limits['max_side']}を超える")
    if long > short * limits["ratio"]:
        found.append(f"長い辺が短い辺の{limits['max_ratio']}倍を超える")
    return found


def describe_form(color_type, alpha, size_bytes, rules):
    """Whether the file is the form Google Play takes: a 24-bit PNG without alpha, at most the byte limit."""
    rule = rules.get("format")
    if rule is None:
        return {"state": "unverified", "ok": None, "problems": [],
                "message": "ファイルの形式（24ビットPNG・容量）の資料が未確認です。公式ページで確認してください。"}
    limits = rule["extra"]
    problems = []
    if alpha and not limits["alpha_allowed"]:
        problems.append("この画像にはアルファチャンネル（透明度）があります。Google Playは24ビットPNG（アルファなし）かJPEGを求めます。"
                        "このツールは画像を変換しません。")
    elif color_type != PNG_24BIT:
        problems.append("この画像は24ビットPNG（赤・緑・青が各8ビット）ではありません。このツールは画像を変換しません。")
    if size_bytes > limits["max_bytes"]:
        problems.append(f"画像の容量（{size_bytes}バイト）がGoogle Playの上限（8 MB = {limits['max_bytes']}バイト）を超えています。")
    return {"state": "stale" if rule["stale"] else "listed", "ok": not problems, "problems": problems,
            "max_bytes": limits["max_bytes"]}


def describe_play_size(width, height, color_type, alpha, size_bytes, today=None, path=DATA):
    """Which of Google Play's ranges this pixel size is inside, and whether the file is of the form Google Play takes.
    `state` follows the Apple judgement (listed, not_listed, stale, unverified) and is about the pixel size only; the file
    form is in `form`. `slots` names the ranges the size is inside: a size can be inside both, and which one a picture
    is for is for the person to say, not for the pixel size to decide."""
    rules, problem = load_rules(today, path)
    form = describe_form(color_type, alpha, size_bytes, rules)
    if problem:
        return {"state": "unverified", "slots": [], "message": problem, "form": form}
    ranges = [rules[kind] for kind in RANGE_KINDS if kind in rules]
    inside = [rule for rule in ranges if not shortfalls(width, height, rule)]
    if not inside:
        reasons = "；".join(f"{rule['title']}の範囲には、{'、'.join(shortfalls(width, height, rule))}"
                           for rule in ranges)
        return {"state": "not_listed", "slots": [], "form": form,
                "message": f"{width}×{height} は、Google Playの画面サイズの範囲に入っていません。{reasons}。"
                           "推測で当てはめず、拡大・切り抜きもしません。別の端末（画面）で撮り直してください。"}
    stale = any(rule["stale"] for rule in inside)
    names = "と".join(f"「{rule['title']}」" for rule in inside)
    return {"state": "stale" if stale else "listed", "form": form,
            "slots": [{"id": rule["id"], "kind": rule["kind"], "title": rule["title"]} for rule in inside],
            "message": f"{width}×{height} は、Google Playの{names}の範囲に入っています。"
                       "どの端末の種類の画像として使うかは、画素数からは決められません。"
                       "折りたたみ・Wear OS・TV・車載・XRの規則はここでは判定していません。"
                       + ("（確認から日数がたっています。公式ページで再確認してください）" if stale else "")}
