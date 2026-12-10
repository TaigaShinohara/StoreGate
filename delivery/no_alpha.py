"""Write a copy of a screenshot without its alpha channel, beside it, and leave the original as it is (Android stage A6).

An Android emulator's screenshot (`adb exec-out screencap -p`) is an 8-bit RGBA PNG whose every pixel is opaque (read on a real
emulator on 2026-12-09, docs/DEVICE-CAPTURE.md). Google Play takes a 24-bit PNG without alpha or a JPEG
(data/store-play-screenshot-rules.json), so such a picture is refused only for its form. `copy_without_alpha` writes
`NN-no-alpha.png` beside `NN.png`:

- only when every pixel is fully opaque. A picture with any transparent or translucent pixel gets no copy, because the colour
  behind it would be a guess; the reason is returned instead;
- with the converter `device-capture import` already uses (`device_import.strip_alpha`): the filtered bytes of the colour
  channels are kept as they are, so no colour is computed again;
- into a new file only. It is created exclusively, so a file or a link of that name is never replaced or followed, and the
  original is only read: it is never written, moved or deleted;
- then read back from the disk and compared with the original by a second reader (`png_pixels.scanlines`, which undoes every
  filter on its own): the same width and height, colour type 2 with no transparency chunk, every pixel's red, green and blue
  equal to the original's, every alpha of the original 255, and 8 MiB at most. A copy that fails a check is removed again and
  the reason returned. Nothing else is ever removed.

Nothing here knows a platform or a device, and nothing is saved or sent: it takes the path of a picture. Today only the Android
`shot` calls it, and only with --drop-alpha. For iOS, `device-capture import` drops the alpha on the way into the store pack."""
import hashlib
from pathlib import Path

import device_import
from assets import inspect_png
from png_pixels import scanlines

SUFFIX = "-no-alpha"
# 8 MiB: what Google Play's rule says (8 MB, read as 2^20 bytes as delivery/assets.py does) and what the pack's own check
# (assets.inspect_images) accepts. A test keeps it equal to the rule in data/store-play-screenshot-rules.json.
LIMIT = device_import.OUTPUT_LIMIT
UNREAD = {"too_slow": "大きすぎて時間がかかるため", "too_large": "画素が多すぎるため", "interlaced": "インターレースのため",
          "unsupported_format": "読めない形式のため", "truncated": "途中で切れているため", "unreadable": "画素のデータを展開できないため",
          "not_png": "PNGではないため"}


def copy_name(name):
    """`01.png` -> `01-no-alpha.png`. The name `device_capture.next_name` counts (`NN.png`) is never produced."""
    path = Path(name)
    return f"{path.stem}{SUFFIX}{path.suffix}"


def not_made(reason):
    return {"state": "not_made", "reason": reason}


def compare(original, written, width, height):
    """Why `written` (the copy's bytes, read back) is not the original without its alpha, or None when it is."""
    if len(written) > LIMIT:
        return f"作った別ファイルの容量（{len(written)}バイト）が、上限（{LIMIT}バイト）を超えました。"
    try:
        shape = inspect_png(written)
    except ValueError:
        return "作った別ファイルを読み戻すと、PNGとして読めませんでした。"
    if shape != (width, height, 2, False):
        return "作った別ファイルを読み戻すと、寸法か色の形式（アルファなしの24ビット）が合いませんでした。"
    before, after = scanlines(original), scanlines(written)
    for read in (before, after):
        if isinstance(read, dict):
            return f"画素を読み戻して確かめられませんでした（{UNREAD.get(read['reason'], read['reason'])}）。"
    if tuple(before[:3]) != (width, height, 6) or tuple(after[:3]) != (width, height, 2):
        return "作った別ファイルを読み戻すと、寸法か色の形式が合いませんでした。"
    rgba, rgb = b"".join(before[3]), b"".join(after[3])
    pixels = width * height
    if len(rgba) != 4 * pixels or len(rgb) != 3 * pixels:
        return "作った別ファイルを読み戻すと、画素の数が合いませんでした。"
    if rgba[3::4] != b"\xff" * pixels:
        return "元の画像に、不透明でない画素がありました。"
    colours = bytearray(3 * pixels)
    colours[0::3], colours[1::3], colours[2::3] = rgba[0::4], rgba[1::4], rgba[2::4]
    if colours != rgb:
        return "作った別ファイルの画素が、元の画像の色（赤・緑・青）と一致しませんでした。"
    return None


def copy_without_alpha(path, sha256=None):
    """The copy of the PNG at `path` without its alpha channel, written beside it as `<name>-no-alpha.png`.

    `{"state": "made", "name", "path", "bytes", "sha256", "width", "height", "color_type": 2, "alpha": False, "pixels_checked"}`
    when it was written and read back equal; `{"state": "not_needed", "reason"}` when the picture has no alpha already (a
    24-bit PNG); `{"state": "not_made", "reason"}` otherwise, with nothing left behind. With `sha256` the original must still
    have that hash (the one the shot reported), so a picture changed since it was taken is not copied. Raises nothing for a
    picture; an interrupt is passed on after the half-written copy is removed."""
    source = Path(path)
    try:
        data = device_import.read_source(source)
    except ValueError as error:
        return not_made(f"元の画像を読めませんでした（{error}）。")
    if sha256 is not None and hashlib.sha256(data).hexdigest() != sha256:
        return not_made("元の画像が、撮った後に変わっていました。")
    try:
        width, height, color, alpha = inspect_png(data)
    except ValueError:
        return not_made("元の画像がPNGとして読めませんでした。")
    if color == 2 and not alpha:
        return {"state": "not_needed", "reason": "元の画像にアルファチャンネルがありません（24ビットPNG）。別ファイルは作りませんでした。"}
    if color != 6 or data[28] != 0:  # byte 28 is the interlace method of IHDR (8 signature + 8 chunk head + 12)
        return not_made("8ビットのRGBA（インターレースなし）のPNGだけ、アルファを外せます。この画像は別の形式です。")
    try:
        converted, dropped = device_import.strip_alpha(data)
    except ValueError as error:
        return not_made(str(error))
    if not dropped:
        return not_made("アルファを外せませんでした。")
    target = source.with_name(copy_name(source.name))
    try:
        handle = open(target, "xb")  # Created only: a file or a link already at this name is left as it is.
    except FileExistsError:
        return not_made(f"「{target.name}」がすでにあるため、上書きせずに作りませんでした。")
    except OSError:
        return not_made("別ファイルを新しく作れませんでした。出力先に書き込めるか確認してください。")
    try:
        try:
            with handle:
                handle.write(converted)
            written = device_import.read_source(target)
        except (OSError, ValueError):
            problem, written = "作った別ファイルを書き込めないか、読み戻せませんでした。", None
        else:
            problem = compare(data, written, width, height)
    except BaseException:
        remove(target)
        raise
    if problem:
        return not_made(problem + (" 作った別ファイルは消しました。" if remove(target)
                                   else f" 作った別ファイル（{target}）を消せませんでした。使わずに消してください。"))
    return {"state": "made", "name": target.name, "path": str(target), "bytes": len(written),
            "sha256": hashlib.sha256(written).hexdigest(), "width": width, "height": height, "color_type": 2, "alpha": False,
            "pixels_checked": width * height}


def remove(target):
    """Remove the copy this module created; whether it is gone."""
    try:
        target.unlink(missing_ok=True)
    except OSError:
        return False
    return not target.exists() and not target.is_symlink()
