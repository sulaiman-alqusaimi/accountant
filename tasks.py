"""Run 'invoke --list' for the Windows build and GitHub release tasks."""
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys

from invoke import task
from invoke.exceptions import Exit

from release_tools import GitHubRelease, REPOSITORY, git


ROOT = Path(__file__).resolve().parent
APP = ROOT / "accountant"
SOURCE = APP / "application.py"
OUTPUT = ROOT / "Output"
STAGING = APP / "build" / "installer-dist" / "accountant"
MANIFEST = ROOT / "accountant_version_info.json"


def validate_version(version):
    if not re.fullmatch(r"\d+(?:\.\d+){1,3}", version):
        raise Exit("Expected a numeric application version, for example 2.1 or 2.1.1.")
    return version


def app_version():
    return validate_version(runpy.run_path(str(SOURCE))["version"])


def set_version(version):
    text = SOURCE.read_text(encoding="utf-8")
    text, count = re.subn(r'(?m)^version\s*=\s*["\'][^"\']+["\']$',
                          f'version = "{validate_version(version)}"', text)
    if count != 1:
        raise Exit("Expected exactly one version assignment in application.py.")
    SOURCE.write_text(text, encoding="utf-8")


def installer_path(version):
    return OUTPUT / f"accountant_{version}.exe"


def write_manifest(version):
    name = installer_path(version).name
    url = f"https://github.com/{REPOSITORY}/releases/download/v{version}/{name}"
    content = json.dumps({"version": version, "url": url}) + "\n"
    MANIFEST.write_text(content, encoding="utf-8")
    return url


def copy_runtime(destination):
    for folder in ("wkhtmltopdf", "sounds"):
        shutil.copytree(APP / folder, destination / folder, dirs_exist_ok=True)
    for dll in APP.glob("nvdaControllerClient*.dll"):
        shutil.copy2(dll, destination)


@task
def copy_dependencies(c):
    """Refresh the sounds, NVDA libraries and PDF/image tools in dist."""
    copy_runtime(APP / "dist" / "accountant")


@task
def test(c):
    """Run the test suite using temporary databases."""
    subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"],
                   cwd=ROOT, check=True)


@task
def build(c):
    """Build a clean Windows bundle and refresh dist without deleting portable data."""
    cache = APP / "build"
    cache.mkdir(exist_ok=True)
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN",
        "--distpath", str(STAGING.parent), "--workpath", str(cache / "pyinstaller"),
        "accountant.spec",
    ], cwd=APP, check=True, env={**os.environ, "PYINSTALLER_CONFIG_DIR": str(cache / "cache")})
    copy_runtime(STAGING)
    shutil.copytree(STAGING, APP / "dist" / "accountant", dirs_exist_ok=True)


@task
def installer(c):
    """Build the app and compile Output/accountant_<version>.exe with Inno Setup."""
    version = app_version()
    build(c)
    OUTPUT.mkdir(exist_ok=True)
    path = installer_path(version)
    compiler = shutil.which("iscc") or Path(os.environ["ProgramFiles(x86)"]) / "Inno Setup 6" / "ISCC.exe"
    subprocess.run([str(compiler), "/Q", f"/DBuildDir={STAGING}", str(ROOT / "script.iss")],
                   cwd=ROOT, check=True)
    if not path.is_file() or not path.stat().st_size:
        raise Exit(f"Inno Setup did not produce {path}")
    print(path)


@task
def update_info(c):
    """Generate accountant_version_info.json from application.py."""
    print(write_manifest(app_version()))


@task(help={"number": "Optional new version for application.py, e.g. 2.2"})
def release(c, number=""):
    """Test, package, push and publish the application.py version as Latest on GitHub."""
    version = validate_version(number) if number else app_version()
    github = GitHubRelease(version)
    github.preflight()
    if git("status", "--porcelain", "--", "accountant", "tests", "script.iss", "tasks.py",
           "release_tools.py", ":(exclude)accountant/application.py"):
        raise Exit("Commit the source and build changes before publishing.")
    if number and number != app_version():
        set_version(version)
    url = write_manifest(version)
    version_file = SOURCE.relative_to(ROOT).as_posix()
    test(c)
    installer(c)
    if git("status", "--porcelain", "--", version_file):
        git("commit", "--only", "-m", f"Release accountant v{version}", "--", version_file)
    commit = git("rev-parse", "HEAD")
    if git("ls-tree", "--name-only", commit, "--", MANIFEST.name):
        raise Exit(f"{MANIFEST.name} must stay local. Remove it from Git before publishing.")
    git("push", "origin", "HEAD:refs/heads/master")
    github.publish(commit, installer_path(version), url)
    print(f"Ready for manual upload to the update server: {MANIFEST}")
    git("fetch", "origin", "tag", github.tag)
