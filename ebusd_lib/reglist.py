# -*- coding: utf-8 -*-
"""Register list construction for the dump.

Sources (merged, depending on the command-line options):
- --errors-only: registers in error in dump_erreurs_*.csv over a window
- --list: explicit dump: registers: section of ebusd.conf.yaml
- full mode: sweep*.csv live registers + config CSV registers + audit ranges
- --live-only: audit ranges intersected with the registers that already
  answered (DISTINCT in the database: no dead address)
"""
import os
import re
import sqlite3
import sys

from . import config
from .paths import BASE, DB, LOGDIR

RX_ID = re.compile(r"^[0-9a-f]{4}$")
RX_ENUM = re.compile(r"^(\d+=[^;=]+)(;\d+=[^;=]+)*;?$")
DEFAULT_RANGES = [(0x0000, 0x0fff), (0x4000, 0x4fff), (0x5000, 0x5fff),
                   (0x6000, 0x6fff), (0x7000, 0x7fff)]


def errors_only_regs(args, logf):
    """Registers in error in dump_erreurs_*.csv over the given window."""
    regs = set()
    cutoff = _now() - args.errors_window * 3600
    nfiles = 0
    for fn in sorted(os.listdir(LOGDIR)):
        if not fn.startswith("dump_erreurs_"):
            continue
        p = os.path.join(LOGDIR, fn)
        try:
            if os.path.getmtime(p) < cutoff:
                continue
        except OSError:
            continue
        nfiles += 1
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                l0 = line.split(";")[0].strip()
                if RX_ID.match(l0):
                    regs.add(l0)
    logf(f"Registers in error over the last {args.errors_window:g} h: {len(regs)}"
         f" ({nfiles} dump_erreurs files)")
    return regs


def _now():
    import time
    return time.time()


def build(args, logf):
    """Builds the register list; returns (sorted list, known names, enums)."""
    regs = set()
    if args.errors_only:
        regs = errors_only_regs(args, logf)
        if not regs:
            logf("No register in error: nothing to dump.")
            sys.exit(0)
    if args.list and not args.errors_only:
        if not config.DUMP_LIST:
            logf("ERROR: no valid 'dump: registers:' section in ebusd.conf.yaml")
            sys.exit(1)
        regs.update(config.DUMP_LIST)
    if not args.csv_only and not args.list and not args.errors_only and not args.live_only:
        for fname in ("sweep.csv", "resweep.csv", "sweep_old.csv"):
            p = os.path.join(BASE, "data", fname)
            if os.path.exists(p):
                with open(p, encoding="utf-8", errors="replace") as f:
                    for line in f:
                        l = line.split(",")
                        if len(l) >= 2 and RX_ID.match(l[0].strip()) and re.match(r"^[0-9a-f]+$", l[1].strip()):
                            regs.add(l[0].strip())
    known, enums = {}, {}
    if os.path.exists(config.CFG_CSV):
        with open(config.CFG_CSV, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("#") or "," not in line:
                    continue
                c = line.rstrip("\n").split(",")
                if len(c) > 7 and RX_ID.match(c[7] or ""):
                    reg = c[7]
                    # the CSV feeds the list only in full mode or --csv-only
                    # (--list/--errors-only/--live-only keep their strict list,
                    #  but keep names and enums)
                    if args.csv_only or (not args.list and not args.errors_only and not args.live_only):
                        regs.add(reg)
                    if reg not in known and (c[1] or c[2]):
                        known[reg] = (c[1] or "") + "." + (c[2] or "")
                    if reg not in enums:
                        for fcell in c:
                            if fcell and RX_ENUM.match(fcell.strip()):
                                em = {}
                                for p2 in fcell.strip().strip(";").split(";"):
                                    if "=" in p2:
                                        kk, vv = p2.split("=", 1)
                                        try:
                                            em[int(kk.strip())] = vv.strip()
                                        except ValueError:
                                            pass
                                if em:
                                    enums[reg] = em
                                    break
    if not args.csv_only and not args.list and not args.errors_only:
        ranges = []
        if config.AUDIT_RANGES:
            for rv in config.AUDIT_RANGES:
                p = rv.split("-")
                if len(p) == 2 and re.match(r"^[0-9a-fA-F]+$", p[0]) and re.match(r"^[0-9a-fA-F]+$", p[1]):
                    ranges.append((int(p[0], 16), int(p[1], 16)))
        if not ranges:
            ranges = DEFAULT_RANGES
        ranges_regs = {f"{r:04x}" for lo, hi in ranges for r in range(lo, hi + 1)}
        if args.live_only:
            # intersection of audit ranges x registers that already answered (SQLite database)
            if not os.path.exists(DB):
                logf(f"ERROR: database missing ({DB}), run a full dump first.")
                sys.exit(1)
            try:
                lcon = sqlite3.connect(DB, timeout=10)
                live = {row[0] for row in lcon.execute(
                    "SELECT DISTINCT register FROM mesures WHERE erreur IS NULL OR erreur = ''")}
                lcon.close()
            except sqlite3.Error as e:
                logf(f"ERROR: cannot read the database ({e})")
                sys.exit(1)
            inter = live & ranges_regs
            logf(f"Registers that already answered: {len(live)} | within audit ranges: {len(inter)}")
            regs |= inter
        else:
            regs |= ranges_regs
    return sorted(regs), known, enums
