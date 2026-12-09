import json
from pathlib import Path
import tempfile
import unittest

import store_locales


class StoreLocalesTests(unittest.TestCase):
    def setUp(self):
        self.data = store_locales.table()

    def test_the_table_reads_both_official_lists(self):
        self.assertIn("ja", self.data["codes"]["apple"])
        self.assertIn("ja-JP", self.data["codes"]["google"])
        self.assertEqual(50, len(self.data["codes"]["apple"]))
        self.assertEqual(86, len(self.data["codes"]["google"]))

    def test_a_code_is_kept_in_apples_form_when_apple_lists_the_language(self):
        for typed, kept in (("ja", "ja"), ("JA-jp", "ja"), ("en", "en-US"), ("zh-CN", "zh-Hans"), ("iw-IL", "he"),
                            ("ms", "ms"), ("es-419", "es-419"), ("or-IN", "or-IN")):
            self.assertEqual(kept, store_locales.canonical(typed, self.data), typed)
        self.assertIsNone(store_locales.canonical("xx-YY", self.data))

    def test_each_store_gets_its_own_code_or_none(self):
        for kept, apple, google in (("ja", "ja", "ja-JP"), ("en-US", "en-US", "en-US"), ("zh-Hans", "zh-Hans", "zh-CN"),
                                    ("fr-FR", "fr-FR", "fr-FR"), ("bn-BD", "bn-BD", "bn-BD"), ("es-MX", "es-MX", None),
                                    ("es-419", None, "es-419"), ("ms-MY", None, "ms-MY")):
            self.assertEqual(apple, store_locales.code_for(kept, "apple", self.data), kept)
            self.assertEqual(google, store_locales.code_for(kept, "android", self.data), kept)

    def test_an_unreadable_table_is_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "locales.json"
            self.assertIsNone(store_locales.table(path))
            path.write_text(json.dumps({"stores": {}, "pairs": []}))
            self.assertIsNone(store_locales.table(path))


if __name__ == "__main__":
    unittest.main()
