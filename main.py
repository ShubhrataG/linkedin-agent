import asyncio
import json
import random
from datetime import datetime
from pathlib import Path
from playwright.async_api import async_playwright

COOKIES_FILE = Path(__file__).parent / "cookies.json"
SCREENSHOTS_DIR = Path(__file__).parent / "screenshots"
SCREENSHOTS_DIR.mkdir(exist_ok=True)

MESSAGE = (
    "I'm interested in working at your company and my stream is data engineer, "
    "I would like to connect and look for referrals."
)

PROFILES = [
    "https://www.linkedin.com/in/inna-b-totten-93726833/",
    "https://www.linkedin.com/in/ashleyblahnik/",
]


def ts():
    return datetime.now().strftime("%H%M%S")


async def screenshot(page, label: str):
    path = SCREENSHOTS_DIR / f"{ts()}_{label}.png"
    await page.screenshot(path=str(path), full_page=False)
    print(f"[📸] Screenshot saved: {path.name}")


async def save_cookies(context):
    cookies = await context.cookies()
    COOKIES_FILE.write_text(json.dumps(cookies, indent=2))
    print("[+] Session saved to cookies.json")


async def load_cookies(context):
    if not COOKIES_FILE.exists():
        return False
    cookies = json.loads(COOKIES_FILE.read_text())
    await context.add_cookies(cookies)
    return True


async def manual_login(playwright):
    browser = await playwright.chromium.launch(headless=False)
    context = await browser.new_context()
    page = await context.new_page()

    await page.goto("https://www.linkedin.com/login")
    await screenshot(page, "01_login_page")
    print("[*] Please log in to LinkedIn in the browser window.")
    print("[*] Waiting for you to reach the feed (up to 3 minutes)...")

    await page.wait_for_url("**/feed**", timeout=180_000)
    await screenshot(page, "02_logged_in_feed")
    print("[+] Login detected.")
    await save_cookies(context)
    await browser.close()


async def find_connect_button(page):
    """
    Return the profile's Connect link/button.
    LinkedIn renders this as an <a> tag with aria-label 'Invite [Name] to connect'
    and href='/preload/custom-invite/?vanityName=...'.
    """
    strategies = [
        # Primary: <a> with aria-label "Invite … to connect"
        lambda: page.locator("a[aria-label^='Invite'][aria-label$='to connect']").first,
        # Fallback: any link pointing to custom-invite
        lambda: page.locator("a[href*='custom-invite']").first,
        # Fallback: <button> variant (older LinkedIn layout)
        lambda: page.locator("button[aria-label^='Invite'][aria-label$='to connect']").first,
    ]
    for strategy in strategies:
        try:
            btn = strategy()
            if await btn.is_visible(timeout=2_000):
                return btn
        except Exception:
            continue
    return None


async def handle_connect_modal(page, slug: str, message: str) -> bool:
    """
    After clicking Connect, handle whatever modal LinkedIn shows.
    Returns True if the request was sent.
    """
    await asyncio.sleep(0.3)
    await screenshot(page, f"{slug}_modal_state")

    # Prefer operating inside the dialog scope if one exists
    dialog = page.locator("[role='dialog']").first
    scope = dialog if await dialog.is_visible(timeout=2_000) else page

    # Case A: "Add a note" button — click to reveal textarea
    try:
        add_note_btn = scope.locator(
            "button:has-text('Add a note'), button[aria-label*='note' i]"
        ).first
        if await add_note_btn.is_visible(timeout=3_000):
            await add_note_btn.click()
            await asyncio.sleep(0.8)
            print("[~] Clicked 'Add a note'")
    except Exception:
        pass

    # Case B: textarea is visible (directly or after clicking Add a note)
    try:
        textarea = scope.locator("textarea").first
        if await textarea.is_visible(timeout=4_000):
            await textarea.fill(message)
            await asyncio.sleep(random.uniform(0.5, 1.0))
            await screenshot(page, f"{slug}_message_typed")

            send_btn = scope.locator(
                "button:has-text('Send'), button[aria-label*='send' i]"
            ).last
            await send_btn.wait_for(timeout=5_000)
            await send_btn.click()
            await asyncio.sleep(1.5)
            await screenshot(page, f"{slug}_request_sent")
            print("[+] Connection request sent with note.")
            return True
    except Exception as e:
        await screenshot(page, f"{slug}_modal_error")
        print(f"[!] Modal handling failed: {e}")

    # Case C: send without note as last resort
    try:
        send_btn = scope.locator("button:has-text('Send without a note')").first
        if await send_btn.is_visible(timeout=2_000):
            await send_btn.click()
            await asyncio.sleep(1.5)
            await screenshot(page, f"{slug}_sent_without_note")
            print("[~] Sent without note (textarea not available).")
            return True
    except Exception:
        pass

    await screenshot(page, f"{slug}_send_failed")
    return False


