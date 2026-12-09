"""The listing languages each store accepts and the code each one uses (data/store-locales.json).

A language may be typed in either store's code. It is kept in one form (Apple's code when Apple lists the language,
otherwise Google's) and written into each store's target in that store's own code. A language a store does not list,
with no pair to a language it does, has no code for that store.
"""
import json
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data" / "store-locales.json"
STORES = {"apple": "App Store", "google": "Google Play"}
# Typed shortcuts that are in neither list. "en" was accepted for English (U.S.) before the table existed.
SHORTCUTS = {"en": "en-US"}


def table(path=DATA):
    """Each store's codes and the pairs between them, or None when the file cannot be read."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        codes = {store: [str(item["code"]) for item in data["stores"][store]["locales"]] for store in STORES}
        pairs = [(str(pair["apple"]), str(pair["google"])) for pair in data["pairs"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return {"codes": codes, "apple_of": {google: apple for apple, google in pairs},
            "google_of": {apple: google for apple, google in pairs}}


def store_of(family):
    """The table's store name for a platform family (apple or android)."""
    return "google" if family == "android" else "apple"


def canonical(code, data):
    """The one form a typed code is kept in, or None when neither store lists it."""
    code = SHORTCUTS.get(code.lower(), code)
    found = {c.lower(): c for c in data["codes"]["google"]} | {c.lower(): c for c in data["codes"]["apple"]}
    code = found.get(code.lower())
    if code is None:
        return None
    if code in data["codes"]["apple"]:
        return code
    return data["apple_of"].get(code, code)


def code_for(code, family, data):
    """This store's code for a kept language, or None when the store does not list it."""
    store = store_of(family)
    if code in data["codes"][store]:
        return code
    return (data["google_of"] if store == "google" else data["apple_of"]).get(code)
