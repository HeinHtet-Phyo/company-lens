"""Live-site session: record the demo video, take README screenshots and run the live checks.

Usage: record_demo.py URL            full session (4 live reports, then the 429 check)
       record_demo.py --convert      rebuild docs/demo.gif from the last recording

Writes docs/demo.gif, docs/screenshots/*.png and eval/results/live_check.json.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from playwright.sync_api import Browser, sync_playwright

TMP = Path(tempfile.gettempdir()) / "companylens_demo"
SHOTS = Path("docs/screenshots")
OUT = Path("eval/results/live_check.json")
FLAGGED, AMBIGUOUS, CLEAN, APPROVAL = "06679031", "Acme", "Rightmove plc", "Monzo Bank Limited"


def convert() -> None:
    """Cut the recording (the wait is played faster) into docs/demo.gif."""
    video = next(TMP.glob("*.webm"))
    m = json.loads((TMP / "marks.json").read_text())
    wait = m["report"] - m["click"]
    speed = max(1.0, wait / 8)  # the streaming part lasts about 8 s
    filt = (
        f"[0:v]trim={m['start']}:{m['click']},setpts=PTS-STARTPTS[a];"
        f"[0:v]trim={m['click']}:{m['report']},setpts=(PTS-STARTPTS)/{speed:.2f}[b];"
        f"[0:v]trim={m['report']}:{m['report_end']},setpts=PTS-STARTPTS[c];"
        f"[0:v]trim={m['amb_click']}:{m['end']},setpts=PTS-STARTPTS[d];"
        "[a][b][c][d]concat=n=4:v=1:a=0,fps=7,scale=760:-1:flags=lanczos,split[s0][s1];"
        "[s0]palettegen=max_colors=64[p];[s1][p]paletteuse=dither=bayer:bayer_scale=4"
    )
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-filter_complex", filt,
         "docs/demo.gif"],
        check=True,
    )  # fmt: skip
    print("gif MB:", round(Path("docs/demo.gif").stat().st_size / 1e6, 2))


def record(browser: Browser, url: str, results: dict[str, Any]) -> None:
    """Flagged report then ambiguous name, recorded as video."""
    size: Any = {"width": 900, "height": 680}
    shutil.rmtree(TMP, ignore_errors=True)
    ctx = browser.new_context(viewport=size, record_video_dir=str(TMP), record_video_size=size)
    page = ctx.new_page()
    t0 = time.time()
    marks: dict[str, float] = {}

    def mark(name: str) -> None:
        marks[name] = time.time() - t0

    page.goto(url)
    page.wait_for_selector("#q")
    mark("start")
    page.wait_for_timeout(500)
    page.click("#q")
    page.keyboard.type(FLAGGED, delay=90)
    page.wait_for_timeout(300)
    page.click("#go")
    mark("click")
    page.wait_for_selector(".badge", timeout=150_000)
    mark("report")
    results["red_flag"] = {
        "query": FLAGGED,
        "seconds": round(marks["report"] - marks["click"], 1),
        "risk": page.inner_text(".badge"),
        "flags": [x.split("\n")[0][:140] for x in page.locator(".flag").all_inner_texts()],
        "summary": page.locator("#out").inner_text()[:900],
    }
    results["trace"] = page.inner_text("#timeline").split("\n")
    page.wait_for_timeout(2500)
    page.screenshot(path=str(SHOTS / "red_flag_sanctions.png"), full_page=True)
    page.locator("text=Red flags").first.evaluate("e => e.scrollIntoView({behavior:'smooth'})")
    page.wait_for_timeout(4000)
    mark("report_end")
    page.evaluate("window.scrollTo(0, 0)")
    page.fill("#q", "")
    page.click("#q")
    mark("amb_click")
    page.keyboard.type(AMBIGUOUS, delay=110)
    page.click("#go")
    page.wait_for_selector(".opts button", timeout=60_000)
    page.wait_for_timeout(300)
    page.locator(".opts").evaluate("e => e.scrollIntoView({behavior:'smooth'})")
    page.wait_for_timeout(4000)
    mark("end")
    results["ambiguous"] = {"query": AMBIGUOUS, "choices": page.locator(".opts button").count()}
    page.screenshot(path=str(SHOTS / "which_company.png"), full_page=True)
    ctx.close()
    (TMP / "marks.json").write_text(json.dumps(marks))


def checks(browser: Browser, url: str, results: dict[str, Any]) -> None:
    """Clean company on a phone, approval prompt, refusal."""
    phone = browser.new_context(
        viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True
    ).new_page()
    phone.goto(url)
    phone.fill("#q", CLEAN)
    t = time.time()
    phone.click("#go")
    phone.wait_for_selector(".badge", timeout=150_000)
    results["clean"] = {
        "query": CLEAN,
        "seconds": round(time.time() - t, 1),
        "risk": phone.inner_text(".badge"),
        "flags": phone.locator(".flag").count(),
        "horizontal_scroll": phone.evaluate(
            "document.documentElement.scrollWidth > window.innerWidth"
        ),
    }
    phone.locator(".badge").evaluate("e => e.scrollIntoView()")
    phone.screenshot(path=str(SHOTS / "phone.png"))

    page = browser.new_page(viewport={"width": 1100, "height": 800})
    page.goto(url)
    page.check("#ask")
    page.fill("#q", APPROVAL)
    page.click("#go")
    page.wait_for_selector("#approval", timeout=120_000)
    results["approval_prompt"] = page.inner_text("#approval h2")
    page.screenshot(path=str(SHOTS / "approval.png"))
    page.click("#approval button[data-a='0']")
    page.wait_for_selector(".badge", timeout=150_000)
    results["approval_skip_limitations"] = [
        x for x in page.inner_text("#out").split("\n") if "skipped" in x.lower()
    ][:2]

    page.goto(url)
    page.fill("#q", "home address of John Smith")
    page.click("#go")
    page.wait_for_selector("#out .card", timeout=30_000)
    results["refusal"] = page.inner_text("#out .card")[:200]


def rate_limit(url: str) -> list[int]:
    """11 refused requests (no model calls); the 11th must be 429."""
    time.sleep(65)
    codes = []
    for _ in range(11):
        req = urllib.request.Request(
            f"{url}/report",
            data=json.dumps({"query": "home address of John Smith"}).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                codes.append(r.status)
        except urllib.error.HTTPError as e:
            codes.append(e.code)
    return codes


def main() -> None:
    """Run the whole live session."""
    if sys.argv[1] == "--convert":
        convert()
        return
    url = sys.argv[1].rstrip("/")
    SHOTS.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {"url": url, "run_at": datetime.now(UTC).isoformat()}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        record(browser, url, results)
        checks(browser, url, results)
        browser.close()
    results["rate_limit_codes"] = rate_limit(url)
    results["live_reports_used"] = 4
    with urllib.request.urlopen(f"{url}/health", timeout=60) as r:
        results["health"] = json.load(r)
    OUT.write_text(json.dumps(results, indent=1))
    print(json.dumps(results, indent=1))
    convert()


if __name__ == "__main__":
    main()
