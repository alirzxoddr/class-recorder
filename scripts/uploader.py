"""Uploads recordings & screenshots to Telegram with automatic <48MB splitting."""
import math
import os
import subprocess
import requests

MAX_TG_BYTES = 48 * 1024 * 1024  # Safe margin below Telegram's 50MB Bot API limit


def get_duration_seconds(filepath: str) -> float:
    try:
        res = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", filepath],
            capture_output=True, text=True, check=True
        )
        return float(res.stdout.strip())
    except Exception:
        return 0.0


def detect_audio_level(filepath: str) -> dict:
    """Runs ffmpeg volumedetect to verify audio is not pure silence."""
    info = {"mean_volume": None, "max_volume": None, "has_audio": False}
    try:
        res = subprocess.run(
            ["ffmpeg", "-i", filepath, "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, text=True, timeout=180
        )
        for line in res.stderr.splitlines():
            if "mean_volume:" in line:
                val = float(line.split("mean_volume:")[1].split("dB")[0].strip())
                info["mean_volume"] = val
            if "max_volume:" in line:
                val = float(line.split("max_volume:")[1].split("dB")[0].strip())
                info["max_volume"] = val
        if info["max_volume"] is not None and info["max_volume"] > -75.0:
            info["has_audio"] = True
    except Exception as e:
        print(f"[AudioCheck] Warning: {e}")
    return info


def split_media_if_needed(filepath: str, max_bytes: int = MAX_TG_BYTES) -> list:
    if not os.path.exists(filepath):
        return []
    size = os.path.getsize(filepath)
    if size <= max_bytes:
        return [filepath]

    duration = get_duration_seconds(filepath)
    if duration <= 0:
        return [filepath]

    parts_needed = math.ceil(size / (max_bytes * 0.88))
    seg_time = max(60, int(duration / parts_needed))
    base, ext = os.path.splitext(filepath)
    out_pattern = f"{base}_part%02d{ext}"

    cmd = [
        "ffmpeg", "-y", "-i", filepath,
        "-c", "copy", "-map", "0",
        "-f", "segment", "-segment_time", str(seg_time),
        "-reset_timestamps", "1",
        out_pattern
    ]
    print(f"[Uploader] File {size/1024/1024:.1f}MB > 48MB; splitting into ~{seg_time}s segments...")
    subprocess.run(cmd, check=True)

    parts = []
    idx = 0
    while True:
        candidate = f"{base}_part{idx:02d}{ext}"
        if os.path.exists(candidate):
            parts.append(candidate)
            idx += 1
        else:
            break
    return parts if parts else [filepath]


def tg_send_message(token: str, chat_id: str, text: str):
    if not token or not chat_id:
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        r = requests.post(url, data={"chat_id": chat_id, "text": text, "parse_mode": "HTML"}, timeout=30)
        if not r.ok:
            print(f"[Telegram] sendMessage error {r.status_code}: {r.text}")
        return r.ok
    except Exception as e:
        print(f"[Telegram] sendMessage exception: {e}")
        return False


def tg_send_photo(token: str, chat_id: str, photo_path: str, caption: str = ""):
    if not token or not chat_id or not os.path.exists(photo_path):
        return False
    url = f"https://api.telegram.org/bot{token}/sendPhoto"
    try:
        with open(photo_path, "rb") as f:
            r = requests.post(
                url,
                data={"chat_id": chat_id, "caption": caption[:1024], "parse_mode": "HTML"},
                files={"photo": f},
                timeout=60
            )
        if not r.ok:
            print(f"[Telegram] sendPhoto error {r.status_code}: {r.text}")
        return r.ok
    except Exception as e:
        print(f"[Telegram] sendPhoto exception: {e}")
        return False


def tg_send_file(token: str, chat_id: str, filepath: str, kind: str = "document", caption: str = ""):
    if not token or not chat_id or not os.path.exists(filepath):
        return False

    parts = split_media_if_needed(filepath)
    endpoint_map = {
        "audio": ("sendAudio", "audio"),
        "video": ("sendVideo", "video"),
        "document": ("sendDocument", "document"),
    }
    method, field = endpoint_map.get(kind, ("sendDocument", "document"))
    url = f"https://api.telegram.org/bot{token}/{method}"

    all_ok = True
    total = len(parts)
    for i, part_path in enumerate(parts, 1):
        part_caption = caption if total == 1 else f"{caption}\n📦 بخش {i} از {total}"
        size_mb = os.path.getsize(part_path) / (1024 * 1024)
        print(f"[Telegram] Uploading {os.path.basename(part_path)} ({size_mb:.1f} MB) via {method}...")
        try:
            with open(part_path, "rb") as f:
                data = {"chat_id": chat_id, "caption": part_caption[:1024], "parse_mode": "HTML"}
                if kind == "video":
                    data["supports_streaming"] = "true"
                r = requests.post(url, data=data, files={field: f}, timeout=600)
            if not r.ok:
                print(f"[Telegram] Upload error {r.status_code}: {r.text}")
                all_ok = False
        except Exception as e:
            print(f"[Telegram] Upload exception: {e}")
            all_ok = False
    return all_ok
