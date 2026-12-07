"""In-app purchases and subscriptions: the answer asked in `start`, its checks, and the browser script that enters them.

Products are typed into the store screens, not written through an API: an ID cannot be changed or reused once saved, and
Apple's first product of each type is submitted together with an app version. Nothing here touches a store.
The rules were read from the store operators' own pages on VERIFIED. A limit no page stated is not checked."""
from pathlib import Path
import re

VERIFIED = "2026-12-07"
APPLE_PRODUCT = "https://developer.apple.com/help/app-store-connect/reference/in-app-purchases-and-subscriptions/in-app-purchase-information"
APPLE_PERIODS = ("https://developer.apple.com/help/app-store-connect/reference/in-app-purchases-and-subscriptions/"
                 "auto-renewable-subscription-information")
APPLE_SUBMIT = "https://developer.apple.com/help/app-store-connect/manage-submissions-to-app-review/submit-an-in-app-purchase"
PLAY_ONE_TIME = "https://support.google.com/googleplay/android-developer/answer/1153481"
PLAY_SUBSCRIPTION = "https://support.google.com/googleplay/android-developer/answer/140504"
PLAY_BILLING = "https://developer.android.com/google/play/billing/getting-ready"
TYPES = {"consumable": "消耗型", "non_consumable": "非消耗型", "subscription": "自動更新の定期購入",
         "non_renewing": "非自動更新の定期購入（Appleだけ）"}
PERIODS = {"P1W": ("1週間", True), "P4W": ("4週間", False), "P1M": ("1か月", True), "P2M": ("2か月", True),
           "P3M": ("3か月", True), "P4M": ("4か月", False), "P6M": ("6か月", True), "P8M": ("8か月", False),
           "P1Y": ("1年", True)}  # label, whether Apple offers it
PRICE = re.compile(r"[A-Z]{3} [0-9]{1,8}(?:\.[0-9]{1,2})?\Z")
APPLE_ID = re.compile(r"[A-Za-z0-9._-]{1,100}\Z")
PLAY_ID = re.compile(r"[0-9a-z][0-9a-z_.]*\Z")
LIMITS = {"apple": {"name": (2, 30), "description": (1, 45)}, "android": {"name": (1, 55), "description": (1, 200)}}
HINT = ("1件を「ID 種類 通貨 金額」で書き、定期購入は最後に期間を足します。複数は ; で区切ります。"
        "種類は " + "・".join(TYPES) + "。期間は " + "・".join(PERIODS) + "。"
        "例　pro_unlock non_consumable JPY 500; pro_monthly subscription JPY 300 P1M。IDは保存後に変更も再利用もできません")


def price(text):
    value = " ".join(text.split()).upper()
    if not PRICE.match(value) or not float(value.split()[1]):
        raise ValueError("価格は JPY 500 のように、通貨コードと金額で入力してください。")
    return value


def check(items, platforms):
    """The products as given, or the first rule of a chosen store that one of them breaks."""
    apple, play = bool({"ios", "macos"} & set(platforms)), "android" in platforms
    if not isinstance(items, list) or not 1 <= len(items) <= 20:
        raise ValueError("商品は1件から20件で指定してください。")
    seen = set()
    for item in items:
        if not isinstance(item, dict) or item.keys() - {"id", "type", "price", "period"}:
            raise ValueError("商品の形式を確認してください。")
        name, kind, period = item.get("id", ""), item.get("type"), item.get("period")
        if kind not in TYPES:
            raise ValueError("商品の種類は " + "・".join(TYPES) + " から選んでください。")
        if not isinstance(name, str) or not APPLE_ID.match(name) or name in seen:
            raise ValueError("商品IDは英数字・ハイフン・ピリオド・アンダースコア（100字以内）で、重複なく指定してください。")
        seen.add(name)
        if play and kind != "non_renewing":
            if not PLAY_ID.match(name) or name.startswith("android.test"):
                raise ValueError(f"{name}: Google Playの商品IDは小文字か数字で始め、小文字・数字・_ ・. だけです（android.test は不可）。")
            if kind == "subscription" and len(name) > 40:
                raise ValueError(f"{name}: Google Playの定期購入のIDは40字以内です。")
        if kind == "non_renewing" and not apple:
            raise ValueError(f"{name}: 非自動更新の定期購入はAppleの種類です。Google Playだけなら別の種類にしてください。")
        if (kind == "subscription") != (period is not None):
            raise ValueError(f"{name}: 期間は自動更新の定期購入にだけ指定します。")
        if period is not None and (period not in PERIODS or apple and not PERIODS[period][1]):
            raise ValueError(f"{name}: 期間は " + "・".join(key for key, value in PERIODS.items() if value[1] or not apple)
                             + " から選んでください。")
        if not isinstance(item.get("price"), str) or price(item["price"]) != item["price"]:
            raise ValueError(f"{name}: 価格は JPY 500 の形にしてください。")
    return items


