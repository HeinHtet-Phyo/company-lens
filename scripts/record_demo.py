"""Live-site session: demo video, README screenshots and live checks.

Usage: record_demo.py URL        run the session (3 reports, an ambiguous name, a refusal)
       record_demo.py --convert  rebuild docs/demo.gif from the last recording

Writes docs/demo.gif, docs/screenshots/*.png and eval/results/live_final.json.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from playwright.sync_api import Browser, Page, sync_playwright

TMP = Path(tempfile.gettempdir()) / "companylens_demo"
SHOTS = Path("docs/screenshots")
OUT = Path("eval/results/live_final.json")


def ffmpeg(*args: str) -> None:
    """Run ffmpeg quietly."""
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def convert() -> None:
    """Cut the recording (the wait is played faster) into docs/demo.gif."""
    video = next(TMP.glob("*.webm"))
    m = json.loads((TMP / "marks.json").read_text())
    speed = max(1.0, (m["report"] - m["click"]) / 6)  # the streaming part lasts about 6 s
    filt = (
        f"[0:v]trim={m['start']}:{m['click']},setpts=PTS-STARTPTS[a];"
        f"[0:v]trim={m['click']}:{m['report']},setpts=(PTS-STARTPTS)/{speed:.2f}[b];"
        f"[0:v]trim={m['report']}:{m['news_end']},setpts=PTS-STARTPTS[c];"
        f"[0:v]trim={m['amb_start']}:{m['end']},setpts=PTS-STARTPTS[d];"
        "[a][b][c][d]concat=n=4:v=1:a=0,fps=7,scale=800:-1:flags=lanczos,split[s0][s1];"
        "[s0]palettegen=max_colors=64[p];[s1][p]paletteuse=dither=bayer:bayer_scale=4"
    )
    ffmpeg("-i", str(video), "-filter_complex", filt, "docs/demo.gif")
    print("gif MB:", round(Path("docs/demo.gif").stat().st_size / 1e6, 2))


def report_facts(page: Page, query: str, seconds: float) -> dict[str, Any]:
    """What the page shows for a finished report."""
    news = page.locator("#news").inner_text() if page.locator("#news").count() else ""
    articles = page.locator("#news ul.news li").count()
    state = (
        "found"
        if articles
        else "none"
        if "No recent news found" in news
        else "unavailable"
        if "unavailable" in news
        else "not checked"
    )
    return {
        "kind": "report",
        "query": query,
        "seconds": round(seconds, 1),
        "verdict": page.inner_text(".glance .verdict"),
        "risk": page.inner_text(".badge"),
        "news_state": state,
        "news_source": "The Guardian"
        if "Powered by The Guardian" in news
        else ("GDELT" if "GDELT Project" in news else None),
        "articles": articles,
        "red_flags": page.locator("#flags article").count(),
        "horizontal_scroll": page.evaluate(
            "document.documentElement.scrollWidth > window.innerWidth"
        ),
        "log_open_after_report": page.evaluate("document.getElementById('timeline-card').open"),
    }


def smooth(page: Page, selector: str) -> None:
    """Scroll an element to the top of the window."""
    page.locator(selector).first.evaluate(
        "e => e.scrollIntoView({behavior: 'smooth', block: 'start'})"
    )


def record(browser: Browser, url: str, results: dict[str, Any]) -> None:
    """Red-flag chip, streaming, glance, flags, news, then an ambiguous name; recorded."""
    size: Any = {"width": 1000, "height": 760}
    shutil.rmtree(TMP, ignore_errors=True)
    ctx = browser.new_context(viewport=size, record_video_dir=str(TMP), record_video_size=size)
    page = ctx.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    t0 = time.time()
    marks: dict[str, float] = {}

    def mark(name: str) -> None:
        marks[name] = time.time() - t0

    page.goto(url)
    page.wait_for_selector("button[data-q]")
    mark("start")
    page.wait_for_timeout(1200)
    page.click("button[data-q='Carillion plc']")
    mark("click")
    page.wait_for_selector("#pdf", timeout=180_000)
    mark("report")
    results["reports"].append(report_facts(page, "Carillion plc", marks["report"] - marks["click"]))
    # textContent, because the log is collapsed once the report is ready
    results["trace"] = page.evaluate(
        "[...document.querySelectorAll('#timeline > *')].map(e => e.textContent)"
    )
    smooth(page, ".glance")
    page.wait_for_timeout(3200)
    smooth(page, "#flags")
    page.wait_for_timeout(3200)
    smooth(page, "#news")
    page.wait_for_timeout(2800)
    mark("news_end")

    # screenshots from the same finished report
    page.locator(".glance").screenshot(path=str(SHOTS / "glance.png"))
    page.locator("#facts").screenshot(path=str(SHOTS / "facts.png"))
    page.locator("#flags").screenshot(path=str(TMP / "flags_only.png"))
    page.locator("#checklist").screenshot(path=str(TMP / "checklist.png"))
    page.locator("#news").screenshot(path=str(SHOTS / "news.png"))
    # Both cards have the page's column width, so they stack without scaling.
    ffmpeg(
        "-i", str(TMP / "flags_only.png"), "-i", str(TMP / "checklist.png"),
        "-filter_complex", "[0]pad=iw:ih+16:0:0:white[a];[a][1]vstack",
        str(SHOTS / "flags.png"),
    )  # fmt: skip

    page.evaluate("window.scrollTo(0, 0)")
    page.fill("#q", "")
    page.click("#q")
    mark("amb_start")
    page.keyboard.type("Acme", delay=130)
    page.wait_for_timeout(300)
    page.click("#go")
    page.wait_for_selector(".opts button", timeout=60_000)
    page.wait_for_timeout(3000)
    mark("end")
    results["ambiguous_choices"] = page.locator(".opts button").count()
    page.screenshot(path=str(SHOTS / "which_company.png"))
    results["page_errors"] = errors
    ctx.close()
    (TMP / "marks.json").write_text(json.dumps(marks))


def checks(browser: Browser, url: str, results: dict[str, Any], iphone: Any) -> None:
    """A clean company on desktop, a flagged one on a phone, and a refusal."""
    desk = browser.new_page(viewport={"width": 1440, "height": 900})
    desk.goto(url)
    t = time.time()
    desk.click("button[data-q='Rightmove plc']")
    desk.wait_for_selector("#pdf", timeout=180_000)
    results["reports"].append(report_facts(desk, "Rightmove plc", time.time() - t))
    desk.screenshot(path=str(TMP / "rightmove_desktop.png"), full_page=True)

    phone = browser.new_context(**iphone).new_page()
    phone.goto(url)
    phone.fill("#q", "09446231")
    t = time.time()
    phone.click("#go")
    phone.wait_for_selector("#pdf", timeout=180_000)
    results["reports"].append(report_facts(phone, "09446231 (iPhone 13)", time.time() - t))
    phone.locator(".glance").evaluate("e => e.scrollIntoView()")
    phone.screenshot(path=str(SHOTS / "phone.png"))
    phone.screenshot(path=str(TMP / "phone_full.png"), full_page=True)

    desk.goto(url)
    desk.fill("#q", "home address of John Smith")
    desk.click("#go")
    desk.wait_for_selector("text=search", timeout=60_000)
    desk.wait_for_function("!document.getElementById('out').innerText.startsWith('Starting')")
    results["refusal"] = desk.inner_text("#out")[:220]


def main() -> None:
    """Run the live session."""
    if sys.argv[1] == "--convert":
        convert()
        return
    url = sys.argv[1].rstrip("/")
    SHOTS.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {"url": url, "run_at": datetime.now(UTC).isoformat(), "reports": []}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        record(browser, url, results)
        checks(browser, url, results, p.devices["iPhone 13"])
        browser.close()
    if not any(line.strip() for line in results["trace"]):
        raise SystemExit("empty agent trace captured")
    sources = [
        f"{r['query']}: {r['articles']} from {r['news_source']}"
        if r["articles"]
        else f"{r['query']}: {r['news_state']}"
        for r in results["reports"]
    ]
    results["news_summary"] = "; ".join(sources)
    with urllib.request.urlopen(f"{url}/health", timeout=60) as r:
        results["health"] = json.load(r)
    OUT.write_text(json.dumps(results, indent=1))
    print(json.dumps({k: v for k, v in results.items() if k != "trace"}, indent=1))
    convert()


if __name__ == "__main__":
    main()
