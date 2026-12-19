"""Running the bot: one copy at a time, and a log you can always see.

- Only one bot may poll Telegram (two copies make Telegram answer "Conflict"). The first one to start holds a lock
  on logs/bot.lock; a second start sees it and shows the running bot's log instead (exit code ALREADY_RUNNING).
- Everything is logged to the window and to logs/bot.log, so a bot started hidden (e.g. by a Windows startup task)
  can still be watched: `omnaton log` follows the file, and hands over (exits) if the running bot stops.
"""
import json
import logging
import os
import sys
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler

from . import config

LOG_DIR = config.ROOT / "logs"
LOG_FILE = LOG_DIR / "bot.log"
LOCK_FILE = LOG_DIR / "bot.lock"
INFO_FILE = LOG_DIR / "bot.json"
ALREADY_RUNNING = 3  # exit code: another copy is running


def setup_logging() -> None:
    LOG_DIR.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s  %(message)s", "%Y-%m-%d %H:%M:%S")
    to_file = RotatingFileHandler(LOG_FILE, maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    to_window = logging.StreamHandler(sys.stdout)
    for h in (to_file, to_window):
        h.setFormatter(fmt)
    logging.basicConfig(level=logging.INFO, handlers=[to_file, to_window], force=True)
    for noisy in ("httpx", "httpcore", "telegram", "faster_whisper", "apscheduler"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _try_lock():
    """Take the single-instance lock. Returns the open file (keep it open = keep the lock) or None if taken."""
    LOG_DIR.mkdir(exist_ok=True)
    f = open(LOCK_FILE, "a+")
    f.seek(0)
    try:
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def claim() -> object | None:
    """Become the running bot. None if another copy already is (the lock is released when this process ends)."""
    f = _try_lock()
    if f:
        INFO_FILE.write_text(json.dumps({"pid": os.getpid(), "started": datetime.now().isoformat(timespec="seconds")}))
    return f


def running_info() -> str:
    try:
        d = json.loads(INFO_FILE.read_text())
        return f"PID {d['pid']}, running since {d['started'].replace('T', ' ')}"
    except (OSError, ValueError, KeyError):
        return "started elsewhere"


def follow() -> None:
    """Show the last lines of the bot's log, then new lines as they come. Returns when the running bot stops."""
    print(f"The bot is already running in the background ({running_info()}).")
    print("Showing its live log. Closing this window does NOT stop the bot.\n")
    pos = 0
    if LOG_FILE.exists():
        lines = LOG_FILE.read_text("utf-8", errors="replace").splitlines()
        print("\n".join(lines[-40:]), flush=True)
        pos = LOG_FILE.stat().st_size
    while True:
        time.sleep(1)
        if LOG_FILE.exists():
            size = LOG_FILE.stat().st_size
            if size < pos:  # the log rotated
                pos = 0
            if size > pos:
                with LOG_FILE.open("r", encoding="utf-8", errors="replace") as fh:
                    fh.seek(pos)
                    sys.stdout.write(fh.read())
                    sys.stdout.flush()
                    pos = fh.tell()
        if (f := _try_lock()) is not None:  # the bot stopped: hand over so this window can become the bot
            f.close()
            print("\nThe background bot stopped. Starting it here…", flush=True)
            return
