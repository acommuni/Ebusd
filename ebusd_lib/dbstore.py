# -*- coding: utf-8 -*-
"""SQLite access: shared helpers, ad-hoc inserts, dead registers, startup check."""
import json
import os
import sqlite3
import time

from . import csvconfig
from .decoding import decode_dump, num_from_reply, reply_kind
from .logutil import log
from .paths import DB


def connect(timeout=10):
    """Opens the dump database (WAL-friendly: timeout on concurrent writes)."""
    return sqlite3.connect(DB, timeout=timeout)


def db_json(sql, params=()):
    """Executes a SELECT and returns the JSON (list of dicts)."""
    con = sqlite3.connect(DB, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(sql, params).fetchall()
        return json.dumps([dict(r) for r in rows], ensure_ascii=False)
    finally:
        con.close()


def insert_measure(reg, reply):
    """Inserts an ad-hoc read into the history, like the dump (same decoding).
    Returns True if inserted."""
    d = decode_dump(reply)
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    cfg = csvconfig.CFG_FMT.get(reg)
    enum = ""
    if cfg and cfg.get("enum"):
        # positional value of the main field first (handles IGN bytes and templates)
        v = num_from_reply(reg, reply)
        if v is not None:
            try:
                enum = cfg["enum"].get(int(v)) or ""
            except (ValueError, TypeError):
                pass
        if not enum:
            raw = d.get(cfg["col"])
            if raw not in ("", None):
                try:
                    enum = cfg["enum"].get(int(raw)) or ""
                except ValueError:
                    pass
    csv_id = csvconfig.CFG_NAME.get(reg, "")
    con = sqlite3.connect(DB, timeout=10)
    try:
        con.execute(
            "INSERT INTO mesures (register,timestamp,reply,csv_id,enum,nn,ign,uch,uch_signed,"
            "uin_le,uin_le_div10,sin_le,sin_le_div10,uin_be,uin_be_div10,bcd,uin3_le,"
            "uin3_le_div10) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (reg, ts, reply, csv_id, enum, d["nn"], d["ign"], d["uch"], d["uch_signed"],
             d["uin_le"], d["uin_le_div10"], d["sin_le"], d["sin_le_div10"], d["uin_be"],
             d["uin_be_div10"], d["bcd"], d["uin3_le"], d["uin3_le_div10"]))
        con.commit()
        return True
    except sqlite3.Error as e:
        log(f"WARNING: insert failed ({e})")
        return False
    finally:
        con.close()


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
    counts = {}
    try:
        for reg, reply in con.execute(
                "SELECT register, reply FROM mesures"
                " WHERE (erreur IS NULL OR erreur = '')"):
            if reg not in wanted:
                continue
            k = reply_kind(reply)
            c = counts.setdefault(reg, [0, 0])
            if k == "val":
                c[0] += 1
            elif k == "0100":
                c[1] += 1
        for reg, (n_val, n_0100) in counts.items():
            if n_val == 0 and n_0100 >= n:
                out.add(reg)
    except sqlite3.Error:
        return out
    return out


def check_db():
    """Startup check: existence, size, content, WAL mode + indexes (viewer)."""
    print("SQLite database:", DB)
    if not os.path.exists(DB):
        print("ERROR: database not found. Run dump_registres.bat first (or check data\\dump_registres.sqlite).")
    if os.path.exists(DB):
        print("Size:", os.path.getsize(DB), "bytes")
        try:
            con = sqlite3.connect(DB, timeout=5)
            n, mn, mx = con.execute(
                "SELECT COUNT(*), MIN(timestamp), MAX(timestamp) FROM mesures").fetchone()
            nerr = con.execute(
                "SELECT COUNT(*) FROM mesures WHERE erreur IS NOT NULL AND erreur <> ''").fetchone()[0]
            print(f"Content: {n} measurements, from {mn} to {mx}")
            print(f"          {nerr} rows in error")
            # WAL mode if possible: reads concurrent with dump writes
            try:
                con.execute("PRAGMA journal_mode=WAL")
            except sqlite3.Error:
                pass
            # Indexes for filtered/paginated queries (created once, instant here)
            try:
                con.execute("CREATE INDEX IF NOT EXISTS idx_mes_reg_ts ON mesures(register, timestamp)")
                con.execute("CREATE INDEX IF NOT EXISTS idx_mes_ts ON mesures(timestamp)")
                con.commit()
            except sqlite3.Error as e:
                print("WARNING: indexes not created:", e)
            con.close()
        except sqlite3.Error as e:
            print("WARNING: cannot read for now:", e)


def _hunt_con():
    """Opens the database and makes sure the hunt table exists."""
    con = connect()
    con.execute("CREATE TABLE IF NOT EXISTS hunt ("
                "register TEXT PRIMARY KEY, added TEXT)")
    return con


def hunt_list():
    """Registers currently hunted (sorted). Shared by the viewer and --hunt."""
    con = _hunt_con()
    try:
        return [r[0] for r in con.execute("SELECT register FROM hunt ORDER BY register")]
    finally:
        con.close()


def hunt_add(reg):
    """Adds a register to the hunt list (ignored if already there)."""
    con = _hunt_con()
    try:
        con.execute("INSERT OR IGNORE INTO hunt (register, added) "
                    "VALUES (?, datetime('now', 'localtime'))", (reg,))
        con.commit()
    finally:
        con.close()


def hunt_remove(reg):
    """Removes a register from the hunt list."""
    con = _hunt_con()
    try:
        con.execute("DELETE FROM hunt WHERE register = ?", (reg,))
        con.commit()
    finally:
        con.close()
