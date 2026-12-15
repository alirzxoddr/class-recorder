"""Headless Linux Cloud Class Recorder (Xvfb + PulseAudio + Playwright + FFmpeg) with Auto-Stop."""
import datetime
import html
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright
from adapters import join_class
from uploader import (
    detect_audio_level,
    get_duration_seconds,
    tg_send_file,
    tg_send_message,
    tg_send_photo,
)

TEHRAN_TZ = datetime.timezone(datetime.timedelta(hours=3, minutes=30))
OUT_DIR = Path("output")

# Phrases that clearly indicate the instructor ended the class or disconnected the room
END_SESSION_PHRASES = [
    # BigBlueButton (FA / EN)
    "این جلسه به پایان رسید",
    "جلسه به پایان رسید",
    "نشست به پایان رسید",
    "کلاس به پایان رسید",
    "شما از جلسه خارج شدید",
    "شما از کلاس خارج شدید",
    "شما از نشست خارج شدید",
    "this session has ended",
    "meeting has ended",
    "the meeting has ended",
    "session has ended",
    "you have been logged out",
    "you have left the meeting",
    "you have been removed from the meeting",
    "host has ended the meeting",
    "host ended the meeting",
    # Skyroom (FA / EN)
    "اتاق بسته شد",
    "اتاق بسته شده",
    "اتاق غیرفعال است",
    "شما از اتاق خارج شدید",
    "room is closed",
    # Google Meet
    "you left the meeting",
    "the call ended",
    "everyone else has left",
]


def tehran_now() -> datetime.datetime:
    return datetime.datetime.now(TEHRAN_TZ)


def slugify(text: str) -> str:
    cleaned = re.sub(r"[^\w\u0600-\u06FF\-]+", "_", text.strip())
    return cleaned.strip("_")[:60] or "class"


