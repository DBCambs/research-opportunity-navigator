"""Run the main journey in an isolated Chromium session. See README for setup."""

import argparse
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent


def journey(page, url, capture=False):
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(url)
    page.get_by_role("button", name="Researcher profile", exact=True).click()
    page.get_by_role("button", name="Use public example as new profile").click()
    page.get_by_text("Funding preferences", exact=True).click()
    page.get_by_label("Preferred funders", exact=True).fill("Medical Research Council")
    page.get_by_role("button", name="Save profile & preferences").click()
    expect(page.locator("#switch option:checked")).to_have_text("Dr Daniel Bor")
    page.get_by_role("button", name="Refresh funding").click()
    expect(page.locator(".card").first).to_be_visible(timeout=90000)
    live_count = page.locator("#count").inner_text()
    page.locator(".coverage-panel > summary").click()
    if capture:
        page.locator(".coverage-panel").screenshot(
            path=str(ROOT / "docs/coverage.png"), style="#notice {visibility:hidden}"
        )
    page.get_by_role("button", name="UKRI only", exact=True).click()
    page.get_by_label("Search depth", exact=True).select_option("quick")
    page.get_by_role("button", name="Save coverage & search").click()
    expect(page.locator(".coverage-panel > summary")).to_contain_text(
        "UKRI · quick", timeout=90000
    )
    expect(page.locator(".card").first).to_be_visible()
    assert all(
        "UKRI" in value for value in page.locator(".card .source").all_text_contents()
    )
    page.reload()
    expect(page.locator(".coverage-panel > summary")).to_contain_text("UKRI · quick")
    page.locator(".coverage-panel > summary").click()
    page.get_by_role("button", name="UKRI + Wellcome", exact=True).click()
    page.locator('input[value="Leverhulme Trust"]').check()
    page.locator('input[value="John Templeton Foundation"]').check()
    page.get_by_role("button", name="Save coverage & search").click()
    expect(page.locator(".coverage-panel > summary")).to_contain_text(
        "4 catalogues · quick", timeout=90000
    )
    expect(
        page.locator(".card .source").filter(has_text="Leverhulme").first
    ).to_be_visible()
    page.locator("#search").fill("MRC: research grant: applicant-led")
    page.get_by_role(
        "button", name="MRC: research grant: applicant-led", exact=True
    ).click()
    expect(page.get_by_role("heading", name="Eligibility evidence")).to_be_visible()
    page.get_by_text("Source evidence", exact=True).click()
    expect(page.locator("blockquote")).not_to_be_empty()
    assert "ukri.org/opportunity/" in page.get_by_role(
        "link", name="Original funding call"
    ).first.get_attribute("href")
    page.get_by_role("button", name="Save opportunity", exact=True).click()
    page.get_by_role("button", name="Draft three ideas locally").click()
    expect(page.locator("#ideas article")).to_have_count(3)
    page.get_by_role("button", name="Save idea", exact=True).first.click()
    page.get_by_role("button", name="Saved library", exact=True).click()
    expect(page.locator(".listitem")).to_have_count(2)
    page.get_by_text("Read saved snapshot", exact=True).last.click()
    expect(page.locator(".listitem details[open]")).to_have_count(1)
    page.reload()
    page.get_by_role("button", name="Saved library", exact=True).click()
    expect(page.locator(".listitem")).to_have_count(2)
    page.get_by_role("button", name="Digest & delivery", exact=True).click()
    expect(page.locator("pre").first).to_contain_text("https://")
    expect(
        page.get_by_text("Email delivery not configured", exact=True)
    ).to_be_visible()
    expect(page.get_by_role("button", name="Enable delivery")).to_be_disabled()
    page.get_by_role("button", name="Opportunity explorer", exact=True).click()
    page.locator(".coverage-panel > summary").click()
    page.locator("#search").fill("")
    page.get_by_text("Add another funder or publisher", exact=True).click()
    page.locator('textarea[name="search_feeds"]').fill(
        "https://www.bhf.org.uk/for-professionals/information-for-researchers/what-we-fund"
    )
    page.get_by_role("button", name="Save coverage & search").click()
    page.locator("#search").fill("bhf.org.uk")
    expect(page.get_by_text("Directory lead", exact=True).first).to_be_visible(
        timeout=90000
    )
    page.get_by_role("button", name="Try an example").click()
    expect(page.locator(".card")).to_have_count(3)
    if capture:
        page.screenshot(
            path=str(ROOT / "docs/explorer.png"),
            animations="disabled",
            style="#notice {visibility:hidden}",
        )
    page.locator("#search").fill("MRC: research grant: applicant-led")
    page.get_by_role(
        "button", name="MRC: research grant: applicant-led", exact=True
    ).click()
    page.get_by_role("button", name="Explore three ideas").click()
    expect(page.locator("#ideas article")).to_have_count(3)
    if capture:
        page.locator("#ideas article").first.screenshot(
            path=str(ROOT / "docs/proposal.png")
        )
    page.get_by_role("button", name="Digest & delivery", exact=True).click()
    expect(page.locator("pre").first).to_contain_text("Stored example")
    with page.expect_download() as event:
        page.get_by_role("button", name="Download digest").click()
    if capture:
        event.value.save_as(ROOT / "docs/example-digest.txt")
    page.goto(url + "/example")
    page.set_viewport_size({"width": 390, "height": 844})
    expect(page.get_by_role("heading", name="Opportunity explorer")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
        "Mobile overflow"
    )
    assert not errors, errors
    print(
        f"Browser journey passed. {live_count} in the original broad search, three worked examples, saved call and idea persisted."
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--capture",
        action="store_true",
        help="Refresh public example screenshots and digest.",
    )
    parser.add_argument("--chrome", help="Use an installed Chromium executable.")
    parser.add_argument(
        "--python",
        default=sys.executable,
        help="Interpreter containing app dependencies.",
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        env = os.environ.copy()
        for key in ("OPENAI_API_KEY", "RESEND_API_KEY", "RESEND_FROM"):
            env.pop(key, None)
        env.update(HOME=tmp, RON_DATA_DIR=tmp + "/data")
        proc = subprocess.Popen(
            [args.python, str(ROOT / "app.py"), "serve", "--port", str(port)], env=env
        )
        try:
            url = f"http://127.0.0.1:{port}"
            for _ in range(60):
                try:
                    with urlopen(url, timeout=1):
                        break
                except OSError:
                    time.sleep(0.1)
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=args.chrome)
                page = browser.new_page(
                    viewport={"width": 1440, "height": 1024}, device_scale_factor=1
                )
                journey(page, url, args.capture)
                browser.close()
        finally:
            proc.terminate()
            proc.wait(timeout=10)


if __name__ == "__main__":
    main()
