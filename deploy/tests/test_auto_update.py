import hashlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import auto_update


class AutoUpdateTest(unittest.TestCase):
    repo = "DiyorTurimov/med_care"
    commit = "a" * 40
    archive = b"release test fixture"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.install = root / "install"
        self.state = root / "state"
        self.state.mkdir()
        release = self.install / "releases" / "previous"
        release.mkdir(parents=True)
        (self.install / "current").symlink_to(release)
        self.installer = root / "installer"
        tag = f"medcare-deploy-{self.commit}"
        self.asset = {
            "name": auto_update.ARCHIVE_NAME,
            "browser_download_url": (
                f"https://github.com/{self.repo}/releases/download/{tag}/"
                f"{auto_update.ARCHIVE_NAME}"
            ),
            "digest": f"sha256:{hashlib.sha256(self.archive).hexdigest()}",
            "size": len(self.archive),
        }
        self.release = {
            "tag_name": tag,
            "target_commitish": self.commit,
            "draft": False,
            "prerelease": True,
            "assets": [self.asset],
        }

    def run_update(self, *responses):
        with (
            patch.object(auto_update, "github_json", side_effect=responses),
            patch.object(auto_update, "MIN_FREE_SIZE", 0),
        ):
            auto_update.update(self.repo, self.state, self.install, self.installer)

    def test_waits_for_published_release(self):
        with patch.object(auto_update, "install_archive") as install:
            self.run_update({"object": {"sha": self.commit}}, None)
        install.assert_not_called()
        self.assertFalse((self.state / "attempted").exists())

    def test_rejects_bad_archive_digest(self):
        self.asset["digest"] = "sha256:" + "0" * 64
        with (
            patch.object(
                auto_update, "github_open", return_value=io.BytesIO(self.archive)
            ),
            patch.object(auto_update, "install_archive") as install,
            self.assertRaisesRegex(ValueError, "differs from the published archive"),
        ):
            self.run_update({"object": {"sha": self.commit}}, self.release)
        install.assert_not_called()
        self.assertFalse((self.state / "attempted").exists())
        self.assertEqual(list(self.state.iterdir()), [])

    def test_does_not_install_a_commit_twice(self):
        def install_archive(installer, archive, commit):
            self.assertEqual(installer, self.installer)
            self.assertEqual(archive.read_bytes(), self.archive)
            self.assertEqual(commit, self.commit)

        head = {"object": {"sha": self.commit}}
        with (
            patch.object(
                auto_update, "github_open", return_value=io.BytesIO(self.archive)
            ),
            patch.object(
                auto_update, "install_archive", side_effect=install_archive
            ) as install,
        ):
            self.run_update(head, self.release)
            self.run_update(head)
        install.assert_called_once()

    def test_does_not_repeat_a_failed_installation(self):
        head = {"object": {"sha": self.commit}}
        failure = subprocess.CalledProcessError(1, [self.installer])
        with (
            patch.object(
                auto_update, "github_open", return_value=io.BytesIO(self.archive)
            ),
            patch.object(
                auto_update, "install_archive", side_effect=failure
            ) as install,
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                self.run_update(head, self.release)
            self.run_update(head)
        install.assert_called_once()
        self.assertEqual((self.state / "attempted").read_text().strip(), self.commit)