def parse(text, platforms):
    items = []
    for entry in re.split(r"[;；\n]+", text):
        words = entry.split()
        if not words:
            continue
        if len(words) not in (4, 5):
            raise ValueError("商品は「ID 種類 通貨 金額 [期間]」で書いてください。")
        item = {"id": words[0], "type": words[1].lower(), "price": price(" ".join(words[2:4]))}
        if len(words) == 5:
            item["period"] = words[4].upper()
        items.append(item)
    return check(items, platforms)


def encode(items):
    return "; ".join(" ".join(filter(None, (item["id"], item["type"], item["price"], item.get("period")))) for item in items)


def family(platform):
    return "android" if platform == "android" else "apple"


def for_store(items, platform):
    return [item for item in items if not (platform == "android" and item["type"] == "non_renewing")]


def text_files(items, platform, locales):
    """Empty files for each product's display text, relative to the listing folder's parent of the store folders."""
    result = []
    for item in for_store(items, platform):
        root = f"products/{platform}/{item['id']}"
        result += [f"{root}/{locale}/{field}.txt" for locale in locales for field in LIMITS[family(platform)]]
        if platform != "android":
            result.append(f"{root}/review_note.txt")
    return result


def script(release, target):
    """What to type on the store screens for this release's products, and what is still missing."""
    platform, store = release["platform"], family(release["platform"])
    items = for_store(target.get("products") or [], platform)
    root = Path(release["metadata"]).parent / "products" / platform if release.get("metadata") else None
    screens = []
    for item in items:
        subscription = item["type"] == "subscription"
        enter = [("Product ID", item["id"]), ("種類", TYPES[item["type"]]), ("基準の価格", item["price"])]
        if subscription:
            enter.append(("期間", PERIODS[item["period"]][0]))
        decide = ["入力する前に、Product ID を本人に見せて確定する（保存後は変更も再利用もできない）", "販売する国と地域"]
        for locale in target.get("locales", []):
            for field, (least, most) in LIMITS[store].items():
                path = root / item["id"] / locale / f"{field}.txt" if root else None
                text = path.read_text().strip() if path and path.is_file() else ""
                if least <= len(text) <= most:
                    enter.append((f"{locale} {field}", text))
                else:
                    decide.append(f"{locale} の {field}（{least}〜{most}文字。原稿 products/{platform}/{item['id']}/{locale}/{field}.txt）")
        if store == "apple":
            where = "App Store Connect の Monetization > " + ("Subscriptions" if subscription else "In-App Purchases")
            page = APPLE_PERIODS if subscription else APPLE_PRODUCT
            note = root / item["id"] / "review_note.txt" if root else None
            if note and note.is_file() and note.read_text().strip():
                enter.append(("Review Notes", note.read_text().strip()))
            decide += ["Reference Name（64文字以内。利用者には見えない）", "審査用のスクリーンショット（必須かは未確認）"]
            if subscription:
                decide.append("サブスクリプショングループとその表示名")
        else:
            where = "Play Console の Monetize with Play > Products > " + ("Subscriptions" if subscription else "One-time products")
            page = PLAY_SUBSCRIPTION if subscription else PLAY_ONE_TIME
            decide.append("ベースプランID（小文字・数字・ハイフン、63字以内）と無料試用などの特典" if subscription
                          else "購入オプションID（小文字・数字・ハイフン、63字以内。変更不可）")
        screens.append({"product": item["id"], "where": where, "official_page": page, "verified_on": VERIFIED,
                        "enter": [{"field": field, "value": value} for field, value in enter], "decide": decide,
                        "read_back": "保存後に、Product ID・種類・価格・状態を読み戻す"})
    if store == "apple":
        notes = [{"text": "種類ごとの最初の1件は、新しいアプリの版と一緒に審査へ提出します。", "official_page": APPLE_SUBMIT}]
    else:
        notes = [{"text": "アプリに com.android.vending.BILLING の宣言が必要です。", "official_page": PLAY_ONE_TIME},
                 {"text": "Billing Library を含む版をアップロードしてから商品を作ります（内部テストでも可）。新規と更新は Billing Library 8 以上が必要です。",
                  "official_page": PLAY_BILLING}]
    return {"screens": screens, "notes": notes if items else [],
            "next": "decide を本人にまとめて確認してから、enter を入力します。有効化と審査への提出は本人の承認のあとです。"
            if items else "この版に登録された商品はありません。"}
