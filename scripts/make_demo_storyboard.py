#!/usr/bin/env python3
"""Record the demo storyboard from the real UI (sample data only).

Starts the web server in explicit local+demo mode against temp dirs,
screenshots three real screens with headless Chrome, adds caption
bars, and writes:
  web/static/demo/frame-1-front-door.png
  web/static/demo/frame-2-home.png
  web/static/demo/frame-3-money.png
  web/static/demo/demo-storyboard.gif   (captioned, ~2s per frame)
  web/static/demo/storyboard.html       (stills + captions)

No real data: the demo workspace uses invented clients/amounts and
nothing is filed, sent or posted. Requires a Chrome/Chromium binary
(CHROME_BIN, PATH, or the Playwright cache) and Pillow.
"""
import glob
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "web" / "static" / "demo"
FRAMES = [
    ("frame-1-front-door.png", "/",
     "1. Front door — demo, email sign-in, 100 free starter credits"),
    ("frame-2-home.png", "/#/home",
     "2. Demo home — invented clients, money at stake ranked"),
    ("frame-3-money.png", "/#/stuck-money",
     "3. Money to recover — blocked rupees x deadline, you approve"),
]


def find_chrome() -> str:
    candidates = [os.environ.get("CHROME_BIN", ""),
                  shutil.which("chromium") or "",
                  shutil.which("chromium-browser") or "",
                  shutil.which("google-chrome") or ""]
    candidates += sorted(glob.glob(str(
        Path.home() / ".cache/ms-playwright/*/chrome-linux64/chrome")))
    candidates += sorted(glob.glob(str(
        Path.home() / ".cache/ms-playwright/*/"
        "chrome-headless-shell-linux64/chrome-headless-shell")))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    raise SystemExit("No Chrome/Chromium binary found (set CHROME_BIN).")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def main() -> int:
    from PIL import Image, ImageDraw, ImageFont

    chrome = find_chrome()
    port = free_port()
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tb-demo-") as tmp:
        env = {**os.environ,
               "TALLYBRIDGE_LOCAL": "1", "ALLOW_DEMO_AUTH": "1",
               "PLATFORM_DB_PATH": str(Path(tmp) / "platform.db"),
               "PLATFORM_SETTINGS_PATH": str(Path(tmp) / "settings.json"),
               "TALLYBRIDGE_WORKSPACES_DIR": str(Path(tmp) / "workspaces"),
               "PLATFORM_ADMIN_TOKEN": "demo-storyboard",
               "PLATFORM_JOB_SIGNING_SECRET": "demo-storyboard"}
        server = subprocess.Popen(
            [sys.executable, str(ROOT / "web" / "server.py"),
             "--host", "127.0.0.1", "--port", str(port)],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try:
                    urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/api/health", timeout=2)
                    break
                except Exception:
                    time.sleep(0.2)
            else:
                raise SystemExit("demo server did not start")
            for filename, route, _caption in FRAMES:
                subprocess.run(
                    [chrome, "--headless", "--disable-gpu", "--no-sandbox",
                     "--hide-scrollbars", "--force-prefers-reduced-motion", "--window-size=1280,800",
                     "--virtual-time-budget=9000",
                     f"--screenshot={OUT / filename}",
                     f"http://127.0.0.1:{port}{route}"],
                    check=True, capture_output=True, timeout=60)
        finally:
            server.terminate()
            server.wait(timeout=10)

    # Caption bars + animated GIF (960px wide keeps the file small).
    gif_frames = []
    for filename, _route, caption in FRAMES:
        image = Image.open(OUT / filename).convert("RGB")
        image = image.resize((960, 600))
        bar = Image.new("RGB", (960, 56), (11, 18, 32))
        draw = ImageDraw.Draw(bar)
        try:
            font = ImageFont.truetype(
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 19)
        except Exception:
            font = ImageFont.load_default()
        draw.text((18, 16), caption, fill=(226, 232, 240), font=font)
        framed = Image.new("RGB", (960, 656), (11, 18, 32))
        framed.paste(image, (0, 0))
        framed.paste(bar, (0, 600))
        gif_frames.append(framed)
    gif_frames[0].save(OUT / "demo-storyboard.gif", save_all=True,
                       append_images=gif_frames[1:], duration=2200,
                       loop=0, optimize=True)

    cards = "\n".join(
        f'<figure><img src="{name}" alt="{caption}">'
        f"<figcaption>{caption}</figcaption></figure>"
        for name, _route, caption in FRAMES)
    # Keep the shared React header and footer when refreshing sample captures.
    storyboard = OUT / "storyboard.html"
    page = storyboard.read_text(encoding="utf-8")
    before, rest = page.split("<!-- frames -->")
    _, after = rest.split("<!-- /frames -->")
    storyboard.write_text(before + "<!-- frames -->\n" + cards +
                          "\n<!-- /frames -->" + after, encoding="utf-8")
    for name, _route, _caption in FRAMES:
        print(OUT / name)
    print(OUT / "demo-storyboard.gif")
    print(OUT / "storyboard.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
