"""Share matches through folders a group keeps in sync, such as Google Drive.

Each player writes one file to the folder and reads everyone else's. PostBoard
never signs in anywhere: the drive's own app does the syncing.
"""
import gzip
import json
import os
import re
import uuid
import zlib
from pathlib import Path

NAME = re.compile(r"PostBoard-.*-([0-9a-f]{12})\.postboard")
LIMIT = 400_000_000  # Unpacked size, so a bad file can't fill memory.


def folder(text):
    path = Path(text.strip().strip('"'))
    if not path.is_absolute():
        raise ValueError("Paste the full path to the shared folder from File Explorer.")
    if not path.is_dir():
        raise ValueError("PostBoard can't open that folder. Check the path, and that your drive app is running.")
    return path


def file_name(name, ident):
    return f"PostBoard-{re.sub(r'[^A-Za-z0-9 _-]', '', name).strip()[:40]}-{ident}.postboard"


def mine(path, ident):
    return [p for p in path.glob("PostBoard-*.postboard") if (NAME.fullmatch(p.name) or [0, 0])[1] == ident]


def write(path, name, ident, data):
    """Replace this player's file in one step, so nobody reads half of it."""
    target = path / file_name(name, ident)
    part = path / f".{ident}-{uuid.uuid4().hex[:6]}.part"
    try:
        part.write_bytes(gzip.compress(json.dumps(data, separators=(",", ":")).encode(), 6))
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
    for old in mine(path, ident):
        if old != target:  # The player changed their name.
            old.unlink(missing_ok=True)


def remove(path, ident):
    for old in mine(path, ident):
        old.unlink(missing_ok=True)


def others(path, ident):
    """Yield (sender, file, signature) for every other player's file."""
    for p in sorted(path.glob("PostBoard-*.postboard")):
        match = NAME.fullmatch(p.name)
        if match and match[1] != ident:
            info = p.stat()
            yield match[1], p, [info.st_size, info.st_mtime_ns]


def read(p):
    try:
        with gzip.open(p) as f:
            raw = f.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError
        data = json.loads(raw)
        if data["version"] != 1 or type(data["matches"]) != list or type(data["name"]) != str:
            raise ValueError
        return data
    except (OSError, EOFError, zlib.error, ValueError, KeyError, TypeError):
        # Usually a file still syncing. It is read again once it changes or next time.
        raise ValueError(f"{p.name} can't be read yet")
