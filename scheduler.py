"""Checks schedules.json against Iran time (UTC+03:30) and dispatches record.yml."""
import datetime
import json
import os
from pathlib import Path
import requests

TEHRAN_TZ = datetime.timezone(datetime.timedelta(hours=3, minutes=30))
DAY_MAP = {0: "mon", 1: "tue", 2: "wed", 3: "thu", 4: "fri", 5: "sat", 6: "sun"}

LOOKAHEAD_MINUTES = 10   # Trigger early so runner finishes setup before class starts
LATE_GRACE_MINUTES = 18  # Catch classes even if GitHub Actions cron was delayed


def load_json(path: Path, default: dict) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return default
    return default


def is_class_due(cls: dict, now: datetime.datetime):
    """Returns (is_due: bool, wait_seconds: int, trigger_key: str)."""
    if not cls.get("enabled", True):
        return False, 0, ""

    today_str = now.strftime("%Y-%m-%d")
    today_day = DAY_MAP[now.weekday()]
    stype = cls.get("schedule_type", "weekly")

    if stype == "once":
        if cls.get("date") != today_str:
            return False, 0, ""
    else:
        days = [d.lower() for d in cls.get("days", [])]
        if today_day not in days:
            return False, 0, ""

    start_str = str(cls.get("start_time", "")).strip()
    if ":" not in start_str:
        return False, 0, ""

    try:
        hh, mm = map(int, start_str.split(":")[:2])
        start_dt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    except Exception:
        return False, 0, ""

    diff_sec = (start_dt - now).total_seconds()
    if -LATE_GRACE_MINUTES * 60 <= diff_sec <= LOOKAHEAD_MINUTES * 60:
        # Runner needs ~90s to install packages & launch Chromium
        wait_sec = max(0, int(diff_sec) - 90)
        trigger_key = f"{cls.get('id', cls.get('title', 'cls'))}_{today_str}_{start_str}"
        return True, wait_sec, trigger_key

    return False, 0, ""


def dispatch_recording(repo: str, token: str, branch: str, cls: dict, wait_sec: int) -> bool:
    url = f"https://api.github.com/repos/{repo}/actions/workflows/record.yml/dispatches"
    extra = {}
    if cls.get("join_selector"):
        extra["join_selector"] = cls["join_selector"]
    if wait_sec > 0:
        extra["wait_seconds"] = wait_sec

    payload = {
        "ref": branch or "main",
        "inputs": {
            "title": str(cls.get("title", "Class")),
            "url": str(cls.get("url", "")),
            "platform": str(cls.get("platform", "generic")),
            "duration_minutes": str(cls.get("duration_minutes", 60)),
            "record_mode": str(cls.get("record_mode", "video_audio")),
            "guest_name": str(cls.get("guest_name", "دانشجو")),
            "extra_json": json.dumps(extra, ensure_ascii=False),
        }
    }
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    r = requests.post(url, json=payload, headers=headers, timeout=30)
    if r.status_code == 204:
        print(f"[Scheduler] Dispatched record.yml for '{cls.get('title')}' (wait={wait_sec}s)")
        return True
    print(f"[Scheduler] Dispatch failed ({r.status_code}): {r.text}")
    return False


def main():
    now = datetime.datetime.now(TEHRAN_TZ)
    print(f"[Scheduler] Checking schedules at Tehran time: {now.strftime('%Y-%m-%d %H:%M:%S')} ({DAY_MAP[now.weekday()]})")

    schedules_path = Path("schedules.json")
    state_path = Path("state.json")

    schedules = load_json(schedules_path, {"classes": []})
    state = load_json(state_path, {"triggered": {}})
    triggered = state.get("triggered", {})

    # Prune state entries older than 14 days
    cutoff = (now - datetime.timedelta(days=14)).strftime("%Y-%m-%d")
    triggered = {k: v for k, v in triggered.items() if str(v)[:10] >= cutoff}

    repo = os.environ.get("GITHUB_REPOSITORY", "")
    branch = os.environ.get("GITHUB_REF_NAME", "main")
    token = os.environ.get("GH_PAT", "").strip() or os.environ.get("GITHUB_TOKEN", "").strip()

    changed = False
    for cls in schedules.get("classes", []):
        due, wait_sec, key = is_class_due(cls, now)
        if not due:
            continue
        if key in triggered:
            print(f"[Scheduler] Already triggered today: {key}")
            continue

        if repo and token:
            ok = dispatch_recording(repo, token, branch, cls, wait_sec)
            if ok:
                triggered[key] = now.strftime("%Y-%m-%d %H:%M")
                changed = True
        else:
            print(f"[Scheduler] Dry-run match (no repo/token): {cls.get('title')} (wait={wait_sec}s)")

    if changed:
        state["triggered"] = triggered
        state["last_checked_tehran"] = now.strftime("%Y-%m-%d %H:%M")
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        print("[Scheduler] Updated state.json")
    else:
        print("[Scheduler] No new classes due right now.")


if __name__ == "__main__":
    main()
