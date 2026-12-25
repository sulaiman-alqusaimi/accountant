"""GitHub release operations used by Invoke. Never put credentials in command arguments."""
import hashlib
import os
from pathlib import Path
import subprocess

from invoke.exceptions import Exit
from packaging.version import Version
import requests


ROOT = Path(__file__).resolve().parent
REPOSITORY = "sulaiman-alqusaimi/accountant"
API = f"https://api.github.com/repos/{REPOSITORY}"


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, check=True, stdout=subprocess.PIPE,
                          encoding="utf-8").stdout.strip()


def github_token():
    token = os.getenv("GH_TOKEN") or os.getenv("GITHUB_TOKEN")
    if token:
        return token
    result = subprocess.run(
        ["git", "credential", "fill"], cwd=ROOT, text=True, capture_output=True,
        input=f"url=https://github.com/{REPOSITORY}.git\n\n",
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"},
    )
    fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    if result.returncode or not fields.get("password"):
        raise Exit("Sign in to GitHub with Git Credential Manager or set GH_TOKEN.")
    return fields["password"]


class GitHubRelease:
    def __init__(self, version):
        self.tag = f"v{version}"
        self.title = f"accountant_{self.tag}_release"
        self.session = requests.Session()
        self.session.headers.update({
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {github_token()}",
        })

    def request(self, method, path, **kwargs):
        response = self.session.request(method, API + path, timeout=(15, 90), **kwargs)
        response.raise_for_status()
        return response.json()

    def preflight(self):
        origin = git("remote", "get-url", "--push", "origin").removesuffix(".git")
        if origin not in (f"https://github.com/{REPOSITORY}", f"git@github.com:{REPOSITORY}"):
            raise Exit("Unexpected GitHub origin. Check the release repository.")
        if git("branch", "--show-current") != "master":
            raise Exit("Run the release task on master.")
        if not self.request("GET", "")["permissions"]["push"]:
            raise Exit("This GitHub account cannot publish releases.")
        latest = self.request("GET", "/releases/latest")
        if Version(self.tag) <= Version(latest["tag_name"]):
            raise Exit(f"{self.tag} must be newer than {latest['tag_name']}.")
        if git("ls-remote", "origin", f"refs/tags/{self.tag}"):
            raise Exit(f"Tag {self.tag} already exists. No tag was changed.")

    def publish(self, commit, installer, expected_url):
        # An interrupted upload can leave a draft. Only resume our exact build target.
        releases = self.request("GET", "/releases")
        draft = next((item for item in releases if item["tag_name"] == self.tag), None)
        if draft:
            if not draft["draft"] or draft["target_commitish"] != commit:
                raise Exit(f"Conflicting release for {self.tag}.")
        else:
            draft = self.request("POST", "/releases", json={
                "tag_name": self.tag, "target_commitish": commit, "name": self.title,
                "draft": True, "prerelease": False,
            })
        print(f"Draft {draft['id']} for {self.tag}", flush=True)
        digest = "sha256:" + hashlib.sha256(installer.read_bytes()).hexdigest()
        asset = next((a for a in draft["assets"] if a["name"] == installer.name), None)
        if not asset:
            with installer.open("rb") as stream:
                response = self.session.post(
                    f"https://uploads.github.com/repos/{REPOSITORY}/releases/{draft['id']}/assets",
                    params={"name": installer.name}, data=stream, timeout=(30, 600),
                    headers={"Content-Type": "application/octet-stream"},
                )
            response.raise_for_status()
            asset = response.json()
        if (asset["state"] != "uploaded" or asset["size"] != installer.stat().st_size
                or asset.get("digest") != digest):
            raise Exit("Uploaded installer did not match the local package. Release remains a draft.")
        release = self.request("PATCH", f"/releases/{draft['id']}", json={
            "name": self.title, "draft": False, "prerelease": False, "make_latest": "true",
        })
        print(release["html_url"], flush=True)
        if not any(item["browser_download_url"] == expected_url for item in release["assets"]):
            raise Exit("Published download URL differs from the updater JSON.")
        print(expected_url, flush=True)
        if self.request("GET", "/releases/latest")["id"] != release["id"]:
            raise Exit("Release published but GitHub has not confirmed Latest yet.")
