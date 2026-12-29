"""Try the button over a pretend Arena window on a disposable Windows machine.

Usage: python check_overlay.py PICTURE_FOLDER
Moves the mouse and saves screenshots. Needs Pillow.
"""
import ctypes
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

from PIL import ImageGrab

import overlay

WINDOW = """
import ctypes, sys, tkinter
root = tkinter.Tk()
root.withdraw()
root.title(sys.argv[1])
root.configure(bg=sys.argv[2])
root.geometry("1000x640+0+0")
root.bind("<Button>", lambda e: print("click", flush=True))
root.update()
if sys.argv[3:]:  # Show it at the back, without taking focus.
    user, frame = ctypes.windll.user32, ctypes.c_void_p(int(root.wm_frame(), 16))
    user.SetWindowPos(frame, ctypes.c_void_p(1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10 | 0x40)
else:
    root.deiconify()
    root.after(300, root.focus_force)
root.mainloop()
"""


def until(what, probe):
    for _ in range(60):
        if value := probe():
            return value
        time.sleep(0.25)
    raise SystemExit("Timed out: " + what)


def window(program, title, color, *behind):
    return subprocess.Popen([program, "-c", WINDOW, title, color, *behind], stdout=subprocess.PIPE, text=True)


def main(folder):
    out = Path(folder)
    out.mkdir(exist_ok=True)
    user = ctypes.windll.user32
    user.SetProcessDPIAware()
    # A copy beside Python's own files, so it can run under Arena's name.
    program = Path(sys.executable).with_name("MTGA.exe")
    shutil.copy(sys.executable, program)
    browser = program.with_name("chrome.exe")
    shutil.copy(sys.executable, browser)
    data = Path(tempfile.mkdtemp())
    (data / "Logs").mkdir()
    log = data / "Logs" / "UTC_Log - test.log"
    settings, saved, opened = dict(overlay.DEFAULT), [], []
    started = []

    def snap(name):
        time.sleep(0.5)
        image = ImageGrab.grab(include_layered_windows=True).convert("RGB")
        image.save(out / (name + ".png"))
        if not button.drawn:
            return
        # What is on screen must be the button's own picture.
        key, x, y = button.drawn
        data, wide, high = button.cache[key]
        solid = [i for i in range(wide * high) if data[i * 4 + 3] == 255]
        same = sum(max(abs(a - b) for a, b in zip(image.getpixel((x + i % wide, y + i // wide)),
                                                  data[i * 4:i * 4 + 3][::-1])) < 4 for i in solid)
        print(name, key, f"{same} of {len(solid)} pixels match")
        assert len(solid) > wide * high * 0.9 and same > len(solid) * 0.98, "Drawn wrong"

    def visible():
        return bool(user.IsWindowVisible(button.hwnd))

    def mouse(x, y, *flags):
        user.SetCursorPos(x, y)
        time.sleep(0.4)
        for flag in flags:
            user.mouse_event(flag, 0, 0, 0, 0)
            time.sleep(0.2)

    def front():
        return button.program(user.GetForegroundWindow())

    page = []

    def open_page(url):
        opened.append(url)
        if page:  # A browser that opens the page without coming forward.
            started.append(window(browser, page[0], "#121a2d", "behind"))

    def click():
        _, x, y = button.drawn
        mouse(x + 20, y + 20, 0x2, 0x4)

    with patch.object(overlay.webbrowser, "open", open_page):
        button = overlay.start("http://127.0.0.1:8765/", settings, lambda x: saved.append(dict(x)),
                               lambda: True, lambda: str(data))
        try:
            time.sleep(1)
            assert button.thread.is_alive() and not visible(), "Shown without Arena"
            arena = window(program, "MTGA", "#59633f")
            started.append(arena)
            until("the button to appear over Arena", visible)
            assert front() == overlay.ARENA, "The button took focus"
            arena_window = user.GetForegroundWindow()
            snap("1-rest")

            key, x, y = button.drawn
            wide, high = button.cache[key][1:]
            mouse(x + wide // 2, y + high // 2)
            until("the label", lambda: button.hover and button.drawn[0][2] == "hover")
            snap("2-hover")
            mouse(x + wide // 2, y + high // 2, 0x2, 0x4)
            until("the click to open PostBoard", lambda: opened)
            assert opened == ["http://127.0.0.1:8765/"] and not saved, (opened, saved)
            assert front() == overlay.ARENA, "The click took focus"

            mouse(x + wide // 2, y + high // 2, 0x2)
            mouse(button.area[2] - 40, y - 200, 0x4)
            until("the drag to be saved", lambda: saved)
            assert saved[-1]["side"] == "right" and 0 < saved[-1]["y"] < 1, saved
            assert len(opened) == 1, "A drag opened PostBoard"
            mouse(400, 100)
            until("the label to close", lambda: button.drawn[0][2] == "rest")
            snap("3-moved")

            other = window(sys.executable, "Another program", "#444444")
            started.append(other)
            until("the button to hide behind another program", lambda: not visible())
            snap("4-hidden")
            other.kill()
            until("the button to return", visible)

            log.write_bytes(b"[UnityCrossThreadLogger]Connecting to matchId x\n")
            until("the button to hide during a match", lambda: not visible())
            snap("5-match")
            with open(log, "ab") as f:
                f.write(b'[UnityCrossThreadLogger]Client.SceneChange {"toSceneName":"Home"}\n')
            until("the button to return after the match", visible)

            # Another site's page about PostBoard is not the dashboard.
            decoy = window(browser, "PostBoard - Claude Code - Google Chrome", "#777777", "behind")
            started.append(decoy)
            until("the look-alike page", lambda: user.FindWindowW(None, "PostBoard - Claude Code - Google Chrome"))
            time.sleep(0.5)
            assert front() == overlay.ARENA and visible(), "The look-alike took focus"
            page.append("Decks \u00b7 PostBoard - Google Chrome")
            click()
            until("the page to come in front of Arena", lambda: front() == "chrome.exe")
            shown = button.find()
            assert len(opened) == 2 and user.GetForegroundWindow() == shown, "Wrong window came forward"
            print("opened the page in front of Arena")

            user.SwitchToThisWindow(arena_window, True)
            until("Arena to return", visible)
            click()
            until("the open page to come back", lambda: user.GetForegroundWindow() == shown)
            time.sleep(1)
            assert len(opened) == 2, "Opened a second tab"
            print("brought back the page already open")
            user.SwitchToThisWindow(arena_window, True)
            until("Arena to return again", visible)

            settings["on"] = False
            until("the button to turn off", lambda: not visible())
            settings["on"] = True
            until("the button to turn on", visible)
            arena.kill()
            until("the button to go when Arena closes", lambda: not visible())
            assert "click" not in arena.stdout.read(), "A click reached Arena too"
        finally:
            button.stop()
            for p in started:
                p.kill()
                p.wait()
            program.unlink()
            browser.unlink()
    assert not button.thread.is_alive(), "The button did not stop"
    print("The button works over Arena's window")


if __name__ == "__main__":
    main(sys.argv[1])
