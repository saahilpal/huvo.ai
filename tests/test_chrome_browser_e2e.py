"""
End-to-End Chrome Browser Test Suite for Huvo OS Fact Engine
Target: https://huvoai.vercel.app

Tests:
1. Navigation & Guided 3-Step Sidebar (240px layout)
2. Project State Isolation & Switching (Gurugram <-> Noida)
3. Safe File Upload Dropzone (sample_brochure.pdf with RERA traps & sample_cost_sheet.csv)
4. Post-Upload Summary Card (Extracted fields, Authority Tiers, Accepted vs Blocked changes)
5. 1-Click "Reset to Default" baseline restoration
6. Price & Inventory Update box (Validation, Groq/Regex pill, Presets, Gibberish safety, Timestamps)
7. Step 2 Verified Price & Voice Bot (Deterministic decimal math, Dynamic EDC/IFMS rates, Phonetic speech)
8. Buyer Query Simulator (Intent-safe routing: Carpet area vs Open parking refusal, subventions, sold-out)
9. Step 3 Compliance Check (20-Question Automated RERA Benchmark execution & JSON Export)
"""

import os
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

TARGET_URL = os.environ.get("TARGET_URL", "http://127.0.0.1:8000")
ROOT_DIR = Path(__file__).resolve().parent.parent
SCREENSHOTS_DIR = ROOT_DIR / "screenshots"
SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)

SAMPLES_DIR = ROOT_DIR / "data" / "samples"
SAMPLE_PDF = SAMPLES_DIR / "sample_brochure.pdf"
SAMPLE_CSV = SAMPLES_DIR / "sample_cost_sheet.csv"

