"""Retakes the guide's screenshots from the demo panel (dev/guide_demo.py).

    python dev/guide_shots.py [http://127.0.0.1:8099] [only,these,names]

Each picture is taken on a computer-sized window into panel/static/guide/ and on a
phone-sized one into panel/static/guide/phone/; the guide shows whichever matches
the screen it's read on. Uses the installed Chrome, so nothing to download.
The Discord pictures aren't retaken here.
"""
import shutil
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099"
ONLY = set(sys.argv[2].split(",")) if len(sys.argv) > 2 else None
GUIDE = Path(__file__).resolve().parent.parent / "panel" / "static" / "guide"
ROOK = "a0b1c2d3-e4f5-4a6b-8c7d-9e0f1a2b3c4d"
failed = []


def around(page, selectors, pad=12):
    boxes = [page.locator(s).first.bounding_box() for s in selectors]
    x = max(0, min(b["x"] for b in boxes) - pad)
    y = max(0, min(b["y"] for b in boxes) - pad)
    right = min(page.viewport_size["width"], max(b["x"] + b["width"] for b in boxes) + pad)
    bottom = max(b["y"] + b["height"] for b in boxes) + pad
    return {"x": x, "y": y, "width": right - x, "height": bottom - y}


def mark(page, selector):
    page.locator(selector).first.evaluate("el => { el.style.outline = '3px solid #e74c3c'; el.style.outlineOffset = '3px'; }")


def unmark(page):
    page.evaluate("document.querySelectorAll('[style*=outline]').forEach(el => { el.style.outline = ''; el.style.outlineOffset = ''; })")


