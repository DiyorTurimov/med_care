"""Install a tested GitHub release for the current main commit."""

import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

FULL_COMMIT = re.compile(r"[0-9a-f]{40}")
SHA256_DIGEST = re.compile(r"sha256:([0-9a-f]{64})")
REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
ARCHIVE_NAME = "medcare-release.tar.gz"
MAX_ARCHIVE_SIZE = 24 * 1024 * 1024
# A second virtualenv is installed alongside the running one, before switching releases.
MIN_FREE_SIZE = 300 * 1024 * 1024
STATE_PATH = Path("/var/lib/medcare-update")
INSTALL_PATH = Path("/opt/medcare")
INSTALLER = Path("/usr/local/sbin/medcare-install-release")


class HTTPSRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            raise ValueError("GitHub redirect did not use HTTPS")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def github_open(url):
    request = Request(
        url,
        headers={"User-Agent": "MedCare VPS updater", "Cache-Control": "no-cache"},
    )
    return build_opener(HTTPSRedirect).open(request, timeout=20)


def github_json(api, allow_missing=False):
    try:
        with github_open(api) as response:
            return json.load(response)
    except HTTPError as exc:
        if allow_missing and exc.code == 404:
            return None
        raise


def release_asset(repo, commit, release):
    tag = f"medcare-deploy-{commit}"
    if (
        release["tag_name"] != tag
        or release["target_commitish"] != commit
        or release["draft"]
        or not release["prerelease"]
    ):
        raise ValueError("GitHub release does not identify the tested main commit")
    asset = next(
        (item for item in release["assets"] if item["name"] == ARCHIVE_NAME), None
    )
    if asset is None:
        return None
    digest = SHA256_DIGEST.fullmatch(asset.get("digest") or "")
    if digest is None:
        return None
    expected = f"https://github.com/{repo}/releases/download/{tag}/{ARCHIVE_NAME}"
    if (
        asset["browser_download_url"] != expected
        or not 0 < asset["size"] <= MAX_ARCHIVE_SIZE
    ):
        raise ValueError("GitHub release returned an unexpected archive URL or size")
    return expected, asset["size"], digest.group(1)


def fetch_archive(url, size, digest, filename):
    received = 0
    checksum = hashlib.sha256()
    with github_open(url) as response, filename.open("xb") as output:
        while chunk := response.read(64 * 1024):
            received += len(chunk)
            if received > size:
                raise ValueError("Downloaded archive exceeds its published size")
            checksum.update(chunk)
            output.write(chunk)
    if received != size or checksum.hexdigest() != digest:
        raise ValueError("Downloaded archive differs from the published archive")


def read_marker(path):
    try:
        return path.read_text().strip()
    except FileNotFoundError:
        return None


def install_archive(installer, archive, commit):
    with archive.open("rb") as source:
        subprocess.run(
            [installer],
            stdin=source,
            env={**os.environ, "MEDCARE_AUTOMATIC_COMMIT": commit},
            check=True,
        )


def update(repo, state=STATE_PATH, install=INSTALL_PATH, installer=INSTALLER):
    current = (install / "current").resolve(strict=True)
    if current.parent != (install / "releases").resolve() or not current.is_dir():
        raise ValueError("Current MedCare release is outside the release directory")
    api = f"https://api.github.com/repos/{repo}"
    head = github_json(f"{api}/git/ref/heads/main")["object"]["sha"]
    if not FULL_COMMIT.fullmatch(head):
        raise ValueError("GitHub returned an invalid main commit")
    attempted = state / "attempted"
    if head in (read_marker(current / ".medcare-auto-commit"), read_marker(attempted)):
        return
    release = github_json(
        f"{api}/releases/tags/medcare-deploy-{head}", allow_missing=True
    )
    if release is None:
        return
    asset = release_asset(repo, head, release)
    if asset is None:
        return
    if shutil.disk_usage(install).free < MIN_FREE_SIZE:
        raise RuntimeError(
            "At least 300 MiB of free space is needed to stage a new release"
        )

    with tempfile.TemporaryDirectory(prefix="download-", dir=state) as directory:
        archive = Path(directory) / ARCHIVE_NAME
        fetch_archive(*asset, archive)
        # Keep the previous release active if the same bad commit remains on main.
        marker = Path(directory) / "attempted"
        marker.write_text(head + "\n")
        marker.replace(attempted)
        print(f"Installing MedCare commit {head}", flush=True)
        install_archive(installer, archive, head)
    print(f"MedCare commit {head} is ready", flush=True)


def main():
    if len(sys.argv) != 2 or not REPOSITORY.fullmatch(sys.argv[1]):
        print("Usage: auto_update.py OWNER/REPOSITORY", file=sys.stderr)
        return 2
    try:
        with (STATE_PATH / "update.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 0
            if subprocess.run(
                ["systemctl", "is-active", "--quiet", "medcare.service"], check=False
            ).returncode:
                return 0
            update(sys.argv[1])
    except (
        OSError,
        URLError,
        ValueError,
        KeyError,
        RuntimeError,
        subprocess.CalledProcessError,
    ) as exc:
        print(f"MedCare update failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
