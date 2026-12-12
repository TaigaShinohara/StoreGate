"""プロファイルの locales と、掲載文フォルダ（listing/<platform>/<locale>/）の言語の食い違いを調べる。読み取りだけ。

言語コードは data/store-locales.json（ストアごとの一覧と、言語の対応）に従う。
"""
import re
from pathlib import Path

import store_locales

# 言語フォルダではないもの。
NOT_LOCALES = {"review_information", "products", "screenshots", "policy", "pack", "metadata"}
SHAPE = re.compile(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*\Z")


def folders(metadata):
    base = Path(metadata or "")
    if not metadata or not base.is_dir():
        return []
    return sorted(item.name for item in base.iterdir()
                  if item.is_dir() and not item.name.startswith(".") and item.name not in NOT_LOCALES
                  and SHAPE.fullmatch(item.name))


def check(metadata, locales, platform):
    """食い違いの文のリストを返す（食い違いがなければ空）。"""
    present = folders(metadata)
    if not present:
        return []
    family = "android" if platform == "android" else "apple"
    data = store_locales.table()
    store = store_locales.STORES[store_locales.store_of(family)]

    def kept(code):
        return store_locales.canonical(code, data) if data else None

    wanted = {kept(code) or code: code for code in locales}
    have = {}
    problems = []
    for name in present:
        key = kept(name) or name
        have.setdefault(key, name)
        if key in wanted and data and name != wanted[key]:
            problems.append(f"掲載文フォルダ「{name}」は、{store} では「{wanted[key]}」と書く言語です（フォルダ名を直してください）。")
    for key, name in have.items():
        if key not in wanted:
            problems.append(f"掲載文フォルダ「{name}」は、プロファイルの locales（{', '.join(locales)}）にない言語です。")
    for key, code in wanted.items():
        if key not in have:
            problems.append(f"locales の「{code}」に対応する掲載文フォルダがありません。")
    if data:
        for name in present:
            if kept(name) is None:
                problems.append(f"掲載文フォルダ「{name}」は、{store} の言語一覧（data/store-locales.json）にない言語コードです。")
    return list(dict.fromkeys(problems))
