"""A small button over MTG Arena's menus that opens PostBoard. Hidden during matches.

It looks at which windows are open, and never touches the Arena program itself.
overlay.png holds its pictures; make_overlay.py draws them.
"""
import ctypes
import os
import re
import struct
import sys
import threading
import time
import webbrowser
import zlib
from ctypes import wintypes as w
from pathlib import Path

ARENA = "mtga.exe"
BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"}
SCALES = (1, 1.25, 1.5, 1.75, 2, 2.5, 3)
REST, WIDE, HEIGHT = 44, 164, 44  # At 100% scaling.
STATES = ("rest", "hover", "down")
# Low on the left: above Arena's friends icon, below the untapped.gg tabs.
DEFAULT = dict(on=True, side="left", y=0.9)
SUPPORTED = os.name == "nt"

# WM_, WS_ and the rest of the Win32 names used below.
DESTROY, CLOSE, TIMER, SETCURSOR, NOACTIVATE = 0x2, 0x10, 0x113, 0x20, 0x21
MOVE, DOWN, UP, LEAVE, LOST = 0x200, 0x201, 0x202, 0x2A3, 0x215


def pictures(data):
    """Pixel rows of overlay.png, which make_overlay.py saves without filters."""
    at, body, width = 8, b"", 0
    while at < len(data):
        size, kind = struct.unpack(">I4s", data[at:at + 8])
        chunk = data[at + 8:at + 8 + size]
        if kind == b"IHDR":
            width = struct.unpack(">I", chunk[:4])[0]
        elif kind == b"IDAT":
            body += chunk
        at += size + 12
    raw, stride = zlib.decompress(body), width * 4 + 1
    return [raw[i + 1:i + stride] for i in range(0, len(raw), stride)]


def spot(scale, side, state):
    """Where a picture is in overlay.png: x, y, width, height."""
    y = sum(round(HEIGHT * s) for s in SCALES[:SCALES.index(scale)])
    x = 0
    for a in ("left", "right"):
        for b in STATES:
            wide = round((REST if b == "rest" else WIDE) * scale)
            if (a, b) == (side, state):
                return x, y, wide, round(HEIGHT * scale)
            x += wide
    raise ValueError("Unknown picture")


