# -*- coding: utf-8 -*-
"""Logging: console AND logs/viewer.log (thread-safe append)."""
import os
import threading
from datetime import datetime

from .paths import LOGDIR, LOGFILE

os.makedirs(LOGDIR, exist_ok=True)
_log_lock = threading.Lock()


def log(msg):
    """Logs to the console AND to logs\\viewer.log."""
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(line)
    try:
        with _log_lock:
            with open(LOGFILE, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except OSError:
        pass
