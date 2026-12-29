"""Build the portable Windows x64 release from the official CPython NuGet package."""
import hashlib
import io
from pathlib import Path
import urllib.request
import zipfile

VERSION = "3.14.11"
SHA256 = "8a4fa1ea5416120d30b6488ac4757cd0ccca3f132e3b7da22d696ccad30090ae"
URL = f"https://api.nuget.org/v3-flatcontainer/python/{VERSION}/python.{VERSION}.nupkg"


def build():
    with urllib.request.urlopen(URL, timeout=90) as response:
        payload = response.read()
    if hashlib.sha256(payload).hexdigest() != SHA256:
        raise ValueError("Unexpected Python runtime checksum")
    root = Path(__file__).resolve().parent
    with zipfile.ZipFile(io.BytesIO(payload)) as runtime, zipfile.ZipFile(
        "Lantern-Windows-x64.zip", "w", zipfile.ZIP_DEFLATED
    ) as out:
        out.write(root / "Start.bat", "Start.bat")
        for name in ("app.py", "core.py", "index.html"):
            out.write(root / name, "Lantern Files/" + name)
        for name in runtime.namelist():
            if name.startswith("tools/") and not name.endswith("/"):
                out.writestr("Lantern Files/runtime/" + name[6:], runtime.read(name))


if __name__ == "__main__":
    build()
