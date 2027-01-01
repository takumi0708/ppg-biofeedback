"""Still PPG bootstrap. Keep this file beside data/ and .venv/.
Fetch the trusted main branch on launch, stage it separately, and only switch
after dependency installation and a smoke import have succeeded.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import webbrowser
import zipfile

ROOT = Path(__file__).resolve().parent
REPOSITORY = "https://github.com/takumi0708/ppg-biofeedback.git"
BRANCH = "main"
SHA_PATTERN = re.compile(r"^[0-9a-f]{40,64}$")

def log(message):
    print("[Still]", message, flush=True)

def run(args, cwd=None, timeout=90, capture=False, env=None):
    return subprocess.run(
        [str(arg) for arg in args], cwd=cwd, timeout=timeout, check=True,
        text=True, stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None, env=env,
    )

def requirements_id(source):
    return hashlib.sha256((source / "requirements.txt").read_bytes()).hexdigest()

def smoke_check(source, python):
    # Import the app without opening a port or reading the user's health data.
    with tempfile.TemporaryDirectory(prefix="still-smoke-") as temp:
        env = {**os.environ, "PPG_DATA_DIR": temp, "PYTHONDONTWRITEBYTECODE": "1"}
        run([python, "-c", "from main import app; assert app is not None"],
            cwd=source, timeout=30, capture=True, env=env)

class Updater:
    def __init__(self, root=ROOT, remote=REPOSITORY, python=sys.executable,
                 smoke=smoke_check):
        self.root = Path(root).resolve()
        self.remote = remote
        self.python = Path(python).absolute()
        self.cache = self.root / ".still-cache"
        self.repo = self.cache / "git"
        self.versions = self.cache / "versions"
        self.envs = self.cache / "envs"
        self.marker = self.cache / "last_good.json"
        self.smoke = smoke

    def git(self, *args, timeout=90, capture=False):
        return run(["git", "--git-dir", self.repo, *args], timeout=timeout,
                   capture=capture)

    def fetch(self):
        if not shutil.which("git"):
            raise RuntimeError("Git not installed. Install Git for Windows to enable updates.")
        self.cache.mkdir(parents=True, exist_ok=True)
        if not (self.repo / "HEAD").is_file():
            run(["git", "init", "--bare", self.repo], timeout=15, capture=True)
        # Fetch only; never push or touch the original installation.
        # The remote is fixed to the user's private repository.
        self.git("fetch", "--no-tags", "--depth=1", self.remote,
                 "refs/heads/" + BRANCH, timeout=90)
        sha = self.git("rev-parse", "FETCH_HEAD", capture=True).stdout.strip()
        if not SHA_PATTERN.fullmatch(sha):
            raise RuntimeError("Invalid Git revision")
        return sha

    def stage_source(self, sha):
        if not SHA_PATTERN.fullmatch(sha):
            raise ValueError("Invalid Git revision")
        dest = self.versions / sha
        if (dest / "main.py").is_file() and (dest / "requirements.txt").is_file():
            return dest
        self.versions.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="stage-", dir=self.versions) as temp:
            temp = Path(temp)
            archive = temp / "source.zip"
            staging = temp / "app"
            staging.mkdir()
            self.git("archive", "--format=zip", "--output=" + str(archive), sha)
            with zipfile.ZipFile(archive) as z:
                for entry in z.infolist():
                    target = (staging / entry.filename).resolve()
                    if not target.is_relative_to(staging) or "\\" in entry.filename:
                        raise RuntimeError("Unsafe archive path")
                    if ((entry.external_attr >> 16) & 0o170000) == 0o120000:
                        raise RuntimeError("Unexpected archive symlink")
                z.extractall(staging)
            if not (staging / "main.py").is_file() or not (staging / "requirements.txt").is_file():
                raise RuntimeError("Missing application files")
            # The destination name is a validated commit SHA in the managed cache.
            if dest.exists():
                raise RuntimeError("Existing incomplete version; remove the incomplete cache folder manually.")
            staging.rename(dest)
        return dest

    def env_python(self, req):
        path = self.envs / req
        return path / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

    def select_python(self, source):
        req = requirements_id(source)
        # Existing v0.2 environment is reused whenever requirements are unchanged.
        if req == requirements_id(self.root):
            return self.python
        # Changed dependencies are installed in a separate venv. A failed pip
        # install cannot alter the environment of the current working version.
        py = self.env_python(req)
        ready = py.parent.parent / ".still-ready"
        if not ready.is_file() or not py.is_file():
            log("Dependencies changed. Preparing an isolated Python environment...")
            venv = py.parent.parent
            venv.parent.mkdir(parents=True, exist_ok=True)
            if not py.is_file():
                run([self.python, "-m", "venv", venv], timeout=120)
            run([py, "-m", "pip", "install", "-r", source / "requirements.txt"],
                timeout=600)
            ready.write_text(req, encoding="utf-8")
        return py

    def previous(self):
        try:
            meta = json.loads(self.marker.read_text(encoding="utf-8"))
            sha = meta["sha"]
            if not SHA_PATTERN.fullmatch(sha):
                raise ValueError("Invalid revision")
            source = self.versions / sha
            req = requirements_id(source)
            py = self.python if req == requirements_id(self.root) else self.env_python(req)
            if (source / "main.py").is_file() and py.is_file():
                return source, py, sha
        except (OSError, ValueError, KeyError, TypeError):
            pass
        # Original app is never modified by the updater.
        return self.root, self.python, "bundled"

    def prepare(self, offline=False):
        fallback = self.previous()
        if offline:
            log("Offline launch: " + fallback[2][:12])
            return fallback
        try:
            log("Checking main branch...")
            sha = self.fetch()
            if sha == fallback[2]:
                log("Already up to date: " + sha[:12])
                return fallback
            source = self.stage_source(sha)
            py = self.select_python(source)
            self.smoke(source, py)
            self.cache.mkdir(parents=True, exist_ok=True)
            temp_marker = self.marker.with_suffix(".tmp")
            temp_marker.write_text(json.dumps({"sha":sha}), encoding="utf-8")
            temp_marker.replace(self.marker)
            log("Updated successfully: " + sha[:12])
            return source, py, sha
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            log("Update skipped: " + str(exc))
            log("Starting previous version: " + fallback[2][:12])
            return fallback

def occupied_port():
    try:
        with socket.create_connection(("127.0.0.1", 8000), timeout=.3):
            return True
    except OSError:
        return False

class LaunchLock:
    """Prevent a second shortcut from updating the app during measurement."""
    def __init__(self, root):
        self.path = root / ".still-cache" / "launch.lock"
        self.file = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file = self.path.open("a+b")
        self.file.seek(0, os.SEEK_END)
        if self.file.tell() == 0:
            self.file.write(b"0")
            self.file.flush()
        self.file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.file.close()
            self.file = None
            raise RuntimeError("Still is already running or updating.")
        return self

    def __exit__(self, *args):
        # Closing the file releases the OS lock, including after a crash.
        if self.file:
            self.file.close()

def main():
    parser = argparse.ArgumentParser(description="Still PPG auto updater")
    parser.add_argument("--offline", action="store_true", help="skip GitHub update")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    try:
        with LaunchLock(ROOT):
            if occupied_port():
                log("Port 8000 is already in use. Stop the existing app before updating.")
                return 1
            updater = Updater()
            source, py, sha = updater.prepare(offline=args.offline)
            # Every release points at the SAME existing local directory.
            env = {**os.environ, "PPG_DATA_DIR": str(ROOT/"data"),
                   "PPG_BUILD_COMMIT": sha, "PYTHONDONTWRITEBYTECODE": "1"}
            cmd = [str(py), str(source/"main.py")]
            if args.no_browser:
                cmd.append("--no-browser")
            log("Local data: " + env["PPG_DATA_DIR"])
            log("Launching " + sha[:12])
            try:
                return subprocess.call(cmd, cwd=source, env=env)
            except KeyboardInterrupt:
                return 0
    except RuntimeError as exc:
        log(str(exc))
        return 1

if __name__ == "__main__":
    sys.exit(main())