def pixels(rows, scale, side, state):
    """One picture as the premultiplied BGRA that Windows draws."""
    x, y, wide, high = spot(scale, side, state)
    out = bytearray()
    for row in rows[y:y + high]:
        for i in range(x * 4, (x + wide) * 4, 4):
            r, g, b, a = row[i:i + 4]
            out += bytes((b * a // 255, g * a // 255, r * a // 255, a))
    return bytes(out), wide, high


def nearest_scale(dpi):
    return min(SCALES, key=lambda s: abs(s - dpi / 96))


def place(area, side, y, wide, high):
    """Top left corner for a button on one edge of Arena's area."""
    left, top, right, bottom = area
    return (left if side == "left" else right - wide,
            top + round(max(0, bottom - top - high) * y))


def dropped(area, x, top, high):
    """The edge and height a drag ended nearest to."""
    left, upper, right, bottom = area
    room = max(1, bottom - upper - high)
    return ("left" if x < (left + right) / 2 else "right",
            round(min(1, max(0, (top - upper) / room)), 4))


# The dashboard titles itself "<page> · PostBoard", then the browser adds its own
# name. Other sites have pages about PostBoard, so nothing may come in between.
TITLE = re.compile(r" · PostBoard( and \d+ more pages?)?( [-—] (Google Chrome|Mozilla Firefox|Brave|Opera|Vivaldi)"
                   r"|( [-—] [^-—]+)? [-—] Microsoft\W*Edge)")


def dashboard(title, program):
    return program in BROWSERS and bool(TITLE.search(title))


# What Arena writes to its log as a match starts or is rejoined, and as it goes
# back to the menus. Starting a match logs no scene change, and the match's own
# completed marker comes while the result is still on screen.
STARTS = (b"Connecting to matchId ", b"MatchGameRoomStateType_Playing")
ENDS = (b"Client.SceneChange ",)
LONGEST = max(map(len, STARTS + ENDS))


class Matches:
    """Follows Arena's newest log to tell whether a match is being played."""

    def __init__(self, folder):
        self.folder = folder  # Gives the MTGA_Data folder, or None before setup.
        self.playing = False
        self.path, self.at, self.tail = None, 0, b""

    def check(self):
        folder = self.folder()
        logs = list((Path(folder) / "Logs").rglob("UTC_Log*.log")) if folder else []
        path = max(logs, key=lambda p: p.stat().st_mtime, default=None)
        if path != self.path or path and path.stat().st_size < self.at:
            self.path, self.at, self.tail, self.playing = path, 0, b"", False
        if not path:
            return
        with open(path, "rb") as f:
            f.seek(self.at)
            while new := f.read(1 << 22):
                self.at += len(new)
                text = self.tail + new
                started = max(map(text.rfind, STARTS))
                ended = max(map(text.rfind, ENDS))
                if started != ended:  # Both are -1 when nothing changed.
                    self.playing = started > ended
                # A marker can be cut in two by the end of a read.
                self.tail = text[-LONGEST:]

    def watch(self):
        while True:
            try:
                self.check()
            except OSError:
                pass  # Arena may be replacing its log.
            time.sleep(1)


class Overlay:
    """The button's window. Everything here runs on its own thread."""

    def __init__(self, url, settings, save, opened, playing):
        self.url, self.settings, self.save, self.opened = url, settings, save, opened
        self.playing = playing
        self.hwnd = None
        self.area = self.scale = self.drawn = None
        self.hover = self.down = self.dragging = self.shown = False
        self.cache, self.programs = {}, {}
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def stop(self):
        self.ready.wait(2)
        if self.hwnd:
            self.user.PostMessageW(self.hwnd, CLOSE, 0, 0)
        self.thread.join(2)

    def run(self):
        try:
            self.create()
            self.ready.set()
            msg = w.MSG()
            while self.user.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                self.user.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            pass  # Tracking matters more than this button.
        finally:
            self.ready.set()

    def api(self):
        # Private copies, so these signatures don't affect other ctypes users.
        user = self.user = ctypes.WinDLL("user32", use_last_error=True)
        gdi = self.gdi = ctypes.WinDLL("gdi32")
        kernel = self.kernel = ctypes.WinDLL("kernel32")
        ptr, integer = ctypes.c_void_p, ctypes.c_int
        self.PROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        self.ENUM = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        for lib, name, result, *args in (
            (user, "DefWindowProcW", ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM),
            (user, "RegisterClassW", w.ATOM, ptr),
            (user, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, integer,
             integer, integer, integer, w.HWND, w.HMENU, w.HINSTANCE, ptr),
            (user, "GetMessageW", integer, ptr, w.HWND, w.UINT, w.UINT),
            (user, "DispatchMessageW", ctypes.c_ssize_t, ptr),
            (user, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM),
            (user, "PostQuitMessage", None, integer),
            (user, "DestroyWindow", w.BOOL, w.HWND),
            (user, "SetTimer", ptr, w.HWND, ptr, w.UINT, ptr),
            (user, "ShowWindow", w.BOOL, w.HWND, integer),
            (user, "SetWindowPos", w.BOOL, w.HWND, w.HWND, integer, integer, integer, integer, w.UINT),
            (user, "UpdateLayeredWindow", w.BOOL, w.HWND, w.HDC, ptr, ptr, w.HDC, ptr,
             w.DWORD, ptr, w.DWORD),
            (user, "GetForegroundWindow", w.HWND),
            (user, "SetForegroundWindow", w.BOOL, w.HWND),
            (user, "SwitchToThisWindow", None, w.HWND, w.BOOL),
            (user, "IsIconic", w.BOOL, w.HWND),
            (user, "IsWindowVisible", w.BOOL, w.HWND),
            (user, "GetClientRect", w.BOOL, w.HWND, ptr),
            (user, "ClientToScreen", w.BOOL, w.HWND, ptr),
            (user, "GetCursorPos", w.BOOL, ptr),
            (user, "GetWindowThreadProcessId", w.DWORD, w.HWND, ptr),
            (user, "GetWindowTextW", integer, w.HWND, w.LPWSTR, integer),
            (user, "EnumWindows", w.BOOL, self.ENUM, w.LPARAM),
            (user, "MonitorFromWindow", ptr, w.HWND, w.DWORD),
            (user, "SetCapture", w.HWND, w.HWND),
            (user, "ReleaseCapture", w.BOOL),
            (user, "TrackMouseEvent", w.BOOL, ptr),
            (user, "LoadCursorW", ptr, w.HINSTANCE, ptr),
            (user, "SetCursor", ptr, ptr),
            (user, "GetDC", w.HDC, w.HWND),
            (user, "ReleaseDC", integer, w.HWND, w.HDC),
            (gdi, "CreateCompatibleDC", w.HDC, w.HDC),
            (gdi, "CreateDIBSection", w.HBITMAP, w.HDC, ptr, w.UINT, ptr, w.HANDLE, w.DWORD),
            (gdi, "SelectObject", w.HGDIOBJ, w.HDC, w.HGDIOBJ),
            (gdi, "DeleteObject", w.BOOL, w.HGDIOBJ),
            (gdi, "DeleteDC", w.BOOL, w.HDC),
            (kernel, "GetModuleHandleW", w.HMODULE, w.LPCWSTR),
            (kernel, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD),
            (kernel, "QueryFullProcessImageNameW", w.BOOL, w.HANDLE, w.DWORD, w.LPWSTR, ptr),
            (kernel, "CloseHandle", w.BOOL, w.HANDLE),
        ):
            call = getattr(lib, name)
            call.restype, call.argtypes = result, args

    def create(self):
        self.api()
        # Work in real pixels whatever the display scaling, on this thread only.
        aware = getattr(self.user, "SetThreadDpiAwarenessContext", None)
        if aware:
            aware.restype, aware.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
            aware(ctypes.c_void_p(-4)) or aware(ctypes.c_void_p(-3))
        self.rows = pictures(Path(__file__).resolve().with_name("overlay.png").read_bytes())

        class WNDCLASS(ctypes.Structure):
            _fields_ = [("style", w.UINT), ("proc", self.PROC), ("a", ctypes.c_int),
                        ("b", ctypes.c_int), ("instance", w.HINSTANCE), ("icon", w.HICON),
                        ("cursor", w.HANDLE), ("brush", w.HBRUSH), ("menu", w.LPCWSTR),
                        ("name", w.LPCWSTR)]

        self.proc = self.PROC(self.handle)  # Kept, or Python would free it.
        self.hand = self.user.LoadCursorW(None, 32649)
        module = self.kernel.GetModuleHandleW(None)
        kind = WNDCLASS(proc=self.proc, instance=module, name="PostBoardOverlay")
        if not self.user.RegisterClassW(ctypes.byref(kind)):
            raise OSError("RegisterClass")
        # Topmost, layered, not in the taskbar, and never takes focus from Arena.
        self.hwnd = self.user.CreateWindowExW(
            0x8 | 0x80 | 0x80000 | 0x08000000, "PostBoardOverlay", "Open PostBoard",
            0x80000000, 0, 0, 0, 0, None, None, module, None)
        if not self.hwnd:
            raise OSError("CreateWindow")
        self.user.SetTimer(self.hwnd, 1, 250, None)

    def program(self, hwnd):
        pid = w.DWORD()
        self.user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        key = (hwnd, pid.value)
        if key not in self.programs:
            name = ""
            process = self.kernel.OpenProcess(0x1000, False, pid.value)
            if process:
                text, size = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
                if self.kernel.QueryFullProcessImageNameW(process, 0, text, ctypes.byref(size)):
                    name = text.value.rsplit("\\", 1)[-1].lower()
                self.kernel.CloseHandle(process)
            if len(self.programs) > 200:
                self.programs.clear()
            self.programs[key] = name
        return self.programs[key]

    def arena(self):
        """Arena's drawing area on screen while it is in front, or None."""
        front = self.user.GetForegroundWindow()
        if not front or self.program(front) != ARENA or self.user.IsIconic(front):
            return None
        box, corner = w.RECT(), w.POINT()
        self.user.GetClientRect(front, ctypes.byref(box))
        self.user.ClientToScreen(front, ctypes.byref(corner))
        if box.right < 400 or box.bottom < 300:  # Still starting.
            return None
        dpi = w.UINT(96)
        try:
            monitor = self.user.MonitorFromWindow(front, 2)
            ctypes.WinDLL("shcore").GetDpiForMonitor(
                ctypes.c_void_p(monitor), 0, ctypes.byref(dpi), ctypes.byref(w.UINT()))
        except OSError:
            pass
        self.scale = nearest_scale(dpi.value)
        return corner.x, corner.y, corner.x + box.right, corner.y + box.bottom

    def tick(self):
        if self.down:
            return
        self.area = self.arena() if self.settings["on"] and not self.playing() else None
        if self.area:
            self.draw()
        elif self.shown:
            self.user.ShowWindow(self.hwnd, 0)
            self.shown = self.hover = False
            self.drawn = None

    def draw(self):
        state = "down" if self.down else "hover" if self.hover else "rest"
        side = self.settings["side"]
        key = (self.scale, side, state)
        if key not in self.cache:
            self.cache[key] = pixels(self.rows, *key)
        data, wide, high = self.cache[key]
        x, y = place(self.area, side, self.settings["y"], wide, high)
        if self.drawn != (key, x, y):
            self.paint(data, wide, high, x, y)
            self.drawn = (key, x, y)
        # Shown without focus, and above Arena even if it went full screen since.
        self.user.SetWindowPos(self.hwnd, w.HWND(-1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10 | 0x40)
        self.shown = True

    def paint(self, data, wide, high, x, y):
        header = ctypes.create_string_buffer(
            struct.pack("<IiiHHIIiiII", 40, wide, -high, 1, 32, 0, 0, 0, 0, 0, 0))
        screen = self.user.GetDC(None)
        memory = self.gdi.CreateCompatibleDC(screen)
        bits = ctypes.c_void_p()
        bitmap = self.gdi.CreateDIBSection(memory, header, 0, ctypes.byref(bits), None, 0)
        try:
            if not bitmap:
                return
            ctypes.memmove(bits, data, len(data))
            old = self.gdi.SelectObject(memory, bitmap)
            blend = (ctypes.c_ubyte * 4)(0, 0, 255, 1)
            self.user.UpdateLayeredWindow(
                self.hwnd, screen, ctypes.byref(w.POINT(x, y)), ctypes.byref(w.SIZE(wide, high)),
                memory, ctypes.byref(w.POINT(0, 0)), 0, blend, 2)
            self.gdi.SelectObject(memory, old)
        finally:
            self.gdi.DeleteObject(bitmap)
            self.gdi.DeleteDC(memory)
            self.user.ReleaseDC(None, screen)

    def handle(self, hwnd, message, wparam, lparam):
        try:
            done = self.respond(hwnd, message)
        except Exception:
            done = None
        return self.user.DefWindowProcW(hwnd, message, wparam, lparam) if done is None else done

    def respond(self, hwnd, message):
        if message == TIMER:
            self.tick()
        elif message == NOACTIVATE:
            return 3
        elif message == SETCURSOR:
            self.user.SetCursor(self.hand)
            return 1
        elif message == CLOSE:
            self.user.DestroyWindow(hwnd)
        elif message == DESTROY:
            self.user.PostQuitMessage(0)
        elif self.area is None:
            return None
        elif message == MOVE:
            self.moved(hwnd)
        elif message == LEAVE and not self.down:
            self.hover = False
            self.draw()
        elif message == DOWN:
            self.start, self.down, self.dragging = self.cursor(), True, False
            _, top = place(self.area, "left", self.settings["y"], 0, round(HEIGHT * self.scale))
            self.grip = self.start[1] - top
            self.user.SetCapture(hwnd)
            self.draw()
        elif message in (UP, LOST) and self.down:
            clicked = message == UP and not self.dragging and self.inside()
            dragged, self.down, self.dragging = self.dragging, False, False
            self.user.ReleaseCapture()
            self.hover = self.inside()
            self.draw()
            if dragged:
                self.save(self.settings)
            if clicked:
                self.open()
        else:
            return None
        return 0

    def cursor(self):
        p = w.POINT()
        self.user.GetCursorPos(ctypes.byref(p))
        return p.x, p.y

    def inside(self):
        _, x, y = self.drawn
        _, wide, high = self.cache[self.drawn[0]]
        a, b = self.cursor()
        return x <= a < x + wide and y <= b < y + high

    def moved(self, hwnd):
        x, y = self.cursor()
        if self.down:
            if max(abs(x - self.start[0]), abs(y - self.start[1])) > 6 * self.scale:
                self.dragging = True
            if self.dragging:
                side, at = dropped(self.area, x, y - self.grip, round(HEIGHT * self.scale))
                self.settings.update(side=side, y=at)
                self.draw()
        elif not self.hover:
            class TRACK(ctypes.Structure):
                _fields_ = [("size", w.DWORD), ("flags", w.DWORD), ("hwnd", w.HWND),
                            ("time", w.DWORD)]

            track = TRACK(ctypes.sizeof(TRACK), 2, hwnd, 0)
            self.user.TrackMouseEvent(ctypes.byref(track))
            self.hover = True
            self.draw()

    def open(self):
        # A tab from before a restart no longer works, so only trust one that
        # has talked to this PostBoard.
        found = self.find() if self.opened() else None
        if found:
            self.front(found)
        threading.Thread(target=self.follow, args=(found,), daemon=True).start()

    def follow(self, found):
        """Open a tab unless one came forward, and see that it isn't left behind Arena."""
        if found:
            time.sleep(0.4)
            if self.user.GetForegroundWindow() == found:
                return
        webbrowser.open(self.url)
        for _ in range(20):
            time.sleep(0.25)
            now = self.user.GetForegroundWindow()
            if now and self.program(now) != ARENA:
                return
            found = self.find()
            if found:
                self.front(found)

    def find(self):
        """A browser window with the dashboard as its open tab."""
        found = []

        def look(hwnd, _):
            text = ctypes.create_unicode_buffer(512)
            if self.user.IsWindowVisible(hwnd) and self.user.GetWindowTextW(hwnd, text, 512):
                if "PostBoard" in text.value and dashboard(text.value, self.program(hwnd)):
                    found.append(hwnd)
                    return False
            return True

        self.user.EnumWindows(self.ENUM(look), 0)
        return found[0] if found else None

    def front(self, hwnd):
        if self.user.IsIconic(hwnd):
            self.user.ShowWindow(hwnd, 9)
        if not self.user.SetForegroundWindow(hwnd) or self.user.GetForegroundWindow() != hwnd:
            self.user.SwitchToThisWindow(hwnd, True)  # As Alt+Tab does.


def start(url, settings, save, opened, folder):
    if not SUPPORTED:
        return None
    matches = Matches(folder)
    threading.Thread(target=matches.watch, daemon=True).start()
    return Overlay(url, settings, save, opened, lambda: matches.playing)
