# -*- coding: utf-8 -*-
"""SQLite access: shared helpers, ad-hoc inserts, dead registers, startup check."""
import csv
import datetime
import json
import os
import re
import sqlite3
import time

from . import csvconfig, dumpsessions
from .decoding import decode_dump, num_from_reply, reply_kind
from .logutil import log
from .paths import DB, BACKUPDIR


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


# Columns derived from the stored reply/configuration. Register, timestamp,
# reply and erreur are deliberately excluded: recalculation never rewrites them.
RECALC_COLS = ("csv_id", "enum", "nn", "ign", "uch", "uch_signed", "bcd",
               "uin_le", "uin_le_div10", "sin_le", "sin_le_div10", "uin_be",
               "uin_be_div10", "uin3_le", "uin3_le_div10")


def _recalc_values(reg, reply):
    """Builds the storable decoded values for one existing reply."""
    d = decode_dump(reply)
    values = {c: d.get(c, "") for c in RECALC_COLS}
    values["csv_id"] = csvconfig.CFG_NAME.get(reg, "")
    values["enum"] = ""
    cfg = csvconfig.CFG_FMT.get(reg)
    if cfg and cfg.get("enum"):
        # Prefer the positional main-field value (leading IGN bytes included),
        # then fall back to the generic column like insert_measure().
        v = num_from_reply(reg, reply)
        if v is None:
            v = d.get(cfg.get("col") or "", "")
        try:
            key = int(float(str(v).strip()))
            label = cfg["enum"].get(key)
            if label is not None:
                # Same "value=label" representation as dump_registres.py.
                values["enum"] = f"{key}={label}"
        except (ValueError, TypeError):
            pass
    return values


def recalculate_register(reg, confirm=False):
    """Recomputes stored decoded columns from replies for one register.

    A CSV backup of every changed row is written before the UPDATE. The whole
    operation runs in one IMMEDIATE transaction and targets rows by rowid.
    Returns a JSON-ready result dict; no exception is raised to the HTTP handler.
    """
    if not confirm:
        return {"error": "Confirmation required for database recalculation."}
    if not re.match(r"^(?:[0-9a-f]{2}|[0-9a-f]{4})$", reg or ""):
        return {"error": "Invalid register."}
    con = sqlite3.connect(DB, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        con.execute("BEGIN IMMEDIATE")
        rows = con.execute(
            "SELECT rowid AS _rowid, * FROM mesures WHERE register = ?"
            " AND reply IS NOT NULL AND reply <> '' AND reply NOT LIKE 'ERR%'"
            " ORDER BY rowid", (reg,)).fetchall()
        changes = []
        scanned = 0
        for row in rows:
            old = dict(row)
            new = _recalc_values(reg, old.get("reply"))
            if not new.get("nn"):
                continue       # invalid/undecodable reply: preserve the row as-is
            scanned += 1
            if any((old.get(c) or "") != (new.get(c) or "") for c in RECALC_COLS):
                changes.append((old, new))
        if not changes:
            con.rollback()
            return {"ok": True, "scanned": scanned, "updated": 0, "backup": ""}

        os.makedirs(BACKUPDIR, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        filename = f"recalc_{reg}_{stamp}.csv"
        backup_path = os.path.join(BACKUPDIR, filename)
        header = list(changes[0][0].keys())
        with open(backup_path, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerow(header)
            for old, _new in changes:
                writer.writerow([old.get(c) for c in header])

        assignments = ",".join(c + "=?" for c in RECALC_COLS)
        params = [tuple(new[c] for c in RECALC_COLS) + (old["_rowid"],)
                  for old, new in changes]
        con.executemany("UPDATE mesures SET " + assignments + " WHERE rowid=?", params)
        con.commit()
        log(f"RECALC {reg}: {len(changes)}/{scanned} rows updated; backup {backup_path}")
        return {"ok": True, "scanned": scanned, "updated": len(changes),
                "backup": filename}
    except (OSError, sqlite3.Error) as e:
        con.rollback()
        log(f"WARNING: recalculation failed for {reg}: {e}")
        return {"error": f"Database recalculation failed: {e}"}
    finally:
        con.close()


def insert_measure(reg, reply, session_id=None, cycle_id=None, con=None):
    """Inserts one read with optional dump session/cycle links.

    Each successful insert is committed immediately, including when the caller
    supplies a connection, so a multi-register unit read holds no write lock
    while waiting for the next ebusd answer. Returns True if inserted.
    """
    if (session_id is None) != (cycle_id is None):
        raise ValueError("Both dump session and cycle IDs are required.")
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
    own = con is None
    if own:
        con = sqlite3.connect(DB, timeout=10)
    try:
        columns = ("register,timestamp,reply,csv_id,enum,nn,ign,uch,uch_signed,"
                   "uin_le,uin_le_div10,sin_le,sin_le_div10,uin_be,uin_be_div10,bcd,"
                   "uin3_le,uin3_le_div10")
        placeholders = "?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
        params = [reg, ts, reply, csv_id, enum, d["nn"], d["ign"], d["uch"],
                  d["uch_signed"], d["uin_le"], d["uin_le_div10"], d["sin_le"],
                  d["sin_le_div10"], d["uin_be"], d["uin_be_div10"], d["bcd"],
                  d["uin3_le"], d["uin3_le_div10"]]
        if session_id is not None or cycle_id is not None:
            dumpsessions.ensure_schema(con)
            columns += ",dump_session_id,dump_cycle_id"
            placeholders += ",?,?"
            params += [session_id, cycle_id]
        con.execute(
            "INSERT INTO mesures (" + columns + ") VALUES (" + placeholders + ")",
            params)
        con.commit()
        return True
    except sqlite3.Error as e:
        con.rollback()
        log(f"WARNING: insert failed ({e})")
        return False
    finally:
        if own:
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
