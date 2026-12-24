# -*- coding: utf-8 -*-
"""Builds a self-contained (portable) zip package of the project.

Run:  python make_package.py            (or make_package.bat / .sh)
Out:  dist/<app>_v<version>_<yyyymmdd>.zip  (top folder <app>-<version>)

The package contains everything needed to dump and analyze on another
machine: code, wrappers, viewer + assets, the ebusd CSV definitions
(mira_master_20260307), README + CHANGELOG, and the example config.
It excludes the personal data: ebusd.conf.yaml, data/ (SQLite + CSV logs),
logs/, archives, temp/scratch files, bytecode caches.

Version: ebusd_lib/version.py (single source of truth).
"""
import os
import sys
import zipfile
import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ebusd_lib.version import APP_NAME, VERSION, RELEASE_DATE  # noqa: E402

BASE = os.path.dirname(os.path.abspath(__file__))

# Root files shipped in the package (code + docs + wrappers + example conf)
ROOT_FILES = ("dump_registres.py", "viewer.py", "test_decode.py", "test_datatypes.py",
              "test_decodeprefs.py", "test_huntadv.py",
              "test_dumpsessions.py", "test_viewer_compat.py", "test_reimport_sessions.py",
              "test_dumpcompare.py", "test_huntadd.py", "test_hunt_time_sync.js",
              "reimport_sessions.py", "correlate_unknowns.py",
              "clean_errors.py", "mqtt-hassio.cfg",
              "ebusd.conf.example.yaml", "README.md", "CHANGELOG.md")
ROOT_GLOBS = ("*.bat", "*.sh")
# Directories shipped entirely (except the excludes below)
ROOT_DIRS = ("ebusd_lib", "viewer", "viewer_assets", "screenshots",
             "mira_master_20260307")
# Never shipped: personal config, local data, caches, archives, scratch
EXCLUDE_DIRS = {"__pycache__", "archive", "data", "logs", "dist"}
EXCLUDE_EXT = (".pyc", ".pyo", ".sqlite", ".sqlite-wal", ".sqlite-shm")
EXCLUDE_FILES = {"ebusd.conf.yaml", "make_package.py",
                 "make_package.bat", "make_package.sh"}


def keep_file(name):
    return not (name in EXCLUDE_FILES or name.endswith(EXCLUDE_EXT)
                or name.startswith("tmp_"))


def main():
    import glob
    stamp = datetime.date.today().strftime("%Y%m%d")
    top = f"{APP_NAME}-{VERSION}"
    dist = os.path.join(BASE, "dist")
    os.makedirs(dist, exist_ok=True)
    # remove the previous package(s) first: dist/ only ever holds the latest
    for old in glob.glob(os.path.join(dist, f"{APP_NAME}_v*.zip")):
        try:
            os.remove(old)
            print(f"Removed old package: {os.path.basename(old)}")
        except OSError as e:
            print(f"WARNING: could not remove {old}: {e}")
    zpath = os.path.join(dist, f"{APP_NAME}_v{VERSION}_{stamp}.zip")
    n = 0
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        # package info header: version, date, how to start
        z.writestr(f"{top}/_PACKAGE.txt",
                   f"{APP_NAME} v{VERSION} ({RELEASE_DATE})\n\n"
                   "Self-contained package: unpack anywhere, then copy\n"
                   "ebusd.conf.example.yaml to ebusd.conf.yaml and adapt it\n"
                   "(ebusd ip:port, viewer port, csv file paths).\n\n"
                   "Start: viewer.bat (viewer on http://localhost:8787)\n"
                   "       dump_registres.bat (full audit)\n"
                   "Python 3 is the only dependency.\n")
        for f in ROOT_FILES:
            src = os.path.join(BASE, f)
            if os.path.isfile(src):
                z.write(src, f"{top}/{f}")
                n += 1
        for g in ROOT_GLOBS:
            for src in glob.glob(os.path.join(BASE, g)):
                name = os.path.basename(src)
                if keep_file(name):
                    z.write(src, f"{top}/{name}")
                    n += 1
        for d in ROOT_DIRS:
            droot = os.path.join(BASE, d)
            if not os.path.isdir(droot):
                continue
            for root, dirs, files in os.walk(droot):
                dirs[:] = [x for x in dirs if x not in EXCLUDE_DIRS]
                for f in files:
                    if not keep_file(f):
                        continue
                    src = os.path.join(root, f)
                    arc = f"{top}/{d}/{os.path.relpath(src, droot)}".replace("\\", "/")
                    z.write(src, arc)
                    n += 1
    size = os.path.getsize(zpath)
    print(f"Package built: {zpath}")
    print(f"  {n} files, {size / 1024:.0f} KB, version {VERSION} ({RELEASE_DATE})")
    return zpath


if __name__ == "__main__":
    main()
