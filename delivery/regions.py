"""Which countries and regions the app is distributed in, asked at `start`.

The default is worldwide without the countries that take extra procedures. Which those are comes from
data/store-distribution-regions.json. A country is removed only when a verified rule says to exclude it and the answers
show the app meets its condition; a condition that is unmet is ignored, and everything else is listed for the person to
check. Unverified rules never remove a country."""
import json
from pathlib import Path
import re

DATA = Path(__file__).resolve().parent.parent / "data" / "store-distribution-regions.json"
CHOICES = (("easy", "全世界（面倒な手続きがある国を除く）"), ("all", "全世界（手続きがある国も含める）"),
           ("specific", "配信する国を指定する"))
DEFAULT = "easy"
CHOICE_KEYS = {key for key, _ in CHOICES} | {"pending"}
HINT = ("クローズドテストと製品版、App Storeの配信地域の設定に使います。あとから変更できます。"
        "除く国は、アプリの内容（ゲーム、課金、データなど）の回答で決まります。")
PAGES = {"android": "https://support.google.com/googleplay/android-developer/answer/7550024",
         "apple": "https://developer.apple.com/help/app-store-connect/manage-your-apps-availability/"
                  "manage-availability-for-your-app-on-the-app-store/"}


def rules(path=DATA):
    """A missing or broken file raises: silently excluding nothing would publish where a procedure is needed."""
    return json.loads(Path(path).read_text(encoding="utf-8"))["region_rules"]


def parse_countries(value):
    codes = sorted({part for part in re.split(r"[\s,、]+", value.upper()) if part})
    if not codes or any(not re.fullmatch(r"[A-Z]{2}", code) for code in codes):
        raise ValueError("国は JP,US のような2文字の地域コードで入力してください。")
    return ",".join(codes)


def known(values, key):
    value = values.get(key)
    return None if value in (None, "", "pending") else value


def is_game(values):
    categories = (known(values, "apple_category") or "").split(",")
    if known(values, "app_type") == "game" or any(item.startswith("GAMES") for item in categories):
        return True
    return False if known(values, "app_type") == "app" or categories != [""] else None


def sells(values):
    if known(values, "price_type") == "paid" or known(values, "purchases") == "yes":
        return True
    return False if (known(values, "price_type"), known(values, "purchases")) == ("free", "no") else None


def meets(condition, values):
    """True, False, or None when the answers do not settle it."""
    if condition == "any":
        return True
    if condition == "game":
        return is_game(values)
    if condition == "paid_or_purchases":
        return sells(values)
    if condition == "mature_game":
        entertainment = "ENTERTAINMENT" in (known(values, "apple_category") or "")
        if known(values, "sensitive_content") == "none" or is_game(values) is False and not entertainment:
            return False
        return None
    if condition == "location":
        if known(values, "data") in ("local", "user_directed"):
            return False
        types = known(values, "data_types")
        return None if types is None else "location" in types.split(",")
    if condition == "minors":
        return False if known(values, "age") == "adults" else None
    return None


def assess(values, platform, entries=None):
    """For one store: the rules that remove a country, and the ones the person has to check."""
    store = "android" if platform == "android" else "apple"
    excluded, check = [], []
    for rule in rules() if entries is None else entries:
        if rule["store"] not in (store, "any"):
            continue
        met = meets(rule["applies_when"], values)
        if met is False:
            continue
        if met and rule["action"] == "exclude" and rule["status"] == "verified":
            excluded.append(rule)
        else:
            check.append({**rule, "condition": "met" if met else "unknown"})
    return {"excluded": excluded, "check": check}


def codes(entries):
    return sorted({rule["country"] for rule in entries})


def release_fields(values, platform, track):
    """What the answer puts in a release file. Internal tests have no country setting; undecided leaves it out."""
    choice = known(values, "distribution")
    if choice is None or track == "internal":
        return {}
    if choice == "specific":
        chosen = known(values, "distribution_countries")
        return {"regions": chosen.split(",")} if chosen else {}
    result = {"region_scope": "worldwide"}
    excluded = codes(assess(values, platform)["excluded"]) if choice == "easy" else []
    return {**result, "region_excludes": excluded} if excluded else result


def target_text(values, platform):
    """What to select on the store screen, in words."""
    fields = release_fields(values, platform, "production")
    if not fields:
        return "配信する国は未定です。先に決めてください"
    if "regions" in fields:
        return "次の国だけを選ぶ: " + ", ".join(fields["regions"])
    if fields.get("region_excludes"):
        return "すべての国と地域を選び、次の国は外す: " + ", ".join(fields["region_excludes"])
    return "すべての国と地域を選ぶ"


def steps(values, platforms):
    """Browser steps for the country settings: (text, official page)."""
    result = []
    if "android" in platforms:
        result.append(("Play Console の Test and release > Testing > Closed testing > Manage track > Countries / regions で、"
                       "クローズドテストの国を設定する（" + target_text(values, "android") + "）。製品版と同期している場合は、"
                       "製品版の設定がそのまま使われるので、同期の状態を確認する。内部テストに国の設定はありません", PAGES["android"]))
        result.append(("Play Console の Test and release > Production > Countries / regions で、製品版の国を設定する（"
                       + target_text(values, "android") + "）。保存後に国の数と外した国を読み戻す", PAGES["android"]))
    apple = [platform for platform in platforms if platform != "android"]
    if apple:
        result.append(("App Store Connect の Pricing and Availability > App Availability で、配信する国を設定する（"
                       + target_text(values, apple[0]) + "）。国を外す場合は Specific Countries or Regions を選び、"
                       "保存後に状態を読み戻す", PAGES["apple"]))
    return result


def summary(values, platforms):
    choice = known(values, "distribution") or "pending"
    result = {"choice": choice, "stores": {}}
    for platform in platforms:
        assessed = assess(values, platform) if choice == "easy" else {"excluded": [], "check": []}
        if choice == "all":
            found = assess(values, platform)
            assessed = {"excluded": [], "check": found["excluded"] + found["check"]}
        result["stores"][platform] = {
            "fields": release_fields(values, platform, "production"),
            **{key: [{name: rule.get(name) for name in ("country", "name", "reason", "applies_when", "status", "source_url",
                                                        "verified_on", "condition")} for rule in assessed[key]]
               for key in ("excluded", "check")}}
    return result


def notes(values, platforms):
    report = summary(values, platforms)
    if report["choice"] == "pending":
        return ["配信する国・地域が未定です。ストアの国の設定（クローズドテスト・製品版）の前に決めてください。"]
    excluded, check = {}, {}
    for store in report["stores"].values():
        for item in store["excluded"]:
            excluded[(item["country"], item["reason"])] = item["name"]
        for item in store["check"]:
            check[(item["country"], item["reason"])] = item["name"]
    result = [f"配信から外す国: {name}（{country}）。{reason}" for (country, reason), name in excluded.items()]
    result += [f"配信の前に確認する国: {name}（{country}）。{reason}" for (country, reason), name in check.items()]
    if report["choice"] == "easy":
        result.append("除外の一覧は、確認できた手続きだけです。載っていない国に手続きがないことは保証しません。")
    return result
