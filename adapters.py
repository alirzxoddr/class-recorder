"""Platform-specific join & audio-enable adapters for Playwright."""
import os
import time
from pathlib import Path
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse


def safe_click(page, selectors, timeout=4000, log=print):
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=timeout):
                loc.click(timeout=timeout)
                log(f"[Adapter] Clicked: {sel}")
                return True
        except Exception:
            continue
    return False


def safe_fill(page, selectors, value, timeout=3000, log=print):
    if not value:
        return False
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=timeout):
                loc.fill(value, timeout=timeout)
                log(f"[Adapter] Filled {sel}")
                return True
        except Exception:
            continue
    return False


def prepare_url(url: str, platform: str) -> str:
    url = url.strip()
    if url == "test://builtin":
        test_file = (Path(__file__).resolve().parent / "test_page.html").as_uri()
        return test_file
    if platform == "adobe_connect":
        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        if "html-view" not in qs:
            qs["html-view"] = ["true"]
            new_query = urlencode(qs, doseq=True)
            url = urlunparse(parsed._replace(query=new_query))
    return url


def join_class(page, url: str, platform: str, guest_name: str = "دانشجو",
               username: str = "", password: str = "", join_selector: str = "",
               log=print):
    target_url = prepare_url(url, platform)
    log(f"[Adapter] Navigating to ({platform}): {target_url}")

    try:
        page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
    except Exception as e:
        log(f"[Adapter] Initial goto warning: {e}")

    time.sleep(5)

    if url.strip() == "test://builtin":
        try:
            page.mouse.click(640, 360)
        except Exception:
            pass
        time.sleep(2)
        log(f"[Adapter] Built-in test page active: {page.title()}")
        return

    if join_selector:
        safe_click(page, [join_selector], timeout=5000, log=log)
        time.sleep(3)

    if platform == "skyroom":
        _handle_skyroom(page, guest_name, username, password, log)
    elif platform == "bbb":
        _handle_bbb(page, guest_name, username, password, log)
    elif platform == "adobe_connect":
        _handle_adobe_connect(page, guest_name, username, password, log)
    elif platform == "google_meet":
        _handle_google_meet(page, guest_name, log)
    else:
        _handle_generic(page, log)

    # Benign click to satisfy Chromium audio autoplay policy
    try:
        page.mouse.click(20, 20)
    except Exception:
        pass

    time.sleep(3)
    try:
        log(f"[Adapter] Current page title: {page.title()}")
    except Exception:
        pass


def _handle_skyroom(page, guest_name, username, password, log):
    if username and password:
        safe_fill(page, ['input[name="username"]', 'input[type="text"]', '#username'], username, log=log)
        safe_fill(page, ['input[name="password"]', 'input[type="password"]', '#password'], password, log=log)
        safe_click(page, ['button[type="submit"]', 'button:has-text("ورود")', 'button:has-text("Login")'], log=log)
    else:
        safe_click(page, [
            'button:has-text("مهمان")',
            'a:has-text("مهمان")',
            'button:has-text("Guest")',
            '#btn_guest'
        ], timeout=5000, log=log)
        time.sleep(2)
        safe_fill(page, [
            'input[placeholder*="نام"]',
            'input[name="nickname"]',
            'input[type="text"]'
        ], guest_name or "دانشجو", timeout=4000, log=log)
        safe_click(page, [
            'button:has-text("ورود")',
            'button:has-text("ادامه")',
            'button:has-text("Enter")',
            'button[type="submit"]'
        ], timeout=4000, log=log)

    time.sleep(6)
    safe_click(page, [
        'button:has-text("تایید")',
        'button:has-text("باشه")',
        'button:has-text("OK")',
        '.btn-ok'
    ], timeout=3000, log=log)


def _handle_bbb(page, guest_name, username, password, log):
    if username and password:
        safe_fill(page, ['input[name="username"]', 'input[type="email"]', '#username'], username, log=log)
        safe_fill(page, ['input[name="password"]', 'input[type="password"]', '#password'], password, log=log)
        safe_click(page, ['button[type="submit"]', 'button:has-text("ورود")', 'button:has-text("Login")'], log=log)
        time.sleep(5)
    else:
        safe_fill(page, [
            'input[placeholder*="نام"]',
            'input[placeholder*="name" i]',
            'input[name="fullname"]',
            'input[type="text"]'
        ], guest_name or "Student", timeout=4000, log=log)
        safe_click(page, [
            'button:has-text("ورود")',
            'button:has-text("Join")',
            'button[type="submit"]'
        ], timeout=4000, log=log)

    log("[Adapter/BBB] Waiting for audio join dialog (Listen only)...")
    for _ in range(8):
        clicked = safe_click(page, [
            'button[aria-label*="Listen only" i]',
            'button[aria-label*="فقط شنونده"]',
            'button:has-text("Listen only")',
            'button:has-text("فقط شنونده")',
            'button:has-text("شنونده")',
            'i.icon-bbb-listen'
        ], timeout=3000, log=log)
        if clicked:
            break
        time.sleep(3)


def _handle_adobe_connect(page, guest_name, username, password, log):
    time.sleep(4)
    if username and password:
        safe_click(page, ['label:has-text("Registered")', 'input[value="registered"]'], timeout=3000, log=log)
        safe_fill(page, ['input[name="login"]', 'input[type="email"]', '#login'], username, log=log)
        safe_fill(page, ['input[name="password"]', 'input[type="password"]', '#password'], password, log=log)
        safe_click(page, ['button:has-text("Enter Room")', 'button:has-text("ورود")', 'input[type="submit"]'], log=log)
    else:
        safe_click(page, ['label:has-text("Guest")', 'label:has-text("مهمان")'], timeout=3000, log=log)
        safe_fill(page, [
            'input[name="guestName"]',
            'input[placeholder*="Name" i]',
            'input[placeholder*="نام"]',
            'input[type="text"]'
        ], guest_name or "Student", timeout=4000, log=log)
        safe_click(page, [
            'button:has-text("Enter Room")',
            'button:has-text("ورود به کلاس")',
            'button:has-text("ورود")',
            'input[type="submit"]',
            'button[type="submit"]'
        ], timeout=4000, log=log)
    time.sleep(8)


def _handle_google_meet(page, guest_name, log):
    safe_fill(page, ['input[placeholder*="Your name" i]', 'input[type="text"]'], guest_name or "Student", log=log)
    safe_click(page, [
        'button:has-text("Ask to join")',
        'button:has-text("Join now")',
        'span:has-text("Ask to join")'
    ], timeout=5000, log=log)
    time.sleep(5)


def _handle_generic(page, log):
    safe_click(page, [
        'button[aria-label*="Play" i]',
        'button.ytp-large-play-button',
        'button:has-text("Play")',
        'button:has-text("Start")',
        'button:has-text("پخش")',
        'button:has-text("ورود")'
    ], timeout=3000, log=log)
    try:
        page.evaluate("""() => {
            document.querySelectorAll('video, audio').forEach(el => {
                el.muted = false;
                el.volume = 1.0;
                el.play().catch(() => {});
            });
        }""")
    except Exception:
        pass
