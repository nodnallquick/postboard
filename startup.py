"""Opt-in start at Windows sign-in, using the current user's Run key."""
from pathlib import Path
import os
import sys

try:
    import winreg
except ImportError:  # Not Windows
    winreg = None

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
# Windows records entries switched off in Task Manager or Settings here.
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
NAME = "PostBoard"
LIMIT = 260  # Windows ignores longer Run commands.


def command():
    if getattr(sys, "frozen", False):
        parts = [sys.executable]
    else:
        python = Path(sys.executable)
        windowless = python.with_name("pythonw.exe")
        script = Path(__file__).resolve().with_name("app.py")
        parts = [windowless if windowless.exists() else python, script]
    return " ".join(f'"{p}"' for p in parts) + " --silent"


def read(key):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, NAME)[0]
    except FileNotFoundError:
        return None


def state():
    if not winreg:
        return dict(supported=False, on=False, blocked=False)
    try:
        approved = read(APPROVED)
        return dict(
            supported=True,
            on=read(RUN) is not None,
            # An odd first byte means the user switched the entry off in Windows.
            blocked=isinstance(approved, bytes) and bool(approved) and approved[0] % 2 == 1,
        )
    except OSError:
        return dict(supported=False, on=False, blocked=False)


def enable():
    if not winreg:
        raise ValueError("Starting at sign-in is only available on Windows.")
    line = command()
    if len(line) > LIMIT:
        raise ValueError("The path to PostBoard is too long for Windows startup. Move it to a shorter folder and try again.")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, NAME, 0, winreg.REG_SZ, line)


def disable():
    if not winreg:
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, NAME)
    except FileNotFoundError:
        pass


def repair():
    """Point an existing entry at this copy after an update or a moved file."""
    if winreg:
        current = read(RUN)
        if current is not None and current != command():
            enable()
