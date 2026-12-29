"""Draw overlay.png, the button overlay.py shows over Arena.

Only needed after changing its look. Needs Pillow and the path to Chrome or
Chromium: python make_overlay.py CHROME
Colors match the tokens in styles.css.
"""
import base64
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zlib

from overlay import HEIGHT, REST, SCALES, STATES, WIDE, spot

HERE = Path(__file__).resolve().parent
FONT = base64.b64encode((HERE / "Archivo.woff2").read_bytes()).decode()
MARK = (HERE / "PostBoard.svg").read_text("utf-8")
# The three cards without the app icon's tile, which the button itself replaces.
CARDS = MARK[MARK.index("<defs>"):MARK.index("<rect")] + MARK[MARK.index("<g "):]

CSS = f"""
@font-face {{ font-family: Archivo; font-weight: 100 900; font-stretch: 62% 125%;
  src: url(data:font/woff2;base64,{FONT}) }}
* {{ box-sizing: border-box; margin: 0 }}
body {{ display: flex; align-items: flex-start }}
div {{ flex: none; height: {HEIGHT}px; display: flex; align-items: center;
  color: #eef1f7; background: #121a2d; border: 1px solid #6478a3; font: 600 14px Archivo;
  white-space: nowrap }}
.left {{ border-left: 0; border-radius: 0 6px 6px 0 }}
.right {{ border-right: 0; border-radius: 6px 0 0 6px; flex-direction: row-reverse }}
.rest {{ width: {REST}px }} .hover, .down {{ width: {WIDE}px }}
.hover {{ background: #24324f }} .down {{ background: #0c1222 }}
svg {{ width: 32px; height: 32px; margin: 0 6px; flex: none }}
.rest span {{ display: none }}
"""


def png(width, rows):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, len(rows), 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(b"\0" + r for r in rows), 9)) + chunk(b"IEND", b""))


def main(browser):
    from PIL import Image
    pictures = "".join(f'<div class="{side} {state}"><svg viewBox="26 28 204 200">{CARDS}'
                       "<span>Open PostBoard</span></div>"
                       for side in ("left", "right") for state in STATES)
    x, y, wide, high = spot(SCALES[-1], "right", STATES[-1])
    sheet = Image.new("RGBA", (x + wide, y + high))
    with tempfile.TemporaryDirectory() as tmp:
        page, shot = Path(tmp) / "page.html", Path(tmp) / "shot.png"
        page.write_text(f"<!doctype html><meta charset=utf-8><style>{CSS}</style>{pictures}", "utf-8")
        for scale in SCALES:
            subprocess.run([browser, "--headless", "--no-sandbox", "--hide-scrollbars",
                            "--default-background-color=00000000", "--window-size=1000,200",
                            f"--force-device-scale-factor={scale}", f"--screenshot={shot}",
                            page.as_uri()], check=True, capture_output=True)
            x, y, wide, high = spot(scale, "right", STATES[-1])
            sheet.paste(Image.open(shot).convert("RGBA").crop((0, 0, x + wide, high)), (0, y))
    data, line = sheet.tobytes(), sheet.width * 4
    (HERE / "overlay.png").write_bytes(
        png(sheet.width, [data[i:i + line] for i in range(0, len(data), line)]))


if __name__ == "__main__":
    main(sys.argv[1])
