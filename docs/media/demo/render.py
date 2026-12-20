import os
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent
FPS = 30


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "video"
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROME") or None)
        page = browser.new_page(viewport={"width": 1920, "height": 1200}, device_scale_factor=1)
        page.goto(f"file://{HERE / 'index.html'}?t=0")
        page.evaluate("document.fonts.ready")
        if mode == "stills":
            for t in sys.argv[2:]:
                page.evaluate(f"draw({t})")
                page.screenshot(path=str(HERE / f"still_{t}.png"))
            return
        duration = page.evaluate("window.DURATION")
        out = HERE / "worklog-demo.mp4"
        partial = HERE / "worklog-demo.partial.mp4"
        ff = subprocess.Popen(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-f",
                "image2pipe",
                "-framerate",
                str(FPS),
                "-i",
                "-",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-crf",
                "20",
                "-preset",
                "slow",
                "-movflags",
                "+faststart",
                str(partial),
            ],
            stdin=subprocess.PIPE,
        )
        try:
            for i in range(int(duration * FPS)):
                page.evaluate(f"draw({i / FPS})")
                ff.stdin.write(page.screenshot(type="png"))
        finally:
            ff.stdin.close()
            code = ff.wait()
            browser.close()
        if code != 0:
            sys.exit(f"ffmpeg exited with {code}; {out} is unchanged")
        partial.replace(out)
        print(out)


if __name__ == "__main__":
    main()