def setup_pulseaudio():
    """Creates a clean virtual speaker sink (DBus/ALSA-free fallback included for headless CI)."""
    runtime_dir = f"/tmp/runtime-{os.getuid()}"
    os.makedirs(runtime_dir, mode=0o700, exist_ok=True)
    os.environ["XDG_RUNTIME_DIR"] = runtime_dir
    os.environ["PULSE_RUNTIME_PATH"] = os.path.join(runtime_dir, "pulse")

    subprocess.run(["pulseaudio", "--kill"], stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    time.sleep(1)

    subprocess.Popen(
        [
            "pulseaudio", "--daemonize=no", "-n",
            "--exit-idle-time=-1", "--disallow-exit",
            "--load=module-native-protocol-unix",
            "--load=module-null-sink sink_name=virtual_speaker sink_properties=device.description=Virtual_Speaker",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(2)

    check = subprocess.run(["pactl", "list", "short", "sources"], capture_output=True, text=True)
    if check.returncode != 0 or "virtual_speaker.monitor" not in check.stdout:
        subprocess.run(["pulseaudio", "--start", "--exit-idle-time=-1", "--disallow-exit"], stderr=subprocess.DEVNULL)
        time.sleep(2)
        subprocess.run(
            ["pactl", "load-module", "module-null-sink", "sink_name=virtual_speaker"],
            check=False
        )

    subprocess.run(["pactl", "set-default-sink", "virtual_speaker"], check=True)
    os.environ["PULSE_SINK"] = "virtual_speaker"

    sources = subprocess.run(["pactl", "list", "short", "sources"], capture_output=True, text=True)
    print(f"[PulseAudio] Sources ready:\n{sources.stdout.strip()}")
    if "virtual_speaker.monitor" not in sources.stdout:
        raise RuntimeError("virtual_speaker.monitor was not created properly!")


def start_xvfb(display=":99", resolution="1280x720x24"):
    proc = subprocess.Popen(
        ["Xvfb", display, "-screen", "0", resolution, "-ac", "+extension", "GLX", "+render", "-noreset"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    os.environ["DISPLAY"] = display
    time.sleep(2)
    if proc.poll() is not None:
        raise RuntimeError("Xvfb failed to start!")
    print(f"[Xvfb] Running on {display} ({resolution})")
    return proc


def start_ffmpeg(mkv_path: Path, record_mode: str, duration_sec: int, log_handle, display=":99"):
    if record_mode == "audio_only":
        cmd = [
            "ffmpeg", "-y",
            "-f", "pulse", "-i", "virtual_speaker.monitor",
            "-t", str(duration_sec),
            "-af", "aresample=async=1:first_pts=0",
            "-c:a", "aac", "-b:a", "96k", "-ac", "1", "-ar", "44100",
            str(mkv_path)
        ]
    else:
        cmd = [
            "ffmpeg", "-y",
            "-thread_queue_size", "512",
            "-f", "x11grab", "-video_size", "1280x720", "-framerate", "12", "-i", f"{display}.0",
            "-thread_queue_size", "512",
            "-f", "pulse", "-i", "virtual_speaker.monitor",
            "-t", str(duration_sec),
            "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage",
            "-g", "60", "-crf", "28", "-pix_fmt", "yuv420p",
            "-af", "aresample=async=1:first_pts=0",
            "-c:a", "aac", "-b:a", "96k", "-ac", "1", "-ar", "44100",
            str(mkv_path)
        ]

    print(f"[FFmpeg] Starting recording ({record_mode}) for max {duration_sec}s -> {mkv_path}")
    return subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=log_handle,
    )


def stop_ffmpeg_gracefully(proc):
    if proc is None or proc.poll() is not None:
        return
    print("[FFmpeg] Sending graceful stop ('q')...")
    try:
        if proc.stdin:
            proc.stdin.write(b"q\n")
            proc.stdin.flush()
    except Exception:
        pass
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        print("[FFmpeg] Did not exit on 'q', sending SIGINT...")
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait(timeout=10)
    print("[FFmpeg] Stopped cleanly.")


def detect_session_ended(page, initial_room_url: str, platform: str) -> str:
    """Returns a non-empty reason string if the class session appears to have ended."""
    try:
        if page.is_closed():
            return "page_closed"

        cur_url = (page.url or "").lower()
        init_url = (initial_room_url or "").lower()

        # Check URL redirect away from active BBB client back to join/logout/feedback screen
        if platform == "bbb" and "html5client" in init_url and "html5client" not in cur_url:
            if any(k in cur_url for k in ["/join", "logout", "feedback", "ended"]):
                return f"redirected_to_lobby ({cur_url[:60]})"

        # Inspect visible text on the page
        body_text = page.evaluate("() => (document.body && document.body.innerText) ? document.body.innerText.slice(0, 4000) : ''")
        lower_text = (body_text or "").lower()
        for phrase in END_SESSION_PHRASES:
            if phrase in lower_text:
                return f"phrase_detected ({phrase})"
    except Exception:
        pass
    return ""


def postprocess_media(mkv_path: Path, base_name: str, record_mode: str):
    mp3_path = OUT_DIR / f"{base_name}.mp3"
    mp4_path = OUT_DIR / f"{base_name}.mp4"

    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(mkv_path),
            "-vn", "-c:a", "libmp3lame", "-b:a", "64k", "-ac", "1", "-ar", "22050",
            str(mp3_path)
        ],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )

    if record_mode != "audio_only":
        subprocess.run(
            [
                "ffmpeg", "-y", "-i", str(mkv_path),
                "-c", "copy", "-movflags", "+faststart",
                str(mp4_path)
            ],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
    else:
        mp4_path = None

    try:
        mkv_path.unlink(missing_ok=True)
    except Exception:
        pass

    return mp4_path, mp3_path


def update_history(entry: dict):
    hist_file = Path("history.json")
    data = {"recordings": []}
    if hist_file.exists():
        try:
            data = json.loads(hist_file.read_text(encoding="utf-8"))
        except Exception:
            data = {"recordings": []}
    recs = data.get("recordings", [])
    recs.insert(0, entry)
    data["recordings"] = recs[:100]
    hist_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    title = os.environ.get("INPUT_TITLE", "Class Recording").strip() or "Class Recording"
    url = os.environ.get("INPUT_URL", "test://builtin").strip() or "test://builtin"
    platform = os.environ.get("INPUT_PLATFORM", "generic").strip() or "generic"
    record_mode = os.environ.get("INPUT_MODE", "video_audio").strip() or "video_audio"
    guest_name = os.environ.get("INPUT_GUEST_NAME", "دانشجو").strip() or "دانشجو"
    extra_raw = os.environ.get("INPUT_EXTRA_JSON", "{}").strip()

    try:
        duration_min = int(float(os.environ.get("INPUT_DURATION", "2")))
    except Exception:
        duration_min = 2

    extra = {}
    try:
        if extra_raw:
            extra = json.loads(extra_raw)
    except Exception as e:
        print(f"[Recorder] Warning parsing extra_json: {e}")

    wait_seconds = int(extra.get("wait_seconds", 0) or 0)
    join_selector = str(extra.get("join_selector", "") or "")
    auto_stop = extra.get("auto_stop", True)
    username = os.environ.get("CLASS_USERNAME", "") or str(extra.get("username", "") or "")
    password = os.environ.get("CLASS_PASSWORD", "") or str(extra.get("password", "") or "")

    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # Cap safely under GitHub Actions 6h (360m) limit
    duration_min = max(1, min(duration_min, 330))
    duration_sec = duration_min * 60

    if wait_seconds > 0:
        wait_cap = min(wait_seconds, 900)
        print(f"[Recorder] Waiting {wait_cap}s until scheduled class start...")
        time.sleep(wait_cap)

    started_at = tehran_now()
    stamp = started_at.strftime("%Y-%m-%d_%H-%M")
    base_name = f"{stamp}_{slugify(title)}"
    mkv_path = OUT_DIR / f"{base_name}.mkv"
    screenshot_path = OUT_DIR / "preview.png"
    safe_title_html = html.escape(title)

    xvfb_proc = None
    ffmpeg_proc = None
    ffmpeg_log = None
    status = "success"
    stop_reason = "timer"
    error_msg = ""

    if tg_token and tg_chat:
        tg_send_message(
            tg_token, tg_chat,
            f"🎬 <b>شروع ضبط خودکار کلاس</b>\n"
            f"📚 درس: <b>{safe_title_html}</b>\n"
            f"⏱ حداکثر مدت: {duration_min} دقیقه (با توقف خودکار پایان جلسه)\n"
            f"🖥️ سامانه: {html.escape(platform)}\n"
            f"🕒 زمان شروع (تهران): {started_at.strftime('%Y-%m-%d %H:%M')}"
        )

    try:
        setup_pulseaudio()
        xvfb_proc = start_xvfb()
        ffmpeg_log = open(OUT_DIR / "ffmpeg.log", "w", encoding="utf-8")

        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=False,
                args=[
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-gpu",
                    "--window-size=1280,720",
                    "--window-position=0,0",
                    "--autoplay-policy=no-user-gesture-required",
                    "--use-fake-ui-for-media-stream",
                    "--use-fake-device-for-media-stream",
                    "--disable-notifications",
                    "--disable-infobars",
                    "--kiosk",
                ],
            )
            context = browser.new_context(
                viewport={"width": 1280, "height": 720},
                locale="fa-IR",
                timezone_id="Asia/Tehran",
                permissions=["microphone", "camera"],
                ignore_https_errors=True,
            )
            page = context.new_page()

            join_class(
                page=page,
                url=url,
                platform=platform,
                guest_name=guest_name,
                username=username,
                password=password,
                join_selector=join_selector,
            )

            initial_room_url = page.url or ""

            try:
                page.screenshot(path=str(screenshot_path))
                print(f"[Recorder] Saved preview screenshot -> {screenshot_path}")
                if tg_token and tg_chat:
                    tg_send_photo(
                        tg_token, tg_chat, str(screenshot_path),
                        caption=f"📸 تصویر ورود به کلاس <b>{safe_title_html}</b>\nدر حال ضبط..."
                    )
            except Exception as e:
                print(f"[Recorder] Screenshot warning: {e}")

            ffmpeg_proc = start_ffmpeg(mkv_path, record_mode, duration_sec, ffmpeg_log)

            start_ts = time.time()
            end_ts = start_ts + duration_sec
            ended_hits = 0
            # Enable Auto-Stop only for real URLs (not test://builtin)
            enable_auto_stop = bool(auto_stop) and (url != "test://builtin")

            while time.time() < end_ts:
                if ffmpeg_proc.poll() is not None:
                    print("[Recorder] FFmpeg finished.")
                    break

                remaining = end_ts - time.time()
                time.sleep(min(20, max(1, remaining)))

                # Subtle mouse wiggle to prevent idle kick
                try:
                    if not page.is_closed():
                        page.mouse.move(10, 10)
                except Exception:
                    pass

                # Check if instructor ended the session (after initial 40s grace period)
                elapsed = time.time() - start_ts
                if enable_auto_stop and elapsed >= 40:
                    reason = detect_session_ended(page, initial_room_url, platform)
                    if reason:
                        ended_hits += 1
                        print(f"[Auto-Stop] End signal {ended_hits}/3: {reason}")
                        if ended_hits >= 3:
                            stop_reason = f"session_ended: {reason}"
                            print(f"[Auto-Stop] Confirmed class ended ({reason}). Stopping recording cleanly...")
                            break
                    else:
                        ended_hits = 0

            stop_ffmpeg_gracefully(ffmpeg_proc)
            browser.close()

    except Exception as e:
        status = "failed"
        error_msg = str(e)
        print(f"[Recorder] ERROR: {e}", file=sys.stderr)
        stop_ffmpeg_gracefully(ffmpeg_proc)
    finally:
        if ffmpeg_log:
            ffmpeg_log.close()
        if xvfb_proc:
            xvfb_proc.terminate()

    mp4_path, mp3_path = None, None
    audio_info = {"mean_volume": None, "max_volume": None, "has_audio": False}
    real_duration = 0.0
    mp3_mb = 0.0
    mp4_mb = 0.0
    tg_uploaded = False

    if mkv_path.exists() and mkv_path.stat().st_size > 1000:
        mp4_path, mp3_path = postprocess_media(mkv_path, base_name, record_mode)
        real_duration = get_duration_seconds(str(mp3_path))
        audio_info = detect_audio_level(str(mp3_path))
        mp3_mb = round(mp3_path.stat().st_size / (1024 * 1024), 2)
        if mp4_path and mp4_path.exists():
            mp4_mb = round(mp4_path.stat().st_size / (1024 * 1024), 2)

        print(f"[Recorder] Done! Duration={real_duration:.1f}s | Stop={stop_reason} | MP3={mp3_mb}MB | MP4={mp4_mb}MB | Audio={audio_info}")

        audio_badge = f"✅ صدا دریافت شد ({audio_info['max_volume']} dB)" if audio_info["has_audio"] else "⚠️ صدا بسیار ضعیف یا بی‌صدا بود"
        stop_badge = "🛑 توقف خودکار (پایان جلسه توسط استاد)" if stop_reason.startswith("session_ended") else "⏱ پایان تایمر تعیین‌شده"
        summary_caption = (
            f"📚 <b>{safe_title_html}</b>\n"
            f"🕒 تاریخ: {started_at.strftime('%Y-%m-%d %H:%M')} (تهران)\n"
            f"⏱ مدت واقعی: {int(real_duration // 60)} دقیقه و {int(real_duration % 60)} ثانیه\n"
            f"📌 علت توقف: {stop_badge}\n"
            f"🔊 وضعیت صدا: {audio_badge}"
        )

        if tg_token and tg_chat:
            ok1 = tg_send_file(tg_token, tg_chat, str(mp3_path), kind="audio", caption="🎧 فایل صوتی (آماده جزوه‌نویسی)\n" + summary_caption)
            ok2 = True
            if mp4_path and mp4_path.exists():
                ok2 = tg_send_file(tg_token, tg_chat, str(mp4_path), kind="video", caption="🎥 ویدیوی کلاس\n" + summary_caption)
            tg_uploaded = ok1 and ok2
    else:
        status = "failed"
        error_msg = error_msg or "Output MKV file was empty or not created."
        if tg_token and tg_chat:
            tg_send_message(tg_token, tg_chat, f"❌ <b>خطا در ضبط کلاس {safe_title_html}</b>\n{html.escape(error_msg)}")

    run_url = ""
    if os.environ.get("GITHUB_SERVER_URL") and os.environ.get("GITHUB_REPOSITORY") and os.environ.get("GITHUB_RUN_ID"):
        run_url = f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}"

    update_history({
        "title": title,
        "platform": platform,
        "mode": record_mode,
        "started_at_tehran": started_at.strftime("%Y-%m-%d %H:%M"),
        "duration_sec": round(real_duration, 1),
        "stop_reason": stop_reason,
        "mp3_mb": mp3_mb,
        "mp4_mb": mp4_mb,
        "has_audio": audio_info["has_audio"],
        "max_volume_db": audio_info["max_volume"],
        "telegram_uploaded": tg_uploaded,
        "status": status,
        "error": error_msg,
        "run_url": run_url,
    })

    if status != "success":
        sys.exit(1)


if __name__ == "__main__":
    main()
