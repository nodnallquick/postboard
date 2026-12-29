"""Build PostBoard.exe on Windows and verify it in an empty folder.

Pass a version such as 0.4.0 to also build PostBoard-Setup.exe with Inno Setup 6.
"""
import ctypes
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, urlopen

import truststore  # noqa: F401  The build must include it. See net.py.


def smoke_test(exe):
    base = "http://127.0.0.1:8765"
    with tempfile.TemporaryDirectory() as tmp:
        standalone = shutil.copy(exe, tmp)
        env = dict(os.environ, LANTERN_HOME=str(Path(tmp) / "User Data"))
        proc = subprocess.Popen([standalone, "--silent"], cwd=tmp, env=env)
        try:
            for _ in range(60):
                if proc.poll() is not None:
                    raise RuntimeError("PostBoard exited during startup")
                try:
                    with urlopen(base + "/", timeout=2) as response:
                        page = response.read().decode()
                    break
                except OSError:
                    time.sleep(0.5)
            else:
                raise TimeoutError("PostBoard did not start")
            # Every file the page loads must be inside the executable.
            for path in re.findall(r'(?:href|src)="(/[^"]+)"', page):
                with urlopen(base + path, timeout=5) as response:
                    assert response.read()
            token = re.search(r'"X-Lantern": "([a-f0-9]+)"', page)[1]

            def post(endpoint):
                headers = {"Origin": base, "X-Lantern": token}
                with urlopen(Request(base + endpoint, b"{}", headers), timeout=5) as r:
                    return json.load(r)

            assert post("/state")["rows"] == []
            # The button over Arena makes its window once its pictures load.
            assert ctypes.windll.user32.FindWindowW("PostBoardOverlay", None)
            second = subprocess.run([standalone, "--silent"], cwd=tmp, env=env, timeout=30)
            assert second.returncode == 0 and proc.poll() is None
            post("/stop")
            assert proc.wait(timeout=15) == 0
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def build_installer(version):
    iscc = shutil.which("iscc") or str(
        Path(os.environ["ProgramFiles(x86)"]) / "Inno Setup 6" / "ISCC.exe")
    subprocess.run([iscc, "/Qp", f"/DAppVersion={version}", "PostBoard.iss"], check=True)


if __name__ == "__main__":
    version = sys.argv[1] if len(sys.argv) > 1 else ""
    if version and not re.fullmatch(r"\d+\.\d+\.\d+", version):
        sys.exit("Version must look like 0.4.0")
    os.chdir(Path(__file__).resolve().parent)
    Path("build").mkdir(exist_ok=True)
    Path("build/version.txt").write_text(version, "utf-8")
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--onefile", "--windowed",
        "--name", "PostBoard", "--icon", "PostBoard.ico", "--noupx",
        "--add-data", "index.html:.", "--add-data", "styles.css:.",
        "--add-data", "ui.js:.", "--add-data", "Archivo.woff2:.",
        "--add-data", "PostBoard.svg:.", "--add-data", "Archivo-OFL.txt:.",
        "--add-data", "overlay.png:.",
        "--add-data", "build/version.txt:.", "app.py",
    ], check=True)
    smoke_test(Path("dist/PostBoard.exe").resolve())
    if version:
        build_installer(version)
