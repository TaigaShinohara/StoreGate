import tempfile
import unittest
from pathlib import Path

import products
import start
from intake import play_console_script

BOTH = ["ios", "android"]
TEXT = "pro_unlock non_consumable JPY 500; pro_monthly subscription jpy 300 p1m"


def answers(extra):
    draft = {}
    for key, value in {"platforms": "ios,android", "name": "Simple Timer", "price_type": "paid", "purchases": "yes",
                       **extra}.items():
        draft = start.update(draft, {key: value})
    return draft["answers"]


class ProductTests(unittest.TestCase):
    def test_the_list_is_read_back_in_one_form(self):
        items = products.parse(TEXT, BOTH)
        self.assertEqual("P1M", items[1]["period"])
        self.assertEqual(items, products.parse(products.encode(items), BOTH))

    def test_each_chosen_store_can_refuse_an_id_or_a_period(self):
        for text, platforms in (("Pro-unlock consumable JPY 100", BOTH), ("android.test.x consumable JPY 1", ["android"]),
                                ("a" * 41 + " subscription JPY 1 P1M", BOTH), ("m subscription JPY 1 P4M", ["ios"]),
                                ("m subscription JPY 1", ["ios"]), ("m consumable JPY 1 P1M", ["ios"]),
                                ("m consumable JPY 0", ["ios"]), ("m non_renewing JPY 1", ["android"]),
                                ("m consumable JPY 1; m consumable JPY 2", ["ios"])):
            with self.assertRaises(ValueError, msg=text):
                products.parse(text, platforms)
        products.parse("Pro-unlock consumable JPY 100", ["ios"])
        products.parse("m subscription JPY 1 P4M", ["android"])

    def test_the_money_questions_follow_the_price_and_purchase_answers(self):
        asked = {item["key"] for item in start.ROUNDS[[row[0] for row in start.ROUNDS].index("money")][2]
                 if start.applies(item, {"price_type": "free", "purchases": "no"})}
        self.assertEqual(set(), asked)
        values = answers({"base_territory": "jpn", "base_price": "jpy 500", "products": TEXT})
        self.assertEqual(("JPN", "JPY 500"), (values["base_territory"], values["base_price"]))

    def test_the_price_and_products_reach_the_files(self):
        values = answers({"base_territory": "JPN", "base_price": "JPY 500",
                          "products": TEXT + "; season non_renewing JPY 900"})
        names = start.listing_files(values)
        self.assertIn("listing/products/ios/season/review_note.txt", names)
        self.assertIn("listing/products/android/pro_unlock/ja-JP/name.txt", names)
        self.assertFalse([name for name in names if "android/season" in name])
        with tempfile.TemporaryDirectory() as folder:
            values.update(framework="flutter", repo=folder, bundle="com.example.timer", bundle_confirm="yes",
                          version="1.0.0", build="1", default_language="ja", app_type="app")
            _, profile, releases = start.files(values)
        self.assertEqual("JPN", profile["targets"]["ios"]["base_territory"])
        self.assertEqual(2, len(profile["targets"]["android"]["products"]))
        self.assertEqual("JPY 500", releases["release-ios-production.json"]["price"])
        free = start.files({**values, "price_type": "free", "purchases": "no", "distribution": "easy", "repo": "/tmp"})
        self.assertNotIn("products", free[1]["targets"]["ios"])
        self.assertNotIn("base_territory", free[1]["targets"]["ios"])
        self.assertEqual("free", free[2]["release-ios-production.json"]["price"])

    def test_the_script_enters_only_texts_that_fit(self):
        with tempfile.TemporaryDirectory() as folder:
            texts = Path(folder) / "products/ios/pro_unlock/ja"
            texts.mkdir(parents=True)
            (texts / "name.txt").write_text("Pro")
            (texts / "description.txt").write_text("x" * 46)
            report = products.script({"platform": "ios", "metadata": f"{folder}/ios"},
                                     {"locales": ["ja"], "products": products.parse(TEXT, ["ios"])})
        first = report["screens"][0]
        self.assertIn({"field": "ja name", "value": "Pro"}, first["enter"])
        self.assertTrue(any("description.txt" in line for line in first["decide"]))
        self.assertIn("Subscriptions", report["screens"][1]["where"])
        self.assertEqual([], products.script({"platform": "android"}, {})["screens"])

    def test_play_asks_for_a_price_only_when_the_app_is_paid(self):
        keys = lambda price: [row["screen"] for row in play_console_script({}, {"price": price}, [], "")]
        self.assertIn("app_price", keys("JPY 500"))
        self.assertNotIn("app_price", keys("free"))


if __name__ == "__main__":
    unittest.main()