def take(page, phone, out):
    def shot(name, target=None, full=False):
        if ONLY and name not in ONLY:
            return
        options = {"path": str(out / f"{name}.jpg"), "type": "jpeg", "quality": 72 if phone else 82}
        try:
            if target is None:
                page.screenshot(full_page=full, **options)
            elif isinstance(target, str):
                page.locator(target).first.screenshot(**options)
            elif isinstance(target, dict):
                page.screenshot(clip=target, **options)
            else:
                target.screenshot(**options)
            print("phone" if phone else "desk ", name)
        except Exception as err:
            failed.append(f"{'phone' if phone else 'desk'} {name}: {str(err).splitlines()[0]}")

    def step(fn):
        try:
            fn()
        except Exception as err:
            failed.append(f"{'phone' if phone else 'desk'} step {fn.__name__}: {str(err).splitlines()[0]}")

    def open_(url, wait=700):
        page.goto(BASE + url)
        page.wait_for_timeout(wait)
        if page.locator(".tour-skip:visible").count():
            page.click(".tour-skip")
            page.wait_for_timeout(200)

    page.goto(BASE + "/login")
    page.fill("input[name=username]", "gazlagom")
    shot("login")
    page.fill("input[name=password]", "guide-demo-1")
    with page.expect_navigation():
        page.click("form.login button[type=submit]")
    page.evaluate("try { localStorage.clear() } catch (e) {}")
    page.request.post(BASE + "/tour/done", headers={"X-CSRF": page.evaluate("document.querySelector('input[name=csrf]')?.value || ''")})

    def home():
        open_("/", 1500)
        shot("dashboard")
        shot("cards", ".ctl-card")
        if phone:
            page.click("nav.dock details.dock-more summary")
            page.wait_for_timeout(300)
            h, w = page.viewport_size["height"], page.viewport_size["width"]
            shot("dock", {"x": 0, "y": h - 460, "width": w, "height": 460})
            page.click("nav.dock details.dock-more summary")
        else:
            shot("menu", "header.bar")
        page.click("details.bell summary")
        page.wait_for_timeout(250)
        shot("topbar", around(page, ["header.bar", "details.bell .pop"], 6) if not phone else around(page, ["details.bell .pop"], 8))
        page.click("details.bell summary")
    step(home)

    def live():
        open_("/live/eu1", 1800)
        shot("live")
        page.select_option("[data-map-range]", "24h")
        page.wait_for_timeout(900)
        dot = page.locator(".leaflet-interactive").first
        if dot.count():
            dot.click(force=True)
            page.wait_for_timeout(400)
        shot("map", ".ctl-map-panel" if not phone else ".live-map")
        if phone:
            page.click("[data-sheet-toggle]")
            page.wait_for_timeout(400)
        page.click("[data-side-tab=feed]")
        page.wait_for_timeout(300)
        shot("side-feed", ".live-side .ctl-panel")
        page.locator(".live-side [data-show=sus]").click()
        page.wait_for_timeout(300)
        shot("feed-sus", ".live-side .ctl-panel")
        page.locator(".live-side [data-show=all]").click()
        page.click("[data-side-tab=players]")
    step(live)

    def server():
        open_("/server/eu1", 1500)
        shot("server-page")
        shot("server-tabs", around(page, [".srv-stats", ".srv-tabs"]))
        open_("/server/eu1#live", 900)
        mark(page, "[data-tab-panel=live] details.kick-pick summary")
        shot("players-pane", "[data-tab-panel=live] section:has(details.kick-pick)")
        unmark(page)
        shot("feed", "[data-tab-panel=live] section:has(.filters)")
        open_("/server/eu1#health", 600)
        shot("health", "[data-tab-panel=health] section")
        open_("/server/eu1/monitor", 800)
        shot("monitor")
        open_("/server/eu1#history", 600)
        shot("history", "[data-tab-panel=history] section")
        with page.expect_navigation():
            page.locator("[data-tab-panel=history] tbody tr").last.locator("a").first.click()
        page.wait_for_timeout(400)
        shot("game")
    step(server)

    def watch():
        open_("/alerts?days=30", 700)
        shot("watch")
        shot("watch-case", "article.case")
        open_("/players/unusual", 500)
        shot("unusual")
    step(watch)

    def players():
        open_("/players?q=rook", 500)
        shot("players-search")
        open_("/player/" + ROOK, 600)
        shot("player")
        open_("/player/" + ROOK + "#record", 500)
        shot("player-notes", "section.rec-log")
        open_("/player/" + ROOK + "#connections", 500)
        shot("player-connections", "[data-tab-panel=connections] section.card")
    step(players)

    def bans():
        open_("/bans", 500)
        if not page.locator("details.ban-new[open]").count():
            page.click("details.ban-new summary")
        page.locator("[data-player-search]").press_sequentially("ro", delay=80)
        page.wait_for_selector(".suggest:not([hidden]) li")
        page.wait_for_timeout(250)
        shot("ban-typing", around(page, ["details.ban-new", ".suggest"]))
        page.locator(".suggest li").first.dispatch_event("mousedown")
        page.select_option("select[name=duration]", "604800")
        page.fill("input[name=reason]", "TK after a warning")
        page.wait_for_timeout(200)
        shot("ban-form", "details.ban-new")
        page.click("details.ban-new summary")
        page.wait_for_timeout(200)
        shot("bans-list", "section.ban-list")
    step(bans)

    for url, name in (("/audit", "audit"), ("/network", "box"), ("/attacks", "attacks"), ("/settings", "settings"),
                      ("/settings/pictures", "pictures"), ("/users", "users"), ("/users/2/access", "access"), ("/account", "account")):
        def page_shot(url=url, name=name):
            open_(url, 600)
            shot(name)
        page_shot.__name__ = name
        step(page_shot)


with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome")
    (GUIDE / "phone").mkdir(parents=True, exist_ok=True)
    phone = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
    take(phone.new_page(), True, GUIDE / "phone")
    phone.close()
    if not ONLY or "dock" in ONLY:
        shutil.copyfile(GUIDE / "phone" / "dock.jpg", GUIDE / "dock.jpg")
    desk = browser.new_context(viewport={"width": 1366, "height": 820})
    take(desk.new_page(), False, GUIDE)
    desk.close()
    browser.close()

for line in failed:
    print("FAILED", line)
