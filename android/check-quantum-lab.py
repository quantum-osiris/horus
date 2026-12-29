"""Smoke test the bundled WebView without credentials, network calls, or a connected phone.

Run with Python, Playwright and Chromium. An optional first argument tests a packaged APK.
"""
import hashlib
import shutil
import sys
from pathlib import Path
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT.parent / "quantum-research/dna_research_library_v1/dna_research_library/expert"
ASSET = "assets/quantum-lab/index.html"
ORIGIN = "https://lab.horus.invalid/"
API = "https://horus-edge-lab.vercel.app/api/"
APPROVAL = "https://nexus.quantinuum.com/auth/device/browser?otp=TEST"


def main():
    if len(sys.argv) > 1:
        with ZipFile(sys.argv[1]) as apk:
            html = apk.read(ASSET).decode()
    else:
        html = (ROOT / "app/src/main" / ASSET).read_text()
    linked = False
    errors = []
    calls = []

    def intercept(route):
        nonlocal linked
        request = route.request
        if request.url == ORIGIN:
            route.fulfill(content_type="text/html", body=html)
            return
        assert request.url in {API + "account", API + "circuits"}
        assert request.method == "POST"
        assert request.headers["authorization"] == "Bearer test"
        body = request.post_data_json
        action = body["action"]
        calls.append(action)
        if request.url == API + "account":
            if action == "select":
                assert body["project"] == "sample" and body["session"] == "ticket"
                linked = True
            if action == "disconnect":
                linked = False
            result = {
                "status": {"state": "disconnected"},
                "start": dict(state="approve", code="TEST", session="ticket", url=APPROVAL, interval=1),
                "poll": dict(state="choose", projects=[dict(id="sample", name="Test project")]),
                "select": dict(state="connected", name="Test project"),
                "disconnect": dict(state="disconnected"),
            }[action]
        else:
            assert set(body) == {"action", "id", "sha"}
            assert action in ("save", "nexus")
            assert action != "nexus" or linked
            name = body["id"]
            src = (FIXTURES / f"bell_{name[:-2]}_{name[-2:]}.dna").read_bytes()
            assert body["sha"] == hashlib.sha256(src).hexdigest()
            row = dict(id=name, sha=body["sha"], source=src.decode())
            if action == "nexus":
                row["nexus_ref"] = "test-reference"
            result = dict(rows=[row], nexus=linked)
        route.fulfill(json=result, headers={"Access-Control-Allow-Origin": ORIGIN[:-1]})

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        page = browser.new_page(viewport={"width": 360, "height": 780})
        page.set_default_timeout(4000)
        page.add_init_script("window.HorusTransfer={send:s=>window.sent=s,approve:u=>window.approved=u}")
        page.route("**/*", intercept)
        page.on("dialog", lambda dialog: dialog.accept())
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(ORIGIN)
        for preset, values in {
            "phi_plus": (1, -1, 1), "historical_bad": (1, 0, 0),
            "product_pp": (1, 0, 0), "product_00": (0, 0, 1)
        }.items():
            page.select_option("#preset", preset)
            for axis, expected in zip(("XX", "YY", "ZZ"), values):
                page.select_option("#basis", axis)
                assert page.inner_text("#parity") == f"⟨{axis}⟩ = {expected}"
                assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
                page.click("[data-view=source]")
                page.select_option("#format", index=0)
                page.click("#send")
                src = (FIXTURES / f"bell_{preset}_{axis}.dna").read_bytes()
                assert page.evaluate("window.sent").encode() == src
                assert hashlib.sha256(src).hexdigest() in page.inner_text("#hash")
                page.select_option("#format", index=1)
                page.click("#send")
                assert page.evaluate("window.sent").startswith("OPENQASM 3.0;")
                page.click("[data-view=lab]")
        for i, count in enumerate(["10", "0", "0", "10", "21"]):
            page.locator("input[inputmode]").nth(i).fill(count)
        expect(page.locator("#result")).to_contain_text("mismatch")
        page.fill("#shots", "20")
        expect(page.locator("#result")).to_contain_text("1.0000")
        assert not calls
        page.goto(ORIGIN + "#account")
        page.fill("#pair", "test")
        page.click("#connect")
        expect(page.locator("#cloud")).to_contain_text("verified")
        expect(page.locator("#login output")).to_contain_text("disconnected")
        page.click(".start")
        page.click(".approval")
        assert page.evaluate("window.approved") == APPROVAL
        page.click(".confirm")
        expect(page.locator("#login output")).to_contain_text("Test project")
        assert "nexus" not in calls
        page.click("#nexus")
        expect(page.locator("#receipt")).to_contain_text("test-reference")
        page.click(".unlink")
        expect(page.locator("#login output")).to_contain_text("disconnected")
        page.click("#connect")
        assert page.is_hidden("#history") and not page.input_value("#pair")
        assert calls.count("nexus") == 1
        assert not errors, errors
        browser.close()
    print("PASS: 12 fixtures, 24 drafts, shot checks and mocked pairing, Nexus and upload flow")


if __name__ == "__main__":
    main()
