"""Check GitHub for a newer PostBoard and hand over to its installer."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from urllib.request import Request

from net import urlopen

REPO = "nodnallquick/postboard"
ASSET = "PostBoard-Setup.exe"
# The build test points this at a local server.
URL = os.getenv("POSTBOARD_UPDATE_URL", f"https://api.github.com/repos/{REPO}/releases/latest")
EVERY = 6 * 3600
RETRY = 3600
LIMIT = 200_000_000

lock = threading.Lock()
release = None  # The newer release, once a check finds one.
message = ""


def current():
    """The version of this build, or "" for source and local builds."""
    try:
        return (Path(__file__).resolve().with_name("version.txt")).read_text("utf-8").strip()
    except OSError:
        return ""


def number(tag):
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", tag)
    if not match:
        raise ValueError("Unexpected release version")
    return tuple(map(int, match.groups()))


def state():
    return dict(version=current(), latest=release["version"] if release else "",
                busy=lock.locked(), message=message)


def fetch(url, timeout):
    return urlopen(Request(url, headers={"User-Agent": "PostBoard"}), timeout=timeout)


def check():
    """Look for a newer release. Raises when GitHub can't be read."""
    global release, message
    if not current():
        raise ValueError("Update checks only run in released versions of PostBoard.")
    with fetch(URL, 15) as response:
        data = json.loads(response.read(3_000_000))
    found = None
    if number(data["tag_name"]) > number(current()):
        asset = next((a for a in data["assets"] if a["name"] == ASSET), None)
        # A release without an installer or checksum can't be installed safely.
        if asset and re.fullmatch(r"sha256:[0-9a-f]{64}", asset.get("digest") or ""):
            found = dict(version=data["tag_name"].lstrip("v"),
                         url=asset["browser_download_url"], sha256=asset["digest"][7:])
    release = found
    message = "" if found else "PostBoard is up to date."
    return state()


def watch():
    while current():
        try:
            check()
            time.sleep(EVERY)
        except Exception:  # Offline, rate limited or an odd reply: stay quiet and retry.
            time.sleep(RETRY)


def download(found, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    with fetch(found["url"], 60) as response, open(target, "wb") as out:
        while chunk := response.read(1 << 20):
            size += len(chunk)
            if size > LIMIT:
                raise ValueError("the download is too large")
            digest.update(chunk)
            out.write(chunk)
    if digest.hexdigest() != found["sha256"]:
        target.unlink()
        raise ValueError("the download did not match its checksum")


def child_env():
    # PyInstaller's own variables would reach the restarted PostBoard through
    # the installer and make it look for this copy's temporary files.
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("_PYI", "_MEI"))}


def launch(setup):
    if getattr(sys, "frozen", False):
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    # The installer stops this process, replaces it and starts the new one.
    return subprocess.run([str(setup), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
                          cwd=setup.parent, env=child_env()).returncode


def install(home, found):
    global message
    try:
        message = f"Downloading PostBoard {found['version']}…"
        setup = home / "Updates" / ASSET
        download(found, setup)
        message = f"Installing PostBoard {found['version']}…"
        code = launch(setup)
        # Only reached if the installer gave up before stopping PostBoard.
        raise ValueError(f"the installer stopped with code {code}")
    except Exception as error:
        message = f"Update failed: {error}. PostBoard is still on {current()}."
    finally:
        lock.release()


def start(home):
    if not release:
        raise ValueError("No update is available.")
    if os.name != "nt":
        raise ValueError("Updates install on Windows only.")
    if lock.acquire(blocking=False):
        threading.Thread(target=install, args=(home, release), daemon=True).start()
    return state()
