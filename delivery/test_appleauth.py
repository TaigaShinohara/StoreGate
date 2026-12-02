import base64
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import appleauth
from preflight import auth_checks
from stores import Client, StoreError

BASE = "https://api.appstoreconnect.apple.com"


def b64d(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def raw_to_der(raw):
    def integer(data):
        data = data.lstrip(b"\0") or b"\0"
        if data[0] & 0x80:
            data = b"\0" + data
        return b"\x02" + bytes([len(data)]) + data
    body = integer(raw[:32]) + integer(raw[32:])
    return b"\x30" + bytes([len(body)]) + body


class AppleAuthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.key = self.folder / "AuthKey_FIXTURE01.p8"
        subprocess.run(["openssl", "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256",
                        "-out", str(self.key)], check=True, capture_output=True)
        self.public = self.folder / "public.pem"
        subprocess.run(["openssl", "pkey", "-in", str(self.key), "-pubout", "-out", str(self.public)],
                       check=True, capture_output=True)

    def target(self, **extra):
        return {"issuer_id": "issuer-fixture", "transporter_key_id": "FIXTURE01", **extra}

    def test_token_has_apple_claims_and_a_valid_signature(self):
        token = appleauth.mint("FIXTURE01", "issuer-fixture", self.key, now=1_000)
        header, claims, signature = token.split(".")
        self.assertEqual(json.loads(b64d(header)), {"alg": "ES256", "kid": "FIXTURE01", "typ": "JWT"})
        self.assertEqual(json.loads(b64d(claims)), {"iss": "issuer-fixture", "iat": 1_000,
                                                    "exp": 1_000 + appleauth.LIFETIME, "aud": "appstoreconnect-v1"})
        self.assertLess(appleauth.LIFETIME, 20 * 60)
        raw = b64d(signature)
        self.assertEqual(len(raw), 64)
        der = self.folder / "signature.der"
        der.write_bytes(raw_to_der(raw))
        verified = subprocess.run(["openssl", "dgst", "-sha256", "-verify", str(self.public), "-signature", str(der)],
                                  input=f"{header}.{claims}".encode(), capture_output=True)
        self.assertEqual(verified.returncode, 0, verified.stderr)

    def test_der_conversion_pads_short_values_and_rejects_garbage(self):
        der = b"\x30\x08\x02\x02\x01\x02\x02\x02\x03\x04"
        raw = appleauth.der_to_raw(der)
        self.assertEqual(raw, (0x0102).to_bytes(32, "big") + (0x0304).to_bytes(32, "big"))
        for bad in (b"", b"\x31\x00", b"\x30\x03\x02\x05\x01"):
            with self.assertRaises(appleauth.AuthError):
                appleauth.der_to_raw(bad)

    def test_missing_or_wrong_key_never_produces_a_token(self):
        with self.assertRaises(appleauth.AuthError):
            appleauth.mint("", "issuer", self.key)
        with self.assertRaises(appleauth.AuthError):
            appleauth.mint("FIXTURE01", "issuer", self.folder / "absent.p8")
        junk = self.folder / "junk.p8"
        junk.write_text("not a key")
        with self.assertRaises(appleauth.AuthError):
            appleauth.mint("FIXTURE01", "issuer", junk)

    def test_key_lookup_honours_the_override_and_ignores_runner_references(self):
        with patch.dict(os.environ, {appleauth.KEY_PATH_ENV: str(self.key)}, clear=True):
            self.assertEqual(appleauth.find_key("FIXTURE01"), self.key)
        with patch.dict(os.environ, {appleauth.KEY_PATH_ENV: "op://vault/item/key"}, clear=True), \
                patch("appleauth.Path.home", return_value=self.folder / "empty-home"):
            self.assertIsNone(appleauth.find_key("FIXTURE01"))

    def test_minter_reissues_before_expiry_only(self):
        minter = appleauth.Minter("FIXTURE01", "issuer-fixture", self.key)
        first = minter.token(now=1_000)
        self.assertEqual(minter.token(now=1_000 + 60), first)
        self.assertNotEqual(minter.token(now=1_000 + appleauth.LIFETIME), first)

    def test_client_prefers_a_runner_token_and_otherwise_mints(self):
        with patch.dict(os.environ, {"FIXTURE_ASC": "runner.token.value", appleauth.KEY_PATH_ENV: str(self.key)},
                        clear=True):
            self.assertEqual(Client(BASE, self.target(auth_env="FIXTURE_ASC")).token, "runner.token.value")
        with patch.dict(os.environ, {appleauth.KEY_PATH_ENV: str(self.key)}, clear=True):
            token = Client(BASE, self.target()).token
        self.assertEqual(token.count("."), 2)
        self.assertEqual(json.loads(b64d(token.split(".")[1]))["iss"], "issuer-fixture")

    def test_unresolved_runner_reference_falls_back_to_the_key(self):
        with patch.dict(os.environ, {"FIXTURE_ASC": "op://vault/item/token", appleauth.KEY_PATH_ENV: str(self.key)},
                        clear=True):
            self.assertTrue(Client(BASE, self.target(auth_env="FIXTURE_ASC")).token)

    def test_client_without_any_credential_explains_both_routes(self):
        with patch.dict(os.environ, {}, clear=True), patch("appleauth.Path.home", return_value=self.folder / "none"):
            with self.assertRaises(StoreError) as caught:
                Client(BASE, self.target())
        self.assertIn(appleauth.KEY_PATH_ENV, str(caught.exception))

    def test_google_never_mints_an_apple_token(self):
        with patch.dict(os.environ, {appleauth.KEY_PATH_ENV: str(self.key)}, clear=True):
            with self.assertRaises(StoreError):
                Client("https://androidpublisher.googleapis.com", self.target())

    def test_preflight_reports_a_mintable_key_as_ready_without_exposing_it(self):
        release = {"platform": "ios", "track": "production"}
        with patch.dict(os.environ, {appleauth.KEY_PATH_ENV: str(self.key)}, clear=True):
            row = auth_checks(self.target(), release)[0]
        self.assertEqual(row["outcome"], "credential_present")
        self.assertNotIn(str(self.key), json.dumps(row, ensure_ascii=False))
        with patch.dict(os.environ, {}, clear=True), patch("appleauth.Path.home", return_value=self.folder / "none"):
            row = auth_checks(self.target(), release)[0]
        self.assertEqual(row["outcome"], "reference_missing")
        self.assertIn(appleauth.KEY_PATH_ENV, row["message"])


if __name__ == "__main__":
    unittest.main()
