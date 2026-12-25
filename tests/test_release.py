import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from invoke.exceptions import Exit

import tasks
from release_tools import GitHubRelease


class ReleaseTests(unittest.TestCase):
    def temporary_file(self, suffix):
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as stream:
            path = Path(stream.name)
        self.addCleanup(path.unlink)
        return path

    def test_application_version_drives_both_manifests(self):
        source = self.temporary_file(".py")
        source.write_text('version = "2.1"\n', encoding="utf-8")
        paths = [self.temporary_file(".json") for _ in range(2)]
        with patch.object(tasks, "SOURCE", source), patch.object(tasks, "MANIFESTS", paths):
            tasks.set_version("2.10")
            tasks.write_manifests(tasks.app_version())
        self.assertEqual(paths[0].read_bytes(), paths[1].read_bytes())
        data = json.loads(paths[0].read_text(encoding="utf-8"))
        self.assertEqual(data["version"], "2.10")
        self.assertTrue(data["url"].endswith("/v2.10/accountant_2.10.exe"))

    def test_bad_upload_is_never_published(self):
        installer = self.temporary_file(".exe")
        installer.write_bytes(b"package")
        with patch("release_tools.github_token", return_value="test"):
            github = GitHubRelease("2.1")
        self.addCleanup(github.session.close)
        self.assertEqual(github.title, "accountant_v2.1_release")
        draft = {"id": 1, "assets": []}
        github.request = Mock(side_effect=[[], draft])
        response = Mock()
        response.json.return_value = {
            "state": "uploaded", "size": 7, "digest": "sha256:" + hashlib.sha256(b"changed").hexdigest(),
        }
        with patch.object(github.session, "post", return_value=response), patch("builtins.print"):
            with self.assertRaises(Exit):
                github.publish("commit", installer, "https://example.org/test.exe")
        self.assertEqual([call.args[0] for call in github.request.call_args_list], ["GET", "POST"])
        self.assertTrue(github.request.call_args.kwargs["json"]["draft"])
