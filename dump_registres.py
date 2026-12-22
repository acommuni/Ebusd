#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""eBUS register dump via ebusd, with multi-format decoding, in a loop.

Python version of dump_registres.ps1: same outputs (CSV + SQLite), same protocol.
Merged lists: live registers (sweep*.csv) + config CSV registers
+ audit ranges; or only the CSV with --csv-only.

Usage:
  python dump_registres.py                      (90 min by default)
  python dump_registres.py --minutes 240        (4 hours)
  python dump_registres.py --csv-only           (only the config CSV registers)
  python dump_registres.py --exclude-errors     (skip registers in error for the next cycles)
Ctrl+C for a clean stop (the current cycle is saved in batches of 100).
"""
import argparse
import os
from collections import Counter
import re
import socket
import sqlite3
import sys
import time
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "data", "dump_registres.sqlite")
LOGDIR = os.path.join(BASE, "logs")
RX_ID = re.compile(r"^[0-9a-f]{4}$")
RX_ENUM = re.compile(r"^(\d+=[^;=]+)(;\d+=[^;=]+)*;?$")


def log(msg):
    print(f"{datetime.now():%H:%M:%S} {msg}", flush=True)


def fmt_dur(sec):
    """Human duration for estimates: '~2.3 min' or '~45 s'."""
    if sec >= 90:
        return f"~{sec / 60:.1f} min"
    return f"~{max(sec, 1):.0f} s"


# ---- Configuration (ebusd.conf.yaml, minimal parser, no dependency) ----
EBUSD_IP, EBSD_PORT = "127.0.0.1", 8888   # fallback without conf; real IP in ebusd.conf.yaml
DUMP_SPEED = 4.2                           # initial average reg/s (conf: dump.speed)
DUMP_DEAD = 10                             # never a value + N x 0100 => unimplemented (conf: dump.dead_count)
AUDIT_RANGES, CFG_CSV, DUMP_LIST = None, None, None
conf = os.path.join(BASE, "ebusd.conf.yaml")
if os.path.exists(conf):
    sec = ""
    rx_sec = re.compile(r"^([A-Za-z_]+):\s*$")
    rx_kv = re.compile(r"^\s*([A-Za-z_]+):\s*(.+?)\s*$")
    with open(conf, encoding="utf-8") as f:
        for line in f:
            m = rx_sec.match(line)
            if m:
                sec = m.group(1)
                continue
            m = rx_kv.match(line)
            if m and not m.group(2).startswith("#"):
                k, v = m.group(1), m.group(2)
                if sec == "ebusd":
                    if k == "ip":
                        EBUSD_IP = v
                    elif k == "port":
                        EBSD_PORT = int(v)
                elif sec == "audit" and k == "ranges":
                    AUDIT_RANGES = [x.strip() for x in v.split(",") if x.strip()]
                elif sec == "csv" and k == "file":
                    CFG_CSV = os.path.join(BASE, v)
                elif sec == "dump":
                    if k == "registers":
                        # explicit list: "6847, 7647, 0120" (comments tolerated)
                        DUMP_LIST = [x.strip().split()[0] for x in v.split(",")
                                     if x.strip() and RX_ID.match(x.strip().split()[0])]
                    elif k == "speed":
                        try:
                            DUMP_SPEED = float(v)
                        except ValueError:
                            pass
                    elif k == "dead_count":
                        try:
                            DUMP_DEAD = max(1, int(v))
                        except ValueError:
                            pass
if not CFG_CSV or not os.path.exists(CFG_CSV):
    CFG_CSV = os.path.join(BASE, "mira_master_20260307", "mira_c_green_custom.csv")


# ---- Multi-format decoding (identical to the PowerShell and the viewer) ----
def decode(reply):
    """Returns a dict nn..uin3_le_div10 (empty strings if invalid), like the PS1."""
    cols = ["nn", "ign", "uch", "uch_s", "uin_le", "uin_le_x10",
            "sin_le", "sin_le_x10", "uin_be", "uin_be_x10", "bcd", "uin3_le", "uin3_le_x10"]
    out = {c: "" for c in cols}
    first = (reply or "").split()[0] if reply else ""
    if not re.match(r"^[0-9a-f]+$", first) or len(first) < 4 or len(first) % 2:
        return out
    b = [int(first[i:i + 2], 16) for i in range(0, len(first), 2)]
    nn = b[0]
    if len(b) < nn + 1:
        return out
    out["nn"] = str(nn)
    if nn < 1:
        return out
    out["ign"] = str(b[1])
    if nn < 2:
        return out
    data = b[1:1 + nn]                    # payload = IGN byte included (3c2000 convention)
    out["uch"] = str(data[0])
    out["uch_s"] = str(data[0] - 256 if data[0] > 127 else data[0])
    if all((x >> 4) <= 9 and (x & 15) <= 9 for x in data):
        out["bcd"] = str(int("".join(f"{x:02d}" for x in data)))
    if nn >= 3:
        lo, hi = data[1], data[2]
        u = lo + hi * 256
        out["uin_le"], out["uin_le_x10"] = str(u), f"{u / 10:g}"
        s = u - 65536 if u > 32767 else u
        out["sin_le"], out["sin_le_x10"] = str(s), f"{s / 10:g}"
        ub = lo * 256 + hi
        out["uin_be"], out["uin_be_x10"] = str(ub), f"{ub / 10:g}"
    if nn >= 4:
        u3 = data[1] + data[2] * 256 + data[3] * 65536
        out["uin3_le"], out["uin3_le_x10"] = str(u3), f"{u3 / 10:g}"
    return out


def dead_registers(con, regs, n):
    """Registers that NEVER answered a real value and received at least n
    "0100" (empty answer) replies => likely unimplemented (dead_count conf).
    Full table scan, no parameter limit (an IN (...) of ~20000 registers would
    exceed the SQLite variable limit). Registers with NO measurement at all
    are NOT dead: they are dumped again (--exclude-dead keeps them)."""
    out = set()
    if n <= 0 or not regs:
        return out
    wanted = set(regs)
    try:
        rows = con.execute(
            "SELECT register,"
            " SUM(CASE WHEN reply = '0100' THEN 1 ELSE 0 END),"
            " SUM(CASE WHEN coalesce(uch,'')<>'' OR coalesce(bcd,'')<>''"
            " OR coalesce(uin_le,'')<>'' OR coalesce(uin_le_div10,'')<>''"
            " OR coalesce(sin_le_div10,'')<>'' OR coalesce(uin_be_div10,'')<>''"
            " OR coalesce(uin3_le_div10,'')<>'' THEN 1 ELSE 0 END)"
            " FROM mesures WHERE (erreur IS NULL OR erreur = '')"
            " GROUP BY register").fetchall()
        for reg, n_0100, n_val in rows:
            if reg in wanted and n_val == 0 and n_0100 >= n:
                out.add(reg)
    except sqlite3.Error:
        return out
    return out


def main():
    ap = argparse.ArgumentParser(description="eBUS register dump via ebusd")
    ap.add_argument("--minutes", type=float, default=90, help="total duration in minutes (default 90)")
    ap.add_argument("--exclude-errors", action="store_true",
                    help="skip registers in error for the next cycles")
    ap.add_argument("--exclude-dead", action="store_true",
                    help="skip registers whose last dump.dead_count answers were all "
                         "0100 (unimplemented: device alive but no data)")
    ap.add_argument("--csv-only", action="store_true",
                    help="read only the registers defined in the config CSV")
    ap.add_argument("--list", action="store_true",
                    help="read only the registers from the dump: registers: section of ebusd.conf.yaml")
    ap.add_argument("--errors-only", action="store_true",
                    help="read only the registers that went in error in dump_erreurs_*.csv")
    ap.add_argument("--errors-window", type=float, default=24,
                    help="window in hours of dump_erreurs files considered (default 24)")
    ap.add_argument("--live-only", action="store_true",
                    help="intersection of audit ranges with registers that already answered "
                         "(DISTINCT in the database: no dead address)")
    args = ap.parse_args()

    os.makedirs(LOGDIR, exist_ok=True)
    os.makedirs(os.path.dirname(DB), exist_ok=True)

    # ---- 1. List of registers to read ----
    t0 = time.time()
    regs = set()
    if args.errors_only:
        # registers in error in dump_erreurs_*.csv over the given window
        cutoff = time.time() - args.errors_window * 3600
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
        lst = sorted(regs)
        log(f"Registers in error over the last {args.errors_window:g} h: {len(lst)}"
            f" ({nfiles} dump_erreurs files)")
        if not lst:
            log("No register in error: nothing to dump.")
            sys.exit(0)
    if args.list and not args.errors_only:
        if not DUMP_LIST:
            log("ERROR: no valid 'dump: registers:' section in ebusd.conf.yaml")
            sys.exit(1)
        regs.update(DUMP_LIST)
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
    if os.path.exists(CFG_CSV):
        with open(CFG_CSV, encoding="utf-8", errors="replace") as f:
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
        if AUDIT_RANGES:
            for rv in AUDIT_RANGES:
                p = rv.split("-")
                if len(p) == 2 and re.match(r"^[0-9a-fA-F]+$", p[0]) and re.match(r"^[0-9a-fA-F]+$", p[1]):
                    ranges.append((int(p[0], 16), int(p[1], 16)))
        if not ranges:
            ranges = [(0x0000, 0x0fff), (0x4000, 0x4fff), (0x5000, 0x5fff),
                      (0x6000, 0x6fff), (0x7000, 0x7fff)]
        ranges_regs = {f"{r:04x}" for lo, hi in ranges for r in range(lo, hi + 1)}
        if args.live_only:
            # intersection of audit ranges x registers that already answered (SQLite database)
            if not os.path.exists(DB):
                log(f"ERROR: database missing ({DB}), run a full dump first.")
                sys.exit(1)
            try:
                lcon = sqlite3.connect(DB, timeout=10)
                live = {row[0] for row in lcon.execute(
                    "SELECT DISTINCT register FROM mesures WHERE erreur IS NULL OR erreur = ''")}
                lcon.close()
            except sqlite3.Error as e:
                log(f"ERROR: cannot read the database ({e})")
                sys.exit(1)
            inter = live & ranges_regs
            log(f"Registers that already answered: {len(live)} | within audit ranges: {len(inter)}")
            regs |= inter
        else:
            regs |= ranges_regs
    lst = sorted(regs)
    log(f"Configuration : ebusd {EBUSD_IP}:{EBSD_PORT}")
    log(f"Config CSV: {CFG_CSV}")
    log(f"Registers to read: {len(lst)}"
        + (" (explicit ebusd.conf.yaml list)" if args.list
           else " (CSV only)" if args.csv_only else ""))
    t_list = time.time() - t0

    # ---- 2. SQLite database (stdlib module, WAL coexistence with the viewer) ----
    con = sqlite3.connect(DB, timeout=15)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE IF NOT EXISTS mesures (register TEXT,timestamp TEXT,reply TEXT,"
               "csv_id TEXT,enum TEXT,nn TEXT,ign TEXT,uch TEXT,uch_signed TEXT,uin_le TEXT,"
               "uin_le_div10 TEXT,sin_le TEXT,sin_le_div10 TEXT,uin_be TEXT,uin_be_div10 TEXT,"
               "bcd TEXT,uin3_le TEXT,uin3_le_div10 TEXT,erreur TEXT)")
    con.commit()
    log(f"SQLite database: {DB} ({os.path.getsize(DB)} bytes)")
    t_db = time.time() - t0

    # ---- 2b. Unimplemented registers (last dump.dead_count answers all 0100) ----
    n_dead = 0
    if args.exclude_dead:
        dead = dead_registers(con, lst, DUMP_DEAD)
        n_dead = len(dead)
        lst = [r for r in lst if r not in dead]
        log(f"Unimplemented registers skipped (--exclude-dead, never a value, "
            f"{DUMP_DEAD}x 0100): {n_dead} | remaining: {len(lst)}")

    # ---- 3. Output files (created before connecting) ----
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = os.path.join(LOGDIR, f"dump_registres_{stamp}.csv")
    out_err = os.path.join(LOGDIR, f"dump_erreurs_{stamp}.csv")
    header = ("register;timestamp;reply;csv_id;enum;nn;ign;uch;uch_signed;uin_le;uin_le_div10;"
              "sin_le;sin_le_div10;uin_be;uin_be_div10;bcd;uin3_le;uin3_le_div10")
    with open(out, "w", encoding="utf-8", newline="") as f:
        f.write(header + "\n")
    with open(out_err, "w", encoding="utf-8", newline="") as f:
        f.write("register;timestamp;csv_id;erreur\n")
    log(f"Files created: {out}")
    log(f"               : {out_err}")

    # ---- 3b. ebusd connection ----
    log(f"Connecting to ebusd {EBUSD_IP}:{EBSD_PORT} ...")
    try:
        s = socket.create_connection((EBUSD_IP, EBSD_PORT), timeout=5)
    except OSError as e:
        log(f"ERROR: cannot connect to ebusd ({e})")
        con.close()
        sys.exit(1)
    s.settimeout(0.5)
    t_conn = time.time() - t0 - t_list - t_db  # output files + connection

    start = datetime.now()
    end = start + timedelta(minutes=args.minutes)
    log(f"Period: {args.minutes} min, from {start:%H:%M:%S} to {end:%H:%M:%S}")

    skip = set()
    if args.exclude_errors:
        for fn in sorted(os.listdir(LOGDIR)):
            if fn.startswith("dump_erreurs_") and fn != os.path.basename(out_err):
                with open(os.path.join(LOGDIR, fn), encoding="utf-8", errors="replace") as f:
                    for line in f:
                        l0 = line.split(";")[0].strip()
                        if RX_ID.match(l0):
                            skip.add(l0)
        log(f"Skipped registers (previous dump_erreurs files): {len(skip)}")

    batch, err_batch = [], []
    stats = {"flush": 0.0, "wait": 0.0, "read": 0, "err": 0}
    range_time, range_cnt = {}, Counter()

    def flush_batch():
        if not batch and not err_batch:
            return
        fb0 = time.time()
        with open(out, "a", encoding="utf-8", newline="") as f:
            f.write("\n".join(batch) + "\n")
        if batch:
            con.executemany(
                "INSERT INTO mesures (register,timestamp,reply,csv_id,enum,nn,ign,uch,uch_signed,"
                "uin_le,uin_le_div10,sin_le,sin_le_div10,uin_be,uin_be_div10,bcd,uin3_le,"
                "uin3_le_div10) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [l.split(";") for l in batch])
        for l in err_batch:
            cells = l.split(";")
            con.execute("INSERT INTO mesures (register,timestamp,csv_id,erreur) VALUES (?,?,?,?)",
                        cells)
        con.commit()
        batch.clear()
        err_batch.clear()
        stats["flush"] += time.time() - fb0

    cycle = 0
    sess_time = 0.0    # summed duration of finished cycles (measured speed)

    def est_speed(cycle_start_dt):
        """Average speed in reg/s: measured once 100+ registers are read,
        otherwise the initial value from the conf (dump.speed)."""
        if stats["read"] >= 100:
            tot = sess_time + (datetime.now() - cycle_start_dt).total_seconds()
            if tot > 0:
                return stats["read"] / tot
        return max(DUMP_SPEED, 0.001)

    try:
        while datetime.now() < end:
            cycle += 1
            cycle_start = datetime.now()
            todo = [r for r in lst if r not in skip]
            est = len(todo) / est_speed(cycle_start)
            log(f"=== Cycle {cycle} - start {cycle_start:%Y-%m-%d %H:%M:%S} - "
                f"{len(todo)} registers to dump ({fmt_dur(est)}) ===")
            i = 0
            cur_range = ""
            # per-range count: the "Range XXnn" trace only appears if the
            # range actually contains registers to dump (conf/list mode)
            cnt = Counter(r[:2] for r in todo)
            for r in lst:
                if r in skip:
                    continue
                pref = r[:2]
                if pref != cur_range:
                    cur_range = pref
                    if cnt.get(pref, 0) > 1:
                        est = cnt[pref] / est_speed(cycle_start)
                        log(f"-- Range {pref}nn: {cnt[pref]} registers, "
                            f"start {datetime.now():%H:%M:%S} ({fmt_dur(est)})")
                tr0 = time.time()
                try:
                    s.sendall(f"hex 3c200002{r}\r\n".encode("ascii"))
                except OSError:
                    log("ERROR: ebusd connection lost, reconnecting...")
                    try:
                        s.close()
                    except OSError:
                        pass
                    try:
                        s = socket.create_connection((EBUSD_IP, EBSD_PORT), timeout=5)
                        s.settimeout(0.5)
                        s.sendall(f"hex 3c200002{r}\r\n".encode("ascii"))
                    except OSError as e:
                        log(f"ERROR: cannot reconnect ({e}), stopping.")
                        break
                # -- frame-safe read of exactly one reply --
                # a reply of the PREVIOUS command can still sit in the buffer
                # (bus answer slower than the 2 s cap): drop it first
                s.settimeout(0)
                try:
                    while s.recv(4096):
                        pass
                except OSError:
                    pass
                # read one complete reply (up to its "\n"), never a timed window:
                # a slow eBUS answer cannot be cut in two any more
                s.settimeout(2.0)   # eBUS answer: normally < 0.5 s, 2 s hard limit
                resp = b""
                try:
                    while b"\n" not in resp:
                        chunk = s.recv(4096)
                        if not chunk:
                            break   # connection closed: reconnect on next send
                        resp += chunk
                except socket.timeout:
                    pass
                # a stale reply can slip in between the drain and ours: give
                # our own reply 0.1 s, then keep only the LAST line (the reply
                # to THIS command; ebusd answers strictly in order)
                s.settimeout(0.1)
                try:
                    while True:
                        chunk = s.recv(4096)
                        if not chunk:
                            break
                        resp += chunk
                except socket.timeout:
                    pass
                s.settimeout(0.5)
                lines = [l.strip() for l in resp.decode("ascii", "replace")
                         .replace("\r", "").split("\n") if l.strip()]
                resp = lines[-1] if lines else ""
                dt_reg = time.time() - tr0
                stats["wait"] += dt_reg
                range_time[cur_range] = range_time.get(cur_range, 0.0) + dt_reg
                range_cnt[cur_range] += 1
                ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                k = known.get(r, "")
                if "invalid numeric argument" in resp:
                    with open(out_err, "a", encoding="utf-8", newline="") as f:
                        f.write(f"{r};{ts};{k};invalid numeric argument\n")
                    err_batch.append(f"{r};{ts};{k};invalid numeric argument")
                    stats["err"] += 1
                    if args.exclude_errors:
                        skip.add(r)
                        log(f"Register {r}: invalid numeric argument, excluded from next cycles")
                    continue
                d = decode(resp)
                e = ""
                if r in enums:
                    seen = []
                    if d["uch"] != "":
                        seen.append(int(d["uch"]))
                    if d["bcd"] != "":
                        seen.append(int(d["bcd"]))
                    for v in dict.fromkeys(seen):
                        if v in enums[r]:
                            e = f"{v}={enums[r][v]}"
                            break
                batch.append(";".join([r, ts, resp, k, e, d["nn"], d["ign"], d["uch"], d["uch_s"],
                                       d["uin_le"], d["uin_le_x10"], d["sin_le"], d["sin_le_x10"],
                                       d["uin_be"], d["uin_be_x10"], d["bcd"], d["uin3_le"],
                                       d["uin3_le_x10"]]))
                i += 1
                stats["read"] += 1
                if i % 100 == 0:
                    flush_batch()
                    el = (datetime.now() - cycle_start).total_seconds()
                    log(f"  Cycle {cycle} range {cur_range}nn: {i} / {len(todo)}"
                        f" ({i / max(el, 0.001):.1f} reg/s)")
            flush_batch()
            dur = (datetime.now() - cycle_start).total_seconds()
            sess_time += dur
            log(f"Cycle {cycle} done in {dur / 60:.1f} min ({i} registers, "
                f"{i / max(dur, 0.001):.1f} reg/s)")
    except KeyboardInterrupt:
        log("Stop requested (Ctrl+C): saving the current batch...")
        flush_batch()
    finally:
        try:
            s.close()
        except OSError:
            pass
        con.close()
    tot = max(time.time() - t0, 0.001)
    log("=== Time summary ===")
    log(f"Register list build : {t_list:.1f} s")
    log(f"SQLite setup         : {t_db - t_list:.1f} s")
    log(f"Files + connection   : {t_conn:.1f} s")
    log(f"Cycles               : {cycle} | registers read: {stats['read']} "
        f"| in error: {stats['err']}")
    if n_dead:
        log(f"Unimplemented skipped : {n_dead} (--exclude-dead, never a value, {DUMP_DEAD}x 0100)")
    log(f"Total duration       : {tot / 60:.1f} min "
        f"({stats['read'] / max(tot - t_list - t_db, 0.001):.1f} reg/s)")
    log(f"eBUS wait            : {stats['wait'] / 60:.1f} min "
        f"({100 * stats['wait'] / tot:.0f}% of total)")
    log(f"CSV/SQLite flush     : {stats['flush']:.1f} s")
    if range_time:
        log("Per range (top 10):")
        for pref, t in sorted(range_time.items(), key=lambda x: -x[1])[:10]:
            n = range_cnt[pref]
            log(f"  Range {pref}nn: {t / 60:.1f} min ({n} regs, "
                f"{n / max(t, 0.001):.1f} reg/s)")
    log(f"Done: {out}")
    log(f"Registers in error (to retest later): {out_err}")


if __name__ == "__main__":
    main()
