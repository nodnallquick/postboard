"""Install, update and remove PostBoard on a disposable Windows machine.

Usage: python check_installer.py VERSION OLD_EXE
Refuses to run where PostBoard is already installed.
"""
import hashlib
import http.server
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import Request, urlopen
import winreg

BASE = "http://127.0.0.1:8765"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "PostBoard"
EXE = APP / "PostBoard.exe"
SETUP = Path("dist/PostBoard-Setup.exe").resolve()


def until(what, probe, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if value := probe():
                return value
        except OSError:
            pass
        time.sleep(0.5)
    raise TimeoutError(what)


def token():
    with urlopen(BASE + "/", timeout=3) as r:
        return re.search(r'"X-Lantern": "([a-f0-9]+)"', r.read().decode())[1]


def post(path):
    headers = {"Origin": BASE, "X-Lantern": token()}
    with urlopen(Request(BASE + path, b"{}", headers), timeout=10) as r:
        return json.load(r)


def processes():
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-Process PostBoard -ErrorAction SilentlyContinue | ForEach-Object Path"],
        capture_output=True, text=True).stdout
    return {Path(p) for p in out.split("\n") if p.strip()}


def setup(log):
    code = subprocess.run([str(SETUP), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                           f"/LOG={log}"], timeout=180).returncode
    if code:
        print(Path(log).read_text("utf-8-sig", errors="replace"))
        raise SystemExit(f"Installer failed with {code}")


def main(version, old_exe):
    assert not EXE.exists(), "PostBoard is already installed here"
    tmp = Path(tempfile.mkdtemp())
    log = tmp / "setup.log"
    os.environ["LANTERN_HOME"] = str(tmp / "User Data")

    # A pretend release, so the installed app can update itself with this build.
    installer = SETUP.read_bytes()
    release = json.dumps(dict(tag_name="v99.0.0", assets=[dict(
        name=SETUP.name, browser_download_url="http://127.0.0.1:8799/setup",
        digest="sha256:" + hashlib.sha256(installer).hexdigest())])).encode()

    class Releases(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            body = installer if self.path == "/setup" else release
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    releases = http.server.ThreadingHTTPServer(("127.0.0.1", 8799), Releases)
    threading.Thread(target=releases.serve_forever, daemon=True).start()
    os.environ["POSTBOARD_UPDATE_URL"] = "http://127.0.0.1:8799/latest"

    # 1. The previous release is running from a download folder.
    downloads = tmp / "My Downloads"
    downloads.mkdir()
    old = subprocess.Popen([shutil.copy(old_exe, downloads / "PostBoard.exe"), "--silent"])
    first = until("old version to start", token)
    database = tmp / "User Data" / "matches.sqlite"
    db = sqlite3.connect(database)
    db.execute("insert into settings values('marker','1')")
    db.commit()
    db.close()

    # 2. Installing closes it and starts the installed copy.
    setup(log)
    assert old.wait(20) == 0, "The old copy was killed instead of closing"
    second = until("installed version to start", token)
    assert second != first and processes() == {EXE}, processes()
    print("installed over a running copy")

    # 3. The installed copy finds a release and updates itself.
    state = until("update check", lambda: (s := post("/updates"))["latest"] and s)
    assert state["version"] == version and state["latest"] == "99.0.0", state
    post("/update")
    until("restart after the update", lambda: token() != second, 120)
    assert processes() == {EXE}, processes()
    assert post("/updates")["version"] == version
    print("updated itself and restarted")

    # 4. Updating a stopped copy leaves it stopped.
    post("/stop")
    until("PostBoard to stop", lambda: not processes())
    setup(log)
    time.sleep(5)
    assert not processes(), "A stopped PostBoard was started"
    print("left a stopped copy stopped")

    # 5. Uninstalling a running copy removes everything but the history.
    subprocess.Popen([str(EXE), "--silent"])
    until("PostBoard to start", token)
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, "PostBoard", 0, winreg.REG_SZ, f'"{EXE}" --silent')
    subprocess.run([str(APP / "unins000.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES"], check=True)
    until("uninstall", lambda: not EXE.exists() and not processes())
    time.sleep(2)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as k:
        try:
            winreg.QueryValueEx(k, "PostBoard")
            raise SystemExit("The sign-in entry was left behind")
        except FileNotFoundError:
            pass
    db = sqlite3.connect(database)
    assert db.execute("select v from settings where k='marker'").fetchone() == ("1",)
    db.close()
    print("uninstalled and kept the match history")


if __name__ == "__main__":
    main(*sys.argv[1:])
