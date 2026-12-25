import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "accountant"))
with patch("sqlalchemy.create_engine", return_value=create_engine("sqlite://")):
    import utiles


class UpdateTests(unittest.TestCase):
    def check_startup(self, local, server, expected_prompt):
        with patch.object(utiles.application, "version", local), \
                patch.object(utiles.requests, "get") as get, \
                patch.object(utiles.wx, "GetApp"), \
                patch.object(utiles.wx, "MessageBox", return_value=utiles.wx.NO) as message:
            get.return_value.status_code = 200
            get.return_value.json.return_value = {"version": server, "url": "https://example.org/update.exe"}
            utiles.check_for_updates(quiet=True)
            if expected_prompt:
                message.assert_called_once()
                self.assertEqual(message.call_args.kwargs["style"], utiles.wx.YES_NO)
            else:
                message.assert_not_called()

    def test_older_or_equal_server_is_silent(self):
        for local, server in [("2.0", "1.14"), ("1.10", "1.9"), ("2.0", "2.0"), ("2.0", "2.0.0")]:
            with self.subTest(local=local, server=server):
                self.check_startup(local, server, False)

    def test_newer_server_prompts(self):
        for local, server in [("1.9", "1.10"), ("1.14", "2.0"), ("2.0", "2.0.1")]:
            with self.subTest(local=local, server=server):
                self.check_startup(local, server, True)

    def test_invalid_server_version_is_silent(self):
        for server in [None, "", "unknown"]:
            with self.subTest(server=server):
                self.check_startup("2.0", server, False)
