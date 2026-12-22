import inspect
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from backend.app import policy


class PublicSuffixTests(unittest.TestCase):
    def test_domains(self):
        for host, expected in [
            ("www.example.co.uk", "example.co.uk"),
            ("example.co.uk", "example.co.uk"),
            ("jobs.example.com", "example.com"),
            ("foo.bar.github.io", "bar.github.io"),
            ("JOBS.Example.COM.", "example.com"),
        ]:
            with self.subTest(host=host):
                self.assertEqual(policy.registrable(host), expected)

    def assert_closed(self, host):
        with self.assertRaises(HTTPException) as error:
            policy.registrable(host)
        self.assertEqual(error.exception.status_code, 403)
        self.assertEqual(error.exception.detail,
                         "Cannot verify registrable domain. Use the listing manually.")

    def test_invalid(self):
        for host in ("co.uk", "com", "github.io", "", "a..com", "-bad.com", "127.0.0.1"):
            with self.subTest(host=host):
                self.assert_closed(host)

    def test_missing_package(self):
        with patch.object(policy, "_suffix_list", side_effect=ModuleNotFoundError):
            self.assert_closed("missing.example.com")

    def test_offline_source(self):
        self.assertNotRegex(inspect.getsource(policy),
                            r"ctypes|libpsl|CDLL|\b(?:update|fetch|urlopen|requests|httpx|socket|urllib.request)\b")
