"""Platform-specific join & audio-enable adapters for Playwright."""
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
                loc.click(timeout=timeout)
                loc.fill("", timeout=timeout)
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


def _fill_skyroom_nickname_modal(page, nickname: str, log=print) -> bool:
    """Finds Skyroom's Nickname popup input (ignoring chat box), fills it, and clicks OK."""
    nickname = (nickname or "").strip()
    if len(nickname) < 3:
        nickname = "دانشجو"

    modal_input_selectors = [
        '.dlg input',
        '.dialog input',
        '.modal input',
        '[role="dialog"] input',
        'input[name="nickname"]',
        'input[name="nick"]',
        'input[placeholder*="Nickname" i]',
        'input[placeholder*="نام"]',
    ]

    ok_selectors = [
        '.dlg button:has-text("OK")',
        '.dlg button:has-text("تایید")',
        '.dlg button:has-text("تأیید")',
        '.dialog button:has-text("OK")',
        '.dialog button:has-text("تایید")',
        '[role="dialog"] button:has-text("OK")',
        '[role="dialog"] button:has-text("تایید")',
        'button:has-text("OK")',
        'button:has-text("تایید")',
        'button:has-text("تأیید")',
        'button:has-text("باشه")',
        '.btn-ok',
    ]

    # Wait up to ~30s for the Nickname modal to appear inside the loaded room
    for attempt in range(15):
        target_input = None

        # 1. Try explicit modal selectors first
        for sel in modal_input_selectors:
            try:
                loc = page.locator(sel).first
                if loc.is_visible(timeout=500):
                    target_input = loc
                    log(f"[Adapter/Skyroom] Found nickname input via: {sel}")
                    break
            except Exception:
                continue

        # 2. Fallback: find visible input in page excluding chat/search fields
        if target_input is None:
            try:
                has_nick_modal = page.locator(
                    'text=/Nickname|نام مستعار|نام نمایشی|3 characters/i'
                ).first.is_visible(timeout=500)
                if has_nick_modal:
                    inputs = page.locator(
                        'input:not([type="hidden"]):not([type="checkbox"]):not([type="radio"]):not([type="file"])'
                    )
                    count = inputs.count()
                    for i in range(count):
                        cand = inputs.nth(i)
                        if not cand.is_visible(timeout=300):
                            continue
                        ph = (cand.get_attribute("placeholder") or "").lower()
                        if "message" in ph or "پیام" in ph or "search" in ph or "جستجو" in ph:
                            continue
                        target_input = cand
                        log(f"[Adapter/Skyroom] Found nickname input via fallback index={i}")
                        break
            except Exception:
                pass

        if target_input is not None:
            try:
                target_input.click(timeout=3000)
                time.sleep(0.3)
                target_input.fill("", timeout=3000)
                target_input.type(nickname, delay=40)
                time.sleep(0.5)

                cur_val = target_input.input_value(timeout=2000)
                if len(cur_val.strip()) < 3:
                    target_input.fill(nickname, timeout=3000)
                    time.sleep(0.3)

                log(f"[Adapter/Skyroom] Entered nickname: {nickname}")

                clicked_ok = safe_click(page, ok_selectors, timeout=2500, log=log)
                if not clicked_ok:
                    target_input.press("Enter")
                    log("[Adapter/Skyroom] Pressed Enter on nickname input")

                time.sleep(2.5)

                still_open = False
                try:
                    still_open = page.locator(
                        'text=/Nickname|نام مستعار|3 characters/i'
                    ).first.is_visible(timeout=1000)
                except Exception:
                    still_open = False

                if not still_open:
                    log("[Adapter/Skyroom] Nickname modal dismissed successfully!")
                    return True
                else:
                    log("[Adapter/Skyroom] Modal still open, retrying...")
            except Exception as e:
                log(f"[Adapter/Skyroom] Error filling nickname (attempt {attempt + 1}): {e}")

        time.sleep(2)

    return False


def _handle_skyroom(page, guest_name, username, password, log):
    nickname = (guest_name or "").strip()
    if len(nickname) < 3:
        nickname = "دانشجو"

    if username and password:
        safe_fill(page, ['input[name="username"]', 'input[type="text"]', '#username'], username, log=log)
        safe_fill(page, ['input[name="password"]', 'input[type="password"]', '#password'], password, log=log)
        safe_click(page, ['button[type="submit"]', 'button:has-text("ورود")', 'button:has-text("Login")'], log=log)
    else:
        safe_click(page, [
            'button:has-text("مهمان")',
            'a:has-text("مهمان")',
            'button:has-text("Guest")',
            'a:has-text("Guest")',
            '#btn_guest',
        ], timeout=6000, log=log)

    handled = _fill_skyroom_nickname_modal(page, nickname, log=log)
    if not handled:
        safe_click(page, [
            'button:has-text("تایید")',
            'button:has-text("باشه")',
            'button:has-text("OK")',
            '.btn-ok',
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
        