async def send_connection_request(page, profile_url: str, message: str):
    slug = profile_url.rstrip("/").split("/")[-1][:20]
    print(f"\n[>] Visiting {profile_url}")
    await page.goto(profile_url)
    await page.wait_for_load_state("domcontentloaded")
    await asyncio.sleep(random.uniform(2.5, 4.0))
    await screenshot(page, f"{slug}_profile_loaded")

    # Try direct Connect button first
    btn = await find_connect_button(page)

    # If not found, try the "More" overflow menu
    if btn is None:
        try:
            more = page.locator("button").filter(has_text="More").first
            if await more.is_visible(timeout=3_000):
                await more.click()
                await asyncio.sleep(0.8)
                await screenshot(page, f"{slug}_more_menu_open")
                connect_item = page.locator("[role='menuitem']:has-text('Connect')").first
                if await connect_item.is_visible(timeout=3_000):
                    await connect_item.click()
                    sent = await handle_connect_modal(page, slug, message)
                    if not sent:
                        print("[!] Could not complete request via More menu.")
                    return
        except Exception as e:
            print(f"[!] More-menu attempt failed: {e}")

    if btn is None:
        await screenshot(page, f"{slug}_connect_not_found")
        print("[!] Skipping — Connect button not available (already connected / pending / not found)")
        return

    print("[+] Connect link found.")
    await screenshot(page, f"{slug}_connect_found")

    # Extract the href and navigate directly — more reliable than clicking a React link
    href = await btn.get_attribute("href")
    if href and "custom-invite" in href:
        invite_url = f"https://www.linkedin.com{href}" if href.startswith("/") else href
        print(f"[~] Navigating to invite URL: {invite_url}")
        await page.goto(invite_url)
        await page.wait_for_load_state("domcontentloaded")
        await asyncio.sleep(1.5)
    else:
        # Fallback: plain click
        await btn.scroll_into_view_if_needed()
        await asyncio.sleep(0.4)
        await btn.click()
        try:
            await page.wait_for_selector("[role='dialog']", timeout=5_000)
        except Exception:
            pass

    sent = await handle_connect_modal(page, slug, message)
    if not sent:
        print("[!] Could not complete connection request.")
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass


async def main():
    async with async_playwright() as pw:
        # Step 1: Login if needed
        if not COOKIES_FILE.exists():
            print("[*] No saved session. Opening browser for manual login...")
            await manual_login(pw)

        # Step 2: Launch browser with saved session
        browser = await pw.chromium.launch(headless=False)
        context = await browser.new_context()
        await load_cookies(context)
        page = await context.new_page()

        await page.goto("https://www.linkedin.com/feed/")
        await page.wait_for_load_state("domcontentloaded")
        await asyncio.sleep(2)
        await screenshot(page, "03_session_check")

        if "login" in page.url or "authwall" in page.url:
            await screenshot(page, "04_session_expired")
            print("[!] Session expired. Deleting stale cookies — please run the script again.")
            COOKIES_FILE.unlink(missing_ok=True)
            await browser.close()
            return

        print("[+] Session active. Starting connection requests...\n")

        # Step 3: Process each profile
        for profile_url in PROFILES:
            await send_connection_request(page, profile_url, MESSAGE)
            delay = random.uniform(8, 15)
            print(f"[~] Waiting {delay:.1f}s before next profile...")
            await asyncio.sleep(delay)

        await screenshot(page, "99_final_state")
        await browser.close()
        print("\n[✓] All done. Screenshots saved in ./screenshots/")


if __name__ == "__main__":
    asyncio.run(main())
