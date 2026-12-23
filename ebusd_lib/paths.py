# -*- coding: utf-8 -*-
"""Project paths. BASE = project root (parent of this package)."""
import os

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(BASE, "data", "dump_registres.sqlite")
BACKUPDIR = os.path.join(BASE, "data", "backup")
LOGDIR = os.path.join(BASE, "logs")
LOGFILE = os.path.join(LOGDIR, "viewer.log")
HTML = os.path.join(BASE, "viewer", "index.html")
HUNT_JS = os.path.join(BASE, "viewer", "hunt_advanced.js")
ASSETS = os.path.join(BASE, "viewer_assets")


def clean_pycache():
    """Remove Python bytecode caches (__pycache__) under the project root.

    Python regenerates them at import time; deleting them at startup avoids
    running stale bytecode from a previous version after files are edited.
    Returns the number of directories removed."""
    import shutil
    n = 0
    for sub in ("", "ebusd_lib"):
        d = os.path.join(BASE, sub, "__pycache__")
        if os.path.isdir(d):
            shutil.rmtree(d, ignore_errors=True)
            n += 1
    return n
