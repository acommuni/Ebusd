#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""eBUS register dump via ebusd, with multi-format decoding, in a loop.

Python version of dump_registres.ps1: same outputs (CSV + SQLite), same protocol.
Merged lists: live registers (sweep*.csv) + config CSV registers
+ audit ranges; or only the CSV with --csv-only.

The implementation is split into the ebusd_lib package (config, reglist,
decoding, ebusd, dbstore); this entry point keeps the dump loop itself.

Usage:
  python dump_registres.py                      (90 min by default)
  python dump_registres.py --minutes 240        (4 hours)
  python dump_registres.py --csv-only           (only the config CSV registers)
  python dump_registres.py --exclude-errors     (skip registers in error for the next cycles)
Ctrl+C for a clean stop (the current cycle is saved in batches of 100).
"""
import argparse
import os
import sqlite3
import sys
import time
from collections import Counter
from datetime import datetime, timedelta

from ebusd_lib import config, dbstore, dumpsessions, ebusd, reglist
from ebusd_lib.decoding import decode
from ebusd_lib.paths import BASE, DB, LOGDIR, clean_pycache

RX_ID = config.RX_ID


def log(msg):
    print(f"{datetime.now():%H:%M:%S} {msg}", flush=True)


def fmt_dur(sec):
    """Human duration for estimates: '~2.3 min' or '~45 s'."""
    if sec <= 0:
        return "~0 s"
    if sec >= 90:
        return f"~{sec / 60:.1f} min"
    return f"~{max(sec, 1):.0f} s"


def dump_kind(args):
    """Primary session type, with combined options preserved separately."""
    if args.hunt:
        return "hunt"
    if args.csv_only:
        return "csv"
    if args.live_only or args.exclude_dead:
        return "alive"
    if args.errors_only:
        return "errors"
    if args.list:
        return "list"
    if args.least_first:
        return "least"
    return "full"


def dump_options(args):
    """Lossless command-line flags stored alongside the primary type."""
    names = ("hunt", "csv_only", "live_only", "exclude_dead", "errors_only",
             "list", "least_first", "exclude_errors")
    options = [name.replace("_", "-") for name in names if getattr(args, name, False)]
    options.append(f"minutes-{args.minutes:g}")
    return ",".join(options)


def insert_measure_batch(con, batch, err_batch, session_id, cycle_id):
    """Inserts one flushed batch with its optional dump session/cycle links."""
    if batch:
        con.executemany(
            "INSERT INTO mesures (register,timestamp,reply,csv_id,enum,nn,ign,uch,uch_signed,"
            "uin_le,uin_le_div10,sin_le,sin_le_div10,uin_be,uin_be_div10,bcd,uin3_le,"
            "uin3_le_div10,dump_session_id,dump_cycle_id)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [line.split(";") + [session_id, cycle_id] for line in batch])
    for line in err_batch:
        con.execute(
            "INSERT INTO mesures (register,timestamp,csv_id,erreur,"
            "dump_session_id,dump_cycle_id) VALUES (?,?,?,?,?,?)",
            line.split(";") + [session_id, cycle_id])


def main():
    launch_started = datetime.now()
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
    ap.add_argument("--hunt", action="store_true",
                    help="read only the hunt list (hunt table of the database, "
                         "maintained by the viewer's Hunt view)")
    ap.add_argument("--errors-only", action="store_true",
                    help="read only the registers that went in error in dump_erreurs_*.csv")
    ap.add_argument("--errors-window", type=float, default=24,
                    help="window in hours of dump_erreurs files considered (default 24)")
    ap.add_argument("--live-only", action="store_true",
                    help="intersection of audit ranges with registers that already answered "
                         "(DISTINCT in the database: no dead address)")
    ap.add_argument("--least-first", action="store_true",
                    help="one attempt level per cycle: read only the registers with the "
                         "smallest attempt count in the database (all the never-read ones "
                         "first, then all the 1-attempt ones, ...; register order kept "
                         "within each group)")
    ap.add_argument("--tracking-source", choices=("script", "advanced-hunt"),
                    default="script", help=argparse.SUPPRESS)
    ap.add_argument("--hunt-run-id", type=int, help=argparse.SUPPRESS)
    args = ap.parse_args()

    os.makedirs(LOGDIR, exist_ok=True)
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    n = clean_pycache()
    if n:
        log(f"Python cache cleaned ({n} __pycache__ directory)")

    # ---- 1. List of registers to read ----
    t0 = time.time()
    if args.hunt:
        # hunt list from the database (viewer Hunt view) -> strict list mode
        hunt_regs = dbstore.hunt_list()
        if not hunt_regs:
            log("Hunt list is empty: add registers in the viewer's Hunt view first.")
            sys.exit(1)
        config.DUMP_LIST = hunt_regs
        args.list = True
        log(f"Hunt mode: {len(hunt_regs)} registers from the database hunt table")
    lst, known, enums = reglist.build(args, log)
    if args.hunt:
        # echo the actual hunt list (id + CSV name when known)
        log("Hunt list: " + ", ".join(r + (f" ({known[r]})" if r in known else "") for r in lst))
    log(f"Configuration : ebusd {config.EBUSD_IP}:{config.EBSD_PORT}")
    log(f"Config CSV: {config.CFG_CSV}")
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
        dead = dbstore.dead_registers(con, lst, config.DEAD_N)
        n_dead = len(dead)
        lst = [r for r in lst if r not in dead]
        log(f"Unimplemented registers skipped (--exclude-dead, never a value, "
            f"{config.DEAD_N}x 0100): {n_dead} | remaining: {len(lst)}")

    # ---- 2c. Least-read first (--least-first) ----
    if args.least_first:
        att = {row[0]: row[1] for row in con.execute(
            "SELECT register, COUNT(*) FROM mesures GROUP BY register")}
        lst.sort(key=lambda r: (att.get(r, 0), r))
        dist = Counter(att.get(r, 0) for r in lst)
        tops = ", ".join(f"{t} attempt(s): {dist[t]}" for t in sorted(dist)[:8])
        log(f"Least-read first (--least-first): {tops}"
            + (f" | ... | max: {max(dist)} attempts" if len(dist) > 8 else ""))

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
    log(f"Connecting to ebusd {config.EBUSD_IP}:{config.EBSD_PORT} ...")
    try:
        s = ebusd.connect()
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
    session_id = None
    active_cycle_id = None
    cycle_errors = 0
    cycle_status = "done"
    session_status = "done"
    i = 0
    try:
        session_id = dumpsessions.start_session(
            con, dump_kind(args), launch_started,
            len([r for r in lst if r not in skip]), source=args.tracking_source,
            options=dump_options(args), hunt_run_id=args.hunt_run_id)
        log(f"Dump session: {session_id} | type: {dump_kind(args)}"
            + (f" | hunt run: {args.hunt_run_id}" if args.hunt_run_id else ""))
    except Exception:
        # The main loop's finally is not active yet: close what was opened here.
        if session_id is not None:
            try:
                dumpsessions.finish_session(con, session_id, datetime.now(), "error")
            except (sqlite3.Error, ValueError) as e:
                log(f"WARNING: cannot close dump session ({e})")
        try:
            s.close()
        except OSError:
            pass
        con.close()
        raise

    def flush_batch():
        if not batch and not err_batch:
            return
        fb0 = time.time()
        if batch:
            with open(out, "a", encoding="utf-8", newline="") as f:
                f.write("\n".join(batch) + "\n")
        insert_measure_batch(con, batch, err_batch, session_id, active_cycle_id)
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
        return max(config.DUMP_SPEED, 0.001)

    try:
        while datetime.now() < end:
            cycle += 1
            cycle_start = datetime.now()
            att = {}
            if args.least_first:
                # re-order from the current attempt counts (updated in the
                # database after each cycle): never-read registers come first
                att = {row[0]: row[1] for row in con.execute(
                    "SELECT register, COUNT(*) FROM mesures GROUP BY register")}
                lst.sort(key=lambda r: (att.get(r, 0), r))
            todo = [r for r in lst if r not in skip]
            if args.least_first and todo:
                # one attempt level per cycle: only the registers whose attempt
                # count is the smallest of the list (whole group: all the 0s,
                # then all the 1s, ...)
                m = att.get(todo[0], 0)
                todo = [r for r in todo if att.get(r, 0) == m]
            est = len(todo) / est_speed(cycle_start)
            cycle_errors = 0
            cycle_status = "done"
            active_cycle_id = dumpsessions.start_cycle(
                con, session_id, cycle, cycle_start, len(todo))
            log(f"=== Cycle {cycle} - start {cycle_start:%Y-%m-%d %H:%M:%S} - "
                f"{len(todo)} registers to dump, cycle remaining {fmt_dur(est)} ===")
            i = 0
            cur_range = ""
            # per-range count: the "Range XXnn" trace only appears if the
            # range actually contains registers to dump (conf/list mode)
            cnt = Counter(r[:2] for r in todo)
            for r in todo:
                if r in skip:
                    continue
                pref = r[:2]
                if pref != cur_range:
                    cur_range = pref
                    if cnt.get(pref, 0) > 0:
                        est = cnt[pref] / est_speed(cycle_start)
                        log(f"-- Range {pref}nn: {cnt[pref]} registers, "
                            f"start {datetime.now():%H:%M:%S} ({fmt_dur(est)})")
                tr0 = time.time()
                try:
                    resp = ebusd.recv_reply(s, r)
                except OSError:
                    log("ERROR: ebusd connection lost, reconnecting...")
                    try:
                        s.close()
                    except OSError:
                        pass
                    try:
                        s = ebusd.connect()
                        s.settimeout(0.5)
                        resp = ebusd.recv_reply(s, r)
                    except OSError as e:
                        log(f"ERROR: cannot reconnect ({e}), stopping.")
                        cycle_status = "error"
                        session_status = "error"
                        break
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
                    cycle_errors += 1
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
                    speed = i / max(el, 0.001)
                    remaining = max(len(todo) - i, 0) / est_speed(cycle_start)
                    log(f"  Cycle {cycle} range {cur_range}nn: {i} / {len(todo)}"
                        f" ({speed:.1f} reg/s, cycle remaining {fmt_dur(remaining)})")
            flush_batch()
            cycle_end = datetime.now()
            dur = (cycle_end - cycle_start).total_seconds()
            dumpsessions.finish_cycle(con, active_cycle_id, cycle_end, cycle_status,
                                      i, cycle_errors)
            active_cycle_id = None
            sess_time += dur
            log(f"Cycle {cycle} {cycle_status} in {dur / 60:.1f} min ({i} registers, "
                f"{i / max(dur, 0.001):.1f} reg/s)")
            if session_status == "error":
                break
    except KeyboardInterrupt:
        cycle_status = "stopped"
        session_status = "stopped"
        log("Stop requested (Ctrl+C): saving the current batch...")
        flush_batch()
    except Exception:
        cycle_status = "error"
        session_status = "error"
        raise
    finally:
        ended = datetime.now()
        if active_cycle_id is not None:
            try:
                dumpsessions.finish_cycle(con, active_cycle_id, ended, cycle_status,
                                          i, cycle_errors)
            except (sqlite3.Error, ValueError) as e:
                log(f"WARNING: cannot close dump cycle ({e})")
        if session_id is not None:
            try:
                dumpsessions.finish_session(con, session_id, ended, session_status)
            except (sqlite3.Error, ValueError) as e:
                log(f"WARNING: cannot close dump session ({e})")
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
        log(f"Unimplemented skipped : {n_dead} (--exclude-dead, never a value, {config.DEAD_N}x 0100)")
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
