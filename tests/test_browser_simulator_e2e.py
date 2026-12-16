"""Pytest-native Playwright browser E2E, viewport matrix, axe-core, and UI state screenshots."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

SCREENSHOT_DIR = Path("/tmp/huvo-qa/screenshots")
AXE_SCRIPT = Path("/tmp/huvo-qa/node/node_modules/axe-core/axe.min.js")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def live_server_url():
    engine_port = _free_port()
    sim_port = _free_port()
    engine_url = f"http://127.0.0.1:{engine_port}"
    sim_url = f"http://127.0.0.1:{sim_port}"
    env = {
        **os.environ,
        "SIMULATOR_MODE": "true",
        "HUVO_WEBHOOK_SECRETS": "e2e-browser-secret-888",
        "HUVO_AUTHORIZED_SENDERS": "+919999999999",
        "HUVO_ENGINE_URL": engine_url,
    }
    engine_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(engine_port)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    sim_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "simulator.app:app", "--host", "127.0.0.1", "--port", str(sim_port)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    ready = False
    for _ in range(40):
        try:
            e_ok = httpx.get(f"{engine_url}/health", timeout=1.0).status_code == 200
            s_ok = httpx.get(f"{sim_url}/health", timeout=1.0).status_code == 200
            if e_ok and s_ok:
                ready = True
                break
        except Exception:
            time.sleep(0.2)
    if not ready:
        engine_proc.terminate()
        sim_proc.terminate()
        raise RuntimeError(f"Servers did not start ({engine_url}, {sim_url})")
    try:
        yield sim_url
    finally:
        sim_proc.terminate()
        engine_proc.terminate()
        sim_proc.wait(timeout=5)
        engine_proc.wait(timeout=5)


def test_browser_simulator_matrix_states_and_axe(live_server_url):
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            # 1. Desktop 1280x800: first load + empty trace + axe-core + all states
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            console_errors: list[str] = []
            page.on("pageerror", lambda err: console_errors.append(str(err)))
            page.goto(live_server_url, wait_until="networkidle")

            assert page.locator("h1.contact-name").is_visible()
            assert "Sector 79 Heights, Gurugram" in page.locator("h1.contact-name").inner_text()
            assert page.locator("#simInboxList .inbox-item").count() == 2
            expect(page.locator("#simContactStatus")).to_contain_text("Business Account")
            expect(page.locator("#simChatThread")).to_contain_text(
                "Tap Open Menu to browse Sector 79 Heights and Green Meadows, Noida"
            )
            expect(page.locator("#simChatSendBtn")).to_be_disabled()
            page.screenshot(path=str(SCREENSHOT_DIR / "state_first_load_empty_trace.png"))

            # Run axe-core inside Playwright via 'self' route (keeping CSP enforced)
            if AXE_SCRIPT.exists():
                page.route(
                    "**/__qa/axe.min.js",
                    lambda route: route.fulfill(
                        status=200,
                        content_type="application/javascript",
                        body=AXE_SCRIPT.read_text(encoding="utf-8"),
                    ),
                )
                page.add_script_tag(url=f"{live_server_url}/__qa/axe.min.js")
                axe_res = page.evaluate("async () => await axe.run()")
                serious = [v for v in axe_res.get("violations", []) if v.get("impact") in ("critical", "serious")]
                assert not serious, f"Axe serious/critical violations: {serious}"

            # Say hi -> interactive list trigger + #simListDialog
            page.locator("#simChatInput").fill("hi")
            page.locator("#simChatSendBtn").click()
            list_trigger = page.locator("#simChatThread .list-trigger-btn").first
            list_trigger.wait_for(timeout=5000)
            list_trigger.click()
            expect(page.locator("#simListDialog")).to_be_visible()
            assert page.locator("#simListBody .list-option-btn").count() >= 1
            page.locator("#simListCloseBtn").click()
            expect(page.locator("#simListDialog")).to_be_hidden()

            # RERA Block
            page.locator("#simChatInput").fill("Open parking 4L")
            page.locator("#simChatSendBtn").click()
            page.locator("#simChatThread").get_by_text("Blocked by RERA:").wait_for(timeout=5000)
            page.screenshot(path=str(SCREENSHOT_DIR / "state_rera_block.png"))

            # Plausibility rejection (BSP 89000)
            page.locator("#simChatInput").fill("BSP 89000")
            page.locator("#simChatSendBtn").click()
            page.locator("#simChatThread").get_by_text("plausibility guard").wait_for(timeout=5000)
            page.screenshot(path=str(SCREENSHOT_DIR / "state_plausibility_rejection.png"))

            # Stage BSP 8900 -> Wrong PIN -> Lockout (3/3)
            page.locator("#simChatInput").fill("BSP 8900")
            page.locator("#simChatSendBtn").click()
            page.locator("#simChatThread").get_by_text("Review Staged Update").wait_for(timeout=5000)
            assert page.locator("#simChatThread .reply-btn").count() >= 2

            page.locator("#simChatInput").fill("CONFIRM 0000")
            page.locator("#simChatSendBtn").click()
            page.locator("#simChatThread").get_by_text("Attempt 1/3").wait_for(timeout=5000)
            page.screenshot(path=str(SCREENSHOT_DIR / "state_wrong_pin.png"))

            page.locator("#simChatInput").fill("CONFIRM 0000")
            page.locator("#simChatSendBtn").click()
            page.locator("#simChatThread").get_by_text("Attempt 2/3").wait_for(timeout=5000)
            page.locator("#simChatInput").fill("CONFIRM 0000")
            page.locator("#simChatSendBtn").click()
            page.locator("#simChatThread").get_by_text("Too many wrong PINs (3/3)").wait_for(timeout=5000)
            page.screenshot(path=str(SCREENSHOT_DIR / "state_lockout.png"))

            # Stage BSP 8900 again -> Type real CONFIRM <pin> -> Success
            page.locator("#simChatInput").fill("BSP 8900")
            page.locator("#simChatSendBtn").click()
            page.locator("#simChatThread").get_by_text("Review Staged Update").nth(1).wait_for(timeout=5000)
            import re as _re

            pins = _re.findall(r"(?:PIN:\s*|Reply CONFIRM\s+)(\d{4})", page.locator("#simChatThread").inner_text())
            assert pins, "Expected 4-digit PIN in chat thread"
            page.locator("#simChatInput").fill(pins[-1])
            page.locator("#simChatSendBtn").click()
            expect(page.locator("#simChatThread")).to_contain_text("₹8,900", timeout=5000)
            page.screenshot(path=str(SCREENSHOT_DIR / "state_success.png"))

            # Two-click New chat reset
            page.locator("#simResetBtn").click()
            expect(page.locator("#simResetBtn")).to_have_text("Confirm?")
            page.locator("#simResetBtn").click()
            expect(page.locator("#simChatThread")).to_contain_text(
                "Tap Open Menu to browse Sector 79 Heights and Green Meadows, Noida", timeout=5000
            )

            # Simulated Server 502 error with retry button
            page.route("**/api/send", lambda route: route.fulfill(status=502, body="Bad Gateway"))
            page.locator("#simChatInput").fill("hi")
            page.locator("#simChatSendBtn").click()
            page.locator("#simChatThread").get_by_text("HTTP 502").wait_for(timeout=5000)
            page.screenshot(path=str(SCREENSHOT_DIR / "state_server_error_retry.png"))
            page.unroute("**/api/send")

            # Simulated Offline state
            page.route("**/api/send", lambda route: route.abort())
            page.locator("#simChatInput").fill("hi")
            page.locator("#simChatSendBtn").click()
            page.locator("#simChatThread").get_by_text("Network offline").wait_for(timeout=5000)
            page.screenshot(path=str(SCREENSHOT_DIR / "state_offline.png"))
            page.unroute("**/api/send")

            # Simulated Rate-limited (429) state
            page.route(
                "**/api/send",
                lambda route: route.fulfill(
                    status=429,
                    content_type="application/json",
                    body='{"error_code":"ERR_RATE_LIMITED","message":"Rate limit reached. Wait a moment."}',
                ),
            )
            page.locator("#simChatInput").fill("hi")
            page.locator("#simChatSendBtn").click()
            page.locator("#simChatThread").get_by_text("Rate limit reached").wait_for(timeout=5000)
            page.screenshot(path=str(SCREENSHOT_DIR / "state_rate_limited.png"))
            page.unroute("**/api/send")

            # 2. All 6 viewport widths: 320, 360, 390, 768, 1280, 1920
            for width, height in ((320, 640), (360, 800), (390, 844), (768, 1024), (1280, 800), (1920, 1080)):
                page.set_viewport_size({"width": width, "height": height})
                page.wait_for_timeout(120)
                overflow = page.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
                assert not overflow, f"Horizontal overflow detected at {width}px"
                page.screenshot(path=str(SCREENSHOT_DIR / f"viewport_{width}.png"))

            # 3. Mobile device emulation (iPhone 14 & Pixel 7)
            for dev_name in ("iPhone 14", "Pixel 7"):
                ctx = browser.new_context(**p.devices[dev_name])
                dpage = ctx.new_page()
                dpage.goto(live_server_url, wait_until="networkidle")
                overflow = dpage.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
                assert not overflow, f"Horizontal overflow on {dev_name}"
                dpage.screenshot(path=str(SCREENSHOT_DIR / f"device_{dev_name.replace(' ', '_')}.png"))
                ctx.close()

            assert not console_errors, f"Page errors: {console_errors}"
        finally:
            browser.close()
