"""Build PostBoard.exe on Windows and verify it in an empty folder."""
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
            assert "Set up PostBoard" in page
            token = re.search(r'"X-Lantern": "([a-f0-9]+)"', page)[1]

            def post(endpoint):
                headers = {"Origin": base, "X-Lantern": token}
                with urlopen(Request(base + endpoint, b"{}", headers), timeout=5) as r:
                    return json.load(r)

            assert post("/state")["rows"] == []
            second = subprocess.run([standalone, "--silent"], cwd=tmp, env=env, timeout=30)
            assert second.returncode == 0 and proc.poll() is None
            post("/stop")
            assert proc.wait(timeout=15) == 0
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    os.chdir(Path(__file__).resolve().parent)
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--onefile", "--windowed",
        "--name", "PostBoard", "--icon", "PostBoard.ico", "--noupx",
        "--add-data", "index.html:.", "--add-data", "PostBoard.svg:.", "app.py",
    ], check=True)
    smoke_test(Path("dist/PostBoard.exe").resolve())
