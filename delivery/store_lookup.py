"""Compare a published version a person typed with what Apple's public lookup shows. Explicit, read-only, saves nothing.

The network is touched only when a person runs published-check. One GET goes to Apple's lookup, by numeric ID. The
answer is a reference, not a store fact: Apple's pages document the lookup by ID but not the app fields it returns, the
answer differs by country, and a new version can take time to appear. So nothing typed is ever replaced, and a
difference is a warning. App names, descriptions and URLs in the answer are never returned."""
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data" / "store-lookup-facts.json"
ENDPOINT = "https://itunes.apple.com/lookup"
ENDPOINT_FACT = "APPLE-LOOKUP-BY-ID"
STALE_DAYS = 180
MAX_BYTES = 2 * 1024 * 1024
STORE_ID = re.compile(r"[0-9]{1,20}\Z")
COUNTRY = re.compile(r"[A-Za-z]{2}\Z")
VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){0,3}\Z")
REFERENCE = ["この結果は参考です。手入力の値は書き換えません。",
             "公開情報は国（ストアフロント）で違い、新しい版の反映が遅れることがあります。",
             "Appleの資料に載っているのはIDによる問い合わせだけで、版やBundle IDの項目は載っていません。"
             "ここで読んだ値は、問い合わせの応答に実際に入っていたものです。"]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch(url, timeout=10):
    """(status, body) for one GET, or (None, b"") when the request could not be made. Redirects are not followed."""
    request = urllib.request.Request(url, method="GET", headers={"User-Agent": "storegate-published-check"})
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=timeout) as response:
            return response.status, response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as error:
        return error.code, b""
    except (urllib.error.URLError, OSError, ValueError):
        return None, b""


def endpoint(today=None, path=DATA):
    """(Apple's page naming the lookup, the day it was read, stale) when the data still states it as verified."""
    today = today or datetime.now(timezone.utc).date()
    try:
        entries = json.loads(Path(path).read_text(encoding="utf-8"))["lookup_facts"]
        entry = next(item for item in entries if isinstance(item, dict) and item.get("id") == ENDPOINT_FACT)
        seen = datetime.strptime(entry["verified_on"], "%Y-%m-%d").date()
        if entry.get("status") != "verified" or entry.get("endpoint") != ENDPOINT or seen > today:
            raise ValueError()
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return None
    return entry["source_url"], entry["verified_on"], (today - seen).days > STALE_DAYS


def lookup(store_id, country, fetch=fetch):
    """One lookup. {"state": "found", "version", "bundle", "released"} or a state saying why there is no value:
    not_found, ambiguous, unexpected, unreachable."""
    query = urllib.parse.urlencode({"id": store_id, "country": country.lower()})
    status, body = fetch(f"{ENDPOINT}?{query}")
    if status is None:
        return {"state": "unreachable"}
    if status != 200:
        return {"state": "unreachable", "status": status}
    if len(body) > MAX_BYTES:
        return {"state": "unexpected"}
    try:
        answer = json.loads(body.decode("utf-8"))
        results, count = answer["results"], answer["resultCount"]
        if not isinstance(results, list) or type(count) is not int or count != len(results):
            raise ValueError()
        if not results:
            return {"state": "not_found"}
        if len(results) > 1:
            return {"state": "ambiguous", "count": len(results)}
        found = results[0]
        version, bundle = found["version"], found["bundleId"]
        if (str(found["trackId"]) != str(int(store_id)) or found.get("wrapperType") != "software"
                or not isinstance(version, str) or not version.strip() or len(version) > 64
                or not isinstance(bundle, str) or not bundle):
            raise ValueError()
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return {"state": "unexpected"}
    released = found.get("currentVersionReleaseDate")
    return {"state": "found", "version": version.strip(), "bundle": bundle,
            "released": released if isinstance(released, str) and re.fullmatch(r"[0-9T:Z.+-]{10,35}", released) else None}


def parts(version):
    return tuple(int(piece) for piece in version.split(".")) if VERSION.match(version) else None


def check(store_id, country, published_version=None, bundle=None, fetch=fetch, today=None, path=DATA):
    """The report for published-check. Raises ValueError for input that must not be sent."""
    if not isinstance(store_id, str) or not STORE_ID.match(store_id):
        raise ValueError("--store-id には、App Storeの数字のアプリIDを指定してください（URLやアプリ名は受け取りません）。")
    if not isinstance(country, str) or not COUNTRY.match(country):
        raise ValueError("--country には、jp のような2文字の国コードを指定してください。")
    if published_version is not None and not VERSION.match(published_version):
        raise ValueError("公開中の版は 1.0 のような数字とドットで指定してください。")
    country = country.lower()
    report = {"state": "unverified", "country": country, "warnings": [], "notes": list(REFERENCE)}
    known = endpoint(today, path)
    if not known:
        report["warnings"].append("問い合わせ先の資料を読み込めないため、問い合わせていません。App Store Connectで確認してください。")
        return report
    source, seen, stale = known
    report.update(source_url=source, verified_on=seen)
    if stale:
        report["notes"].append(f"問い合わせ先は {seen} に確認したものです。古いため公式ページで再確認してください。")
    found = lookup(store_id, country, fetch)
    report["state"] = found["state"]
    if found["state"] == "unreachable":
        report["warnings"].append("Appleの公開情報に問い合わせできませんでした。ネットワークを確認して、もう一度実行してください。"
                                  + (f"（HTTP {found['status']}）" if "status" in found else ""))
    elif found["state"] == "not_found":
        report["warnings"].append(f"この国（{country}）の公開情報に、このIDのアプリが見つかりません。"
                                  "アプリIDと国コードを確認してください。その国で配信していない、公開前、または反映前の可能性もあります。")
    elif found["state"] == "ambiguous":
        report["warnings"].append(f"1件のはずの問い合わせに {found['count']} 件が返りました。どれかを選ばず、照合を中止しました。")
    elif found["state"] == "unexpected":
        report["warnings"].append("応答が想定した形式ではありません。値を読み取らず、照合を中止しました。App Store Connectで確認してください。")
    if found["state"] != "found":
        return report
    report.update(version=found["version"], released=found["released"])
    if published_version is not None:
        same = found["version"] == published_version or (parts(found["version"]) is not None
                                                         and parts(found["version"]) == parts(published_version))
        report["version_match"] = same
        if not same:
            mine, theirs = parts(published_version), parts(found["version"])
            hint = ("公開情報の方が新しい版です。手入力の版が古くないか確認してください。" if mine and theirs and theirs > mine else
                    "公開情報の方が古い版です。反映の遅れか、国による違いの可能性があります。" if mine and theirs else
                    "版の書き方が数字とドットではないため、新旧は比べていません。")
            report["warnings"].append(f"公開中の版が食い違っています。手入力は {published_version}、"
                                      f"この国（{country}）の公開情報は {found['version']} です。{hint}")
    if bundle is not None:
        report["bundle_match"] = found["bundle"].lower() == bundle.lower()  # Bundle IDs are case-insensitive.
        if not report["bundle_match"]:
            report["warnings"].append("Bundle IDが、このアプリIDの公開情報と一致しません。アプリIDかBundle IDを確認してください。")
    return report