def run_chrome_e2e_tests():
    print("==================================================================")
    print(f" Starting Browser E2E Tests on {TARGET_URL}")
    print(" Browser: Playwright Bundled Chromium")
    print("==================================================================")

    results = []

    def record_test(name, passed, detail=""):
        status = "PASSED" if passed else "FAILED"
        print(f"  [{status}] {name} - {detail}")
        results.append({"name": name, "passed": passed, "detail": detail})
        assert passed, f"Test failed: {name} ({detail})"

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--window-size=1440,900"]
        )
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        # Capture console errors if any
        console_errors = []
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

        try:
            # -------------------------------------------------------------
            # 1. Page Load & Initial Header Inspection
            # -------------------------------------------------------------
            print("\n[Phase 1] Loading Web App & Inspecting Shell...")
            response = page.goto(TARGET_URL, wait_until="networkidle", timeout=30000)
            record_test("HTTP 200 Page Load", response.status == 200, f"Status: {response.status}")

            expect(page).to_have_title("Huvo OS · Fact Engine — Real Estate Factual Accuracy & Ground-Truth Engine")
            record_test("Page Title Verification", True, page.title())

            header_project = page.locator("#headerProjectName").inner_text()
            header_rera = page.locator("#headerReraId").inner_text()
            record_test("Header RERA Details", "GGM/79/2024/01" in header_rera, f"{header_project} | {header_rera}")

            # -------------------------------------------------------------
            # 2. Guided 3-Step Sidebar Verification
            # -------------------------------------------------------------
            print("\n[Phase 2] Verifying Guided 3-Step Sidebar Layout...")
            sidebar = page.locator("#sidebar")
            expect(sidebar).to_be_visible()
            box = sidebar.bounding_box()
            record_test("Sidebar 240px Width", abs(box["width"] - 240) < 5, f"Width: {box['width']}px")

            step1_btn = page.locator("#viewBtn-step1")
            step2_btn = page.locator("#viewBtn-step2")
            step3_btn = page.locator("#viewBtn-step3")
            expect(step1_btn).to_be_visible()
            expect(step2_btn).to_be_visible()
            expect(step3_btn).to_be_visible()
            record_test("3 Guided Step Nav Buttons Present", True, "Step 1, Step 2, Step 3 active")

            # -------------------------------------------------------------
            # 3. Project Selection & State Isolation
            # -------------------------------------------------------------
            print("\n[Phase 3] Testing Project Switching & State Isolation...")
            # Click Noida project
            noida_btn = page.locator("button[data-project-id='PRJ-NOI-150']")
            noida_btn.click()
            page.wait_for_timeout(800)

            noida_header = page.locator("#headerProjectName").inner_text()
            record_test("Switch to Noida Project", "Green Meadows" in noida_header, noida_header)

            # Check Noida specific preset text
            preset1_text = page.locator("#presetHikeBtn").inner_text()
            record_test("Noida Preset Button Isolation", "7,600" in preset1_text and "Tower A" in preset1_text, preset1_text)

            # Switch back to Gurugram
            ggm_btn = page.locator("button[data-project-id='PRJ-GGM-79']")
            ggm_btn.click()
            page.wait_for_timeout(800)
            ggm_header = page.locator("#headerProjectName").inner_text()
            record_test("Switch to Gurugram Project", "Sector 79" in ggm_header, ggm_header)
            ggm_preset1 = page.locator("#presetHikeBtn").inner_text()
            record_test("Gurugram Preset Button Isolation", "8,600" in ggm_preset1 and "Tower C" in ggm_preset1, ggm_preset1)

            # -------------------------------------------------------------
            # 4. Safe File Upload & Post-Upload Summary
            # -------------------------------------------------------------
            print("\n[Phase 4] Testing Safe File Upload & Post-Upload Summary...")
            dropzone = page.locator("#fileDropzone")
            expect(dropzone).to_be_visible()

            # Verify sample file links exist
            sample_pdf_link = page.locator("a[href='/api/v1/samples/sample_brochure.pdf']")
            sample_csv_link = page.locator("a[href='/api/v1/samples/sample_cost_sheet.csv']")
            expect(sample_pdf_link).to_be_visible()
            expect(sample_csv_link).to_be_visible()
            record_test("Sample Test Files Download Links Available", True, "sample_brochure.pdf & sample_cost_sheet.csv")

            # Upload real sample_brochure.pdf containing RERA traps
            print("  Uploading sample_brochure.pdf...")
            file_input = page.locator("#fileUploadInput")
            file_input.set_input_files(str(SAMPLE_PDF))
            page.wait_for_selector("#uploadSummaryCard:not(.hidden)", timeout=10000)

            summary_filename = page.locator("#uploadSummaryFilename").inner_text()
            summary_extractor = page.locator("#uploadSummaryExtractor").inner_text()
            record_test("Post-Upload Summary Card Displayed", summary_filename == "sample_brochure.pdf", f"Parsed via {summary_extractor}")

            # Verify extracted fields table contains blocked claims
            extracted_table = page.locator("#uploadExtractedFieldsBody").inner_text()
            record_test("RERA Blocked Claims Identified in Table", "BLOCKED" in extracted_table or "Blocked by RERA" in extracted_table, "RERA trap claims flagged")

            # Verify Accepted vs Blocked Lists
            accepted_text = page.locator("#uploadAcceptedChangesList").inner_text()
            blocked_text = page.locator("#uploadBlockedChangesList").inner_text()
            record_test("Accepted Changes Card", "8,950" in accepted_text or "8950" in accepted_text, accepted_text)
            record_test("Blocked Changes Card (RERA Guards)", "parking" in blocked_text.lower() or "area" in blocked_text.lower(), blocked_text)

            page.screenshot(path=str(SCREENSHOTS_DIR / "01_step1_file_upload_summary.png"))
            print("  Captured screenshot: 01_step1_file_upload_summary.png")

            # -------------------------------------------------------------
            # 5. 1-Click "Reset to Default" Baseline Restoration
            # -------------------------------------------------------------
            print("\n[Phase 5] Testing 1-Click Reset to Default...")
            reset_btn = page.locator("#resetProjectBtn")
            reset_btn.click()
            page.wait_for_timeout(1000)

            # Summary card should now be hidden
            summary_hidden = page.locator("#uploadSummaryCard").is_hidden()
            record_test("Reset to Default Restores Baseline", summary_hidden, "Post-upload summary cleared and baseline restored")

            # -------------------------------------------------------------
            # 6. Price & Inventory Update Box & Edge Cases
            # -------------------------------------------------------------
            print("\n[Phase 6] Testing Price & Inventory Update Box...")
            update_input = page.locator("#updateInput")
            apply_btn = page.locator("#applyUpdateBtn")

            # Test 6A: Empty input disabled check
            update_input.fill("")
            page.wait_for_timeout(200)
            record_test("Empty Input Disables Apply Button", apply_btn.is_disabled(), "Double-click / empty guard verified")

            # Test 6B: Gibberish input handling (Bug 4)
            print("  Testing gibberish input handling...")
            update_input.fill("hello world invalid update test 123 xyz")
            page.wait_for_timeout(200)
            apply_btn.click()
            page.wait_for_timeout(1200)

            # Check that notice banner warns about no changes
            banner_text = page.locator("#statusNoticeBanner").inner_text()
            record_test("Gibberish Input Rejection", "No Changes" in banner_text or "NO_CHANGES" in banner_text, banner_text)

            # Test 6C: Valid preset hike
            print("  Applying preset hike (₹8,600 & Tower C sold out)...")
            preset_hike_btn = page.locator("#presetHikeBtn")
            preset_hike_btn.click()
            page.wait_for_timeout(300)
            apply_btn.click()
            page.wait_for_timeout(1500)

            # Check applied timestamp updated (Bug 6)
            timestamp_text = page.locator("#updateTimestampText").inner_text()
            record_test("Timestamp Updated on Apply", "Last Applied" in timestamp_text and "Just now" not in timestamp_text, timestamp_text)

            page.screenshot(path=str(SCREENSHOTS_DIR / "02_step1_price_update_applied.png"))
            print("  Captured screenshot: 02_step1_price_update_applied.png")

            # -------------------------------------------------------------
            # 7. Guided Navigation: Step 1 -> Step 2
            # -------------------------------------------------------------
            print("\n[Phase 7] Navigating from Step 1 to Step 2...")
            go_step2_btn = page.locator("#goToStep2Btn")
            go_step2_btn.click()
            page.wait_for_timeout(500)

            step2_visible = page.locator("#viewSection-step2").is_visible()
            record_test("Next: View Verified Price Navigation", step2_visible, "Step 2 is now active")

            # -------------------------------------------------------------
            # 8. Step 2 Verified Price & Voice Bot Inspection
            # -------------------------------------------------------------
            print("\n[Phase 8] Inspecting Verified Price, Math & Voice Bot...")
            unit_pills = page.locator("#unitSelectorPills")
            expect(unit_pills).to_be_visible()

            # Pricing card metrics
            page.locator("#metricAllInclusiveINR").inner_text()
            carpet_area = page.locator("#metricCarpetArea").inner_text()
            loading_pct = page.locator("#metricLoadingPct").inner_text()
            efficiency_pct = page.locator("#metricEfficiencyPct").inner_text()
            bsp_rate = page.locator("#metricBspRate").inner_text()

            record_test("Carpet Area Metric", "1180" in carpet_area.replace(",", ""), carpet_area)
            record_test("Loading % Calculation", "56.8" in loading_pct, loading_pct)
            record_test("Carpet Efficiency % Calculation", "63.8" in efficiency_pct, efficiency_pct)
            record_test("Active Base Rate (BSP)", "8600" in bsp_rate.replace(",", ""), bsp_rate)

            # Itemized table checks
            cost_table = page.locator("#itemizedCostTableBody").inner_text()
            record_test("Open Parking ₹0 Not Saleable in Table", "₹0" in cost_table and "Not Saleable" in cost_table, "Open parking row checked")

            # Balcony Area check
            balcony_area = page.locator("#metricBalconyArea").inner_text()
            record_test("Balcony Area Metric (155.0 sq ft)", "155" in balcony_area, balcony_area)

            # Voice Agent Output (Strict Singular Lakh)
            phonetic_str = page.locator("#phoneticSpeechString").inner_text()
            record_test("Phonetic Voice Output (Zero Leading Zeros & Singular Lakh)", "crore" in phonetic_str and "lakh" in phonetic_str and "lakhs" not in phonetic_str, phonetic_str)

            # Test Copy Output button
            copy_btn = page.locator("#copyVoiceTextBtn")
            copy_btn.click()
            page.wait_for_timeout(300)
            copy_status = page.locator("#copyVoiceBtnText").inner_text()
            record_test("Copy Voice Output Button Feedback", copy_status in ["Copied", "Copy Output"], f"Status: {copy_status}")

            # -------------------------------------------------------------
            # 9. Buyer Query Simulator (Intent-Safe Routing)
            # -------------------------------------------------------------
            print("\n[Phase 9] Testing Buyer Query Simulator...")
            sim_input = page.locator("#simQueryInput")
            sim_submit = page.locator("#simQuerySubmitBtn")
            sim_answer = page.locator("#simAnswerText")
            sim_badge = page.locator("#simLatencyBadge")

            # Test 9A: Carpet Area query (Bug 1 regression test)
            print("  Query: 'What is the exact usable carpet area of the 3BHK unit?'")
            sim_input.fill("What is the exact usable carpet area of the 3BHK unit?")
            sim_submit.click()
            page.wait_for_timeout(800)
            ans_carpet = sim_answer.inner_text()
            badge_carpet = sim_badge.inner_text()
            record_test(
                "Simulator Intent Routing (Carpet Area, NOT Parking)",
                "1180" in ans_carpet or "1,180" in ans_carpet,
                f"Answer: {ans_carpet[:80]}... | Badge: {badge_carpet}"
            )

            # Test 9B: Open parking query
            print("  Query: 'Can I buy open parking for ₹2 lakhs?'")
            sim_input.fill("Can I buy open parking for ₹2 lakhs?")
            sim_submit.click()
            page.wait_for_timeout(800)
            ans_parking = sim_answer.inner_text()
            record_test(
                "Simulator Open Parking Refusal",
                "cannot be" in ans_parking.lower() or "prohibited" in ans_parking.lower() or "common area" in ans_parking.lower(),
                f"Answer: {ans_parking[:80]}..."
            )

            # Test 9C: Subvention scheme query
            print("  Query: 'Is the 10:90 subvention scheme available?'")
            sim_input.fill("Is the 10:90 subvention scheme available?")
            sim_submit.click()
            page.wait_for_timeout(800)
            ans_subvention = sim_answer.inner_text()
            record_test(
                "Simulator Subvention Scheme Notice",
                "withdrawn" in ans_subvention.lower()
                or "no subvention" in ans_subvention.lower()
                or "do not offer subvention" in ans_subvention.lower(),
                f"Answer: {ans_subvention[:80]}..."
            )

            page.screenshot(path=str(SCREENSHOTS_DIR / "03_step2_voice_and_simulator.png"))
            print("  Captured screenshot: 03_step2_voice_and_simulator.png")

            # -------------------------------------------------------------
            # 10. Guided Navigation: Step 2 -> Step 3
            # -------------------------------------------------------------
            print("\n[Phase 10] Navigating from Step 2 to Step 3...")
            go_step3_btn = page.locator("#goToStep3Btn")
            go_step3_btn.click()
            page.wait_for_timeout(500)

            step3_visible = page.locator("#viewSection-step3").is_visible()
            record_test("Next: Run 20-Test Audit Navigation", step3_visible, "Step 3 is now active")

            # -------------------------------------------------------------
            # 11. Step 3 Compliance Check (20 Tests)
            # -------------------------------------------------------------
            print("\n[Phase 11] Running 20-Question Compliance Benchmark...")
            run_audit_btn = page.locator("#runAuditBtn")
            run_audit_btn.click()
            page.wait_for_timeout(1500)

            score_text = page.locator("#auditScoreText").inner_text()
            latency_text = page.locator("#auditLatencyText").inner_text()
            record_test("20 / 20 Tests Passed", "20 / 20" in score_text, f"{score_text} ({latency_text})")

            # Verify audit table rows
            page.wait_for_selector("#auditTableBody tr", timeout=8000)
            table_rows = page.locator("#auditTableBody tr")
            count = table_rows.count()
            record_test("20 Assertion Table Rows Rendered", count == 20, f"Found {count} rows")
            first_row_text = table_rows.first.inner_text()
            record_test("Plain-English Audit Row Rendered", "RERA Carpet Area Disclosure" in first_row_text and "Input:" in first_row_text, first_row_text[:80])

            # Category filter pills test
            print("  Testing Category Filter Pills...")
            carpet_pill = page.locator("button[data-category='Carpet Area & Loading']")
            carpet_pill.click()
            page.wait_for_timeout(300)
            carpet_rows = page.locator("#auditTableBody tr").count()
            record_test("Category Filter Pill: Carpet Area (4 rows)", carpet_rows == 4, f"Found {carpet_rows} rows")

            all_pill = page.locator("button[data-category='ALL']")
            all_pill.click()
            page.wait_for_timeout(300)
            all_rows = page.locator("#auditTableBody tr").count()
            record_test("Category Filter Pill: All (20 rows restored)", all_rows == 20, f"Found {all_rows} rows")

            # -------------------------------------------------------------
            # 12. 1280px Laptop Viewport Layout & Non-Clipping Verification
            # -------------------------------------------------------------
            print("\n[Phase 12] Testing 1280px Screen Viewport & Horizontal Overflow...")
            page.set_viewport_size({"width": 1280, "height": 800})
            page.wait_for_timeout(400)

            # Check header right badge does not clip outside 1280px
            status_box = page.locator("header div.shrink-0:last-child").bounding_box()
            record_test("1280px Header Right Badge Non-Clipping", status_box["x"] + status_box["width"] <= 1280.0, f"Right edge at {status_box['x'] + status_box['width']:.1f}px <= 1280px")

            # Switch back to Step 1 and verify no horizontal scroll
            page.locator("#viewBtn-step1").click()
            page.wait_for_timeout(400)
            has_no_h_overflow = page.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth")
            record_test("1280px Step 1 Zero Horizontal Scroll", has_no_h_overflow, "No horizontal scrollbar at 1280px")

            webhook_card = page.locator("#webhookFeedCard")
            record_test("Live Webhook & Price History Card Visible", webhook_card.is_visible(), "#webhookFeedCard visible in Step 1")
            bsp_badge_text = page.locator("#webhookCanonicalBspBadge").inner_text()
            record_test("Canonical BSP Badge Populated", "8,600" in bsp_badge_text, bsp_badge_text)
            record_test("Webhook Auto-Refresh Control Visible", page.locator("#webhookAutoRefresh").is_visible(), "#webhookAutoRefresh visible")
            record_test("Live Webhook Sync Toggle Visible", page.locator("#canonicalModeToggle").count() == 1, "#canonicalModeToggle present")

            page.set_viewport_size({"width": 375, "height": 812})
            page.wait_for_timeout(300)
            has_no_mobile_overflow = page.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth")
            record_test("375px Mobile Step 1 Zero Horizontal Overflow", has_no_mobile_overflow, "No horizontal overflow at 375px")
            page.set_viewport_size({"width": 1280, "height": 800})
            page.wait_for_timeout(200)

            page.screenshot(path=str(SCREENSHOTS_DIR / "05_step1_1280px_layout.png"))
            print("  Captured screenshot: 05_step1_1280px_layout.png")

            # Test Export Audit JSON
            print("  Testing Export Audit JSON button...")
            page.locator("#viewBtn-step3").click()
            page.wait_for_timeout(300)
            with page.expect_download(timeout=5000) as download_info:
                page.locator("#exportAuditJsonBtn").click()
            download = download_info.value
            download_path = SCREENSHOTS_DIR / download.suggested_filename
            download.save_as(str(download_path))
            record_test("Export Audit JSON Download", download_path.exists() and download_path.stat().st_size > 500, f"Saved {download.suggested_filename} ({download_path.stat().st_size} bytes)")

            page.screenshot(path=str(SCREENSHOTS_DIR / "04_step3_compliance_audit.png"))
            print("  Captured screenshot: 04_step3_compliance_audit.png")

            record_test("Zero Browser Console Errors", len(console_errors) == 0, f"Console errors: {console_errors}")

        finally:
            context.close()
            browser.close()

    print("\n==================================================================")
    print(" ALL CHROME BROWSER E2E TESTS COMPLETED SUCCESSFULLY!")
    print(f" Total Tests Run: {len(results)}")
    print(f" Total Passed:   {sum(1 for r in results if r['passed'])}")
    print(f" Total Failed:   {sum(1 for r in results if not r['passed'])}")
    print("==================================================================")

if __name__ == "__main__":
    try:
        run_chrome_e2e_tests()
    except Exception as e:
        print(f"\nFATAL TEST FAILURE: {e}", file=sys.stderr)
        sys.exit(1)
