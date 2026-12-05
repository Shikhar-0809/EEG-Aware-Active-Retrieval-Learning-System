"""Headless browser check of the main page (optional; needs Playwright, which is NOT a project dependency).

    pip install playwright            # in any venv, then once:  playwright install chromium
    python tools/ui_check.py [--chrome PATH] [--python PATH] [--out docs/ui_screens]
    (--python: the project venv's Python, if Playwright is installed in a different venv)

Starts the app on a throw-away database (port 5077, researcher PIN 246810, no AI key: the
pre-written cards only), then in a headless Chromium: loads /, starts the SYNTHETIC all-states
demo at 16x, waits for a card, unlocks the researcher panel and checks that its state timeline
and card log are filled, tries "Learner only" (Ctrl+Shift+L), stops the session, goes through
TLX -> quiz -> report, and opens /retention. Screenshots go to --out. Fails on any console error.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PORT, PIN = 5077, "246810"


def wait_for_server(url, seconds=30):
    end = time.time() + seconds
    while time.time() < end:
        try:
            urllib.request.urlopen(url, timeout=1).close()
            return
        except OSError:
            time.sleep(0.3)
    raise SystemExit(f"app did not start on {url}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--chrome", help="path of a Chromium/Chrome executable (default: Playwright's own)")
    ap.add_argument("--python", default=sys.executable, help="Python that runs the app (the project venv)")
    ap.add_argument("--out", default=str(ROOT / "docs" / "ui_screens"))
    args = ap.parse_args(argv)
    from playwright.sync_api import sync_playwright          # optional tool dependency

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.mkdtemp()
    # an empty key in the environment wins over .env (load_env), so no live AI calls are made
    env = {**os.environ, "EEG_RESEARCHER_PIN": PIN, "GEMINI_API_KEY": "", "GOOGLE_API_KEY": "", "ANTHROPIC_API_KEY": ""}
    app = subprocess.Popen([args.python, "-m", "eeg_learning.app", "--db", str(Path(tmp) / "ui.db"), "--port", str(PORT),
                            "--fast-timing", "10", "--reading-minutes", "4"], cwd=ROOT, env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    errors, checks = [], []
    try:
        base = f"http://127.0.0.1:{PORT}"
        wait_for_server(base + "/")
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=args.chrome) if args.chrome else p.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("console", lambda m: m.type == "error" and errors.append(m.text))
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("response", lambda r: r.status >= 400 and errors.append(f"HTTP {r.status} {r.url}"))
            page.on("dialog", lambda d: d.accept())
            shot = lambda name: page.screenshot(path=str(out / f"{name}.png"))   # noqa: E731

            page.goto(base + "/")
            page.wait_for_function("document.getElementById('source').options.length > 4")
            shot("01_setup_study_visit")
            page.click("#tab-demo")
            checks.append(("demo defaults to the synthetic all-states replay",
                           page.input_value("#source") == "replay:synthetic_all_states"))
            page.select_option("#speed", "16")
            shot("02_setup_demo_synthetic")
            page.click("#btn-start")
            page.wait_for_function("document.getElementById('tb-status').textContent === 'running'", timeout=180_000)
            page.fill("#rp-pin", PIN)
            page.click("#rp-unlock")
            page.wait_for_selector("#rp-body", state="visible")
            page.wait_for_function("document.querySelector('#iv-card .kind') && "
                                   "!document.getElementById('overlay').classList.contains('hidden')", timeout=180_000)
            checks.append(("a card renders", bool(page.inner_text("#iv-card").strip())))
            page.wait_for_function("!/None yet/.test(document.getElementById('rp-cards').textContent)", timeout=30_000)
            drawn = page.evaluate("""() => { const c = document.getElementById('c-state'), d = c.getContext('2d')
                .getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i]) n++; return n; }""")
            checks.append(("the panel's state timeline is drawn", drawn > 500))
            checks.append(("the panel's card log has the card", page.locator("#rp-cards tr").count() >= 1))
            shot("03_session_card_and_panel")
            page.keyboard.press("Control+Shift+L")
            checks.append(("Learner only hides the panel", not page.is_visible("#rpanel")))
            shot("04_learner_only")
            page.keyboard.press("Control+Shift+L")
            checks.append(("reopened panel asks for the PIN again", page.is_visible("#rp-lock")))
            page.click("#btn-end")                               # confirm() is accepted
            page.wait_for_selector("#end-tlx", state="visible", timeout=30_000)
            checks.append(("status says finished", page.text_content("#tb-status") == "finished"))
            shot("05_after_session_tlx")
            page.click("#btn-tlx")
            page.wait_for_selector("#end-quiz", state="visible")
            shot("06_immediate_quiz")
            page.click("#btn-quiz")
            page.wait_for_selector("#end-report", state="visible", timeout=30_000)
            shot("07_session_report")
            page.goto(base + "/retention")
            shot("08_retention_page")
            browser.close()
    finally:
        app.terminate()
        app.wait(timeout=20)
    checks.append(("no console errors", not errors))
    for name, ok in checks:
        print(("ok    " if ok else "FAIL  ") + name)
    for e in errors:
        print("console error:", e)
    print(f"screenshots: {out}")
    return 0 if all(ok for _, ok in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
