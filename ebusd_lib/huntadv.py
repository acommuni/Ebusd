# -*- coding: utf-8 -*-
"""Advanced event-driven hunt: sessions, observations, dumps and correlation.

The measurement table is never changed by the analysis. Session data and
candidate validations live in dedicated tables. Correlations are heuristic
evidence for a human to validate, not automatic register identification.
"""
import json
import math
import os
import re
import signal
import sqlite3
import statistics
import subprocess
import sys
import threading
import unicodedata
import uuid
from datetime import datetime, timedelta

from . import csvconfig, dumpsessions
from .decoding import (decode_dump, decode_telegram, num_from_reply,
                      val_from_reply)
from .logutil import log
from .paths import BASE, DB, LOGDIR


EVENT_KINDS = {
    "tap_open": "Open tap",
    "tap_open_second": "Open second tap",
    "tap_close": "Close tap",
    "heating_on": "Heating on",
    "heating_off": "Heating off",
    "setpoint": "Temperature setpoint changed",
    "note": "Note / other event",
}
VALUE_COLS = (
    "uch", "uch_signed", "bcd", "uin_le", "uin_le_div10", "sin_le",
    "sin_le_div10", "uin_be", "uin_be_div10", "uin3_le", "uin3_le_div10",
)
MAX_ROWS = 300000
RX_REG = re.compile(r"^(?:[0-9a-f]{2}|[0-9a-f]{4})$")
RX_COL = re.compile(r"^(?:dec|[a-z][a-z0-9_]*|field:[0-9]+)$")

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS hunt (
       register TEXT PRIMARY KEY, added TEXT)""",
    """CREATE TABLE IF NOT EXISTS hunt_sessions (
       id INTEGER PRIMARY KEY AUTOINCREMENT,
       name TEXT NOT NULL,
       notes TEXT NOT NULL DEFAULT '',
       started TEXT NOT NULL,
       ended TEXT,
       created TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS hunt_events (
       id INTEGER PRIMARY KEY AUTOINCREMENT,
       session_id INTEGER NOT NULL REFERENCES hunt_sessions(id) ON DELETE CASCADE,
       timestamp TEXT NOT NULL,
       kind TEXT NOT NULL,
       description TEXT NOT NULL DEFAULT '',
       created TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS hunt_observations (
       id INTEGER PRIMARY KEY AUTOINCREMENT,
       session_id INTEGER NOT NULL REFERENCES hunt_sessions(id) ON DELETE CASCADE,
       timestamp TEXT NOT NULL,
       label TEXT NOT NULL,
       value TEXT NOT NULL,
       unit TEXT NOT NULL DEFAULT '',
       tolerance REAL NOT NULL DEFAULT 0,
       source TEXT NOT NULL DEFAULT '',
       notes TEXT NOT NULL DEFAULT '',
       created TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS hunt_runs (
       id INTEGER PRIMARY KEY AUTOINCREMENT,
       session_id INTEGER NOT NULL REFERENCES hunt_sessions(id) ON DELETE CASCADE,
       owner TEXT NOT NULL,
       scope TEXT NOT NULL,
       minutes REAL NOT NULL,
       status TEXT NOT NULL,
       started TEXT NOT NULL,
       ended TEXT,
       pid INTEGER,
       returncode INTEGER,
       logfile TEXT NOT NULL DEFAULT '',
       error TEXT NOT NULL DEFAULT '',
       dump_session_id TEXT,
       dump_date TEXT,
       date_source TEXT NOT NULL DEFAULT 'script')""",
    """CREATE TABLE IF NOT EXISTS hunt_candidates (
       session_id INTEGER NOT NULL REFERENCES hunt_sessions(id) ON DELETE CASCADE,
       register TEXT NOT NULL,
       col TEXT NOT NULL,
       score REAL NOT NULL,
       status TEXT NOT NULL DEFAULT 'candidate',
       payload TEXT NOT NULL,
       updated TEXT NOT NULL,
       PRIMARY KEY (session_id, register, col))""",
    """CREATE INDEX IF NOT EXISTS idx_hunt_events_session_ts
       ON hunt_events(session_id, timestamp)""",
    """CREATE INDEX IF NOT EXISTS idx_hunt_observations_session_ts
       ON hunt_observations(session_id, timestamp)""",
    """CREATE INDEX IF NOT EXISTS idx_hunt_runs_session
       ON hunt_runs(session_id, id)""",
)

_PROCESSES = {}
_LOCK = threading.RLock()
_OWNER = uuid.uuid4().hex


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _connect():
    con = sqlite3.connect(DB, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def ensure_schema():
    """Creates only the advanced-hunt tables; mesures is left untouched."""
    con = _connect()
    try:
        for statement in SCHEMA:
            con.execute(statement)
        columns = {row[1] for row in con.execute("PRAGMA table_info(hunt_runs)")}
        additions = (
            ("dump_session_id", "TEXT"),
            ("dump_date", "TEXT"),
            ("date_source", "TEXT NOT NULL DEFAULT 'script'"),
        )
        for name, declaration in additions:
            if name in columns:
                continue
            try:
                con.execute(f"ALTER TABLE hunt_runs ADD COLUMN {name} {declaration}")
            except sqlite3.Error as exc:
                if "duplicate column name" not in str(exc).lower():
                    raise
        con.commit()
    finally:
        con.close()


def _text(value, label, maximum=2000, required=False):
    text = " ".join(str(value or "").split())
    if required and not text:
        raise ValueError(label + " is required.")
    if len(text) > maximum:
        raise ValueError(f"{label} is too long (maximum {maximum} characters).")
    return text


def _timestamp(value, default_now=False):
    text = str(value or "").strip().replace("T", " ")
    if not text and default_now:
        return _now()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    raise ValueError("Invalid timestamp; use YYYY-MM-DD HH:MM:SS.")


def _parse_timestamp(value):
    try:
        return datetime.strptime(str(value)[:19], "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def _number(value, label="Value"):
    text = str(value or "").strip().replace(",", ".")
    try:
        number = float(text)
    except ValueError:
        raise ValueError(label + " must be numeric.")
    if not math.isfinite(number):
        raise ValueError(label + " must be finite.")
    return number


def _int_param(q, key, default, minimum, maximum):
    try:
        value = int(q.get(key, default))
    except (TypeError, ValueError):
        raise ValueError(key + " must be an integer.")
    if not minimum <= value <= maximum:
        raise ValueError(f"{key} must be between {minimum} and {maximum}.")
    return value


def _float_param(q, key, default, minimum, maximum):
    try:
        value = float(q.get(key, default))
    except (TypeError, ValueError):
        raise ValueError(key + " must be numeric.")
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError(f"{key} must be between {minimum} and {maximum}.")
    return value


def _session_id(q):
    return _int_param(q, "session_id", 0, 1, 2147483647)


def _session(con, session_id):
    row = con.execute("SELECT * FROM hunt_sessions WHERE id=?", (session_id,)).fetchone()
    if not row:
        raise ValueError("Hunt session not found.")
    return row


def _candidate(row):
    item = dict(row)
    payload = json.loads(item.pop("payload") or "{}")
    item.update(payload)
    item["status"] = row["status"]
    item["updated"] = row["updated"]
    return _enrich_candidate(item)


def list_sessions():
    ensure_schema()
    con = _connect()
    try:
        rows = con.execute(
            """SELECT s.*,
               (SELECT COUNT(*) FROM hunt_events e WHERE e.session_id=s.id) n_events,
               (SELECT COUNT(*) FROM hunt_observations o WHERE o.session_id=s.id) n_observations,
               (SELECT status FROM hunt_runs r WHERE r.session_id=s.id
                ORDER BY r.id DESC LIMIT 1) run_status
               FROM hunt_sessions s ORDER BY s.id DESC LIMIT 200""").fetchall()
        return {"sessions": [dict(r) for r in rows]}
    finally:
        con.close()


def new_session(q):
    name = _text(q.get("name"), "Session name", 200, True)
    notes = _text(q.get("notes"), "Notes", 4000)
    ensure_schema()
    con = _connect()
    try:
        cur = con.execute(
            "INSERT INTO hunt_sessions (name,notes,started,created) VALUES (?,?,?,?)",
            (name, notes, _now(), _now()))
        con.commit()
        return {"ok": True, "session_id": cur.lastrowid}
    finally:
        con.close()


def get_session(q):
    session_id = _session_id(q)
    ensure_schema()
    con = _connect()
    try:
        session = dict(_session(con, session_id))
        events = [dict(r) for r in con.execute(
            "SELECT * FROM hunt_events WHERE session_id=? ORDER BY timestamp,id",
            (session_id,))]
        observations = [dict(r) for r in con.execute(
            "SELECT * FROM hunt_observations WHERE session_id=? ORDER BY timestamp,id",
            (session_id,))]
        runs = [dict(r) for r in con.execute(
            "SELECT * FROM hunt_runs WHERE session_id=? ORDER BY id DESC LIMIT 20",
            (session_id,))]
        candidates = [_candidate(r) for r in con.execute(
            "SELECT * FROM hunt_candidates WHERE session_id=?"
            " ORDER BY score DESC,register,col LIMIT 200", (session_id,))]
        return {"session": session, "events": events, "observations": observations,
                "runs": runs, "candidates": candidates}
    finally:
        con.close()


def add_event(q):
    session_id = _session_id(q)
    kind = str(q.get("kind") or "").strip()
    if kind not in EVENT_KINDS:
        raise ValueError("Invalid event type.")
    timestamp = _timestamp(q.get("timestamp"), default_now=True)
    description = _text(q.get("description"), "Description", 2000)
    ensure_schema()
    con = _connect()
    try:
        _session(con, session_id)
        cur = con.execute(
            "INSERT INTO hunt_events (session_id,timestamp,kind,description,created)"
            " VALUES (?,?,?,?,?)",
            (session_id, timestamp, kind, description, _now()))
        con.commit()
        return {"ok": True, "id": cur.lastrowid}
    finally:
        con.close()


def delete_event(q):
    session_id = _session_id(q)
    event_id = _int_param(q, "id", 0, 1, 2147483647)
    ensure_schema()
    con = _connect()
    try:
        cur = con.execute(
            "DELETE FROM hunt_events WHERE id=? AND session_id=?", (event_id, session_id))
        con.commit()
        if not cur.rowcount:
            raise ValueError("Event not found in this session.")
        return {"ok": True}
    finally:
        con.close()


def add_observation(q):
    session_id = _session_id(q)
    timestamp = _timestamp(q.get("timestamp"), default_now=True)
    label = _text(q.get("label"), "Observation label", 200, True)
    value = _text(q.get("value"), "Observed value", 100, True)
    unit = _text(q.get("unit"), "Unit", 30)
    source = _text(q.get("source"), "Source", 100)
    notes = _text(q.get("notes"), "Notes", 2000)
    tolerance = _float_param(q, "tolerance", 0, 0, 1000000)
    ensure_schema()
    con = _connect()
    try:
        _session(con, session_id)
        cur = con.execute(
            """INSERT INTO hunt_observations
               (session_id,timestamp,label,value,unit,tolerance,source,notes,created)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (session_id, timestamp, label, value, unit, tolerance, source, notes, _now()))
        con.commit()
        return {"ok": True, "id": cur.lastrowid}
    finally:
        con.close()


def delete_observation(q):
    session_id = _session_id(q)
    observation_id = _int_param(q, "id", 0, 1, 2147483647)
    ensure_schema()
    con = _connect()
    try:
        cur = con.execute(
            "DELETE FROM hunt_observations WHERE id=? AND session_id=?",
            (observation_id, session_id))
        con.commit()
        if not cur.rowcount:
            raise ValueError("Observation not found in this session.")
        return {"ok": True}
    finally:
        con.close()


def set_candidate_status(q):
    session_id = _session_id(q)
    reg = str(q.get("reg") or "").strip().lower()
    col = str(q.get("col") or "").strip()
    status = str(q.get("status") or "").strip()
    if not RX_REG.match(reg) or not RX_COL.match(col):
        raise ValueError("Invalid register or decoding column.")
    if status not in ("candidate", "confirmed", "rejected"):
        raise ValueError("Invalid candidate status.")
    ensure_schema()
    con = _connect()
    try:
        cur = con.execute(
            """UPDATE hunt_candidates SET status=?,updated=?
               WHERE session_id=? AND register=? AND col=?""",
            (status, _now(), session_id, reg, col))
        con.commit()
        if not cur.rowcount:
            raise ValueError("Candidate not found; run the analysis again.")
        return {"ok": True}
    finally:
        con.close()


# ---- Dump process management -------------------------------------------------

def _run_dict(row):
    item = dict(row)
    with _LOCK:
        proc = _PROCESSES.get(item["id"])
        item["controllable"] = bool(proc and proc.poll() is None)
    return item


def _finish_linked_dump(con, row, ended, status):
    """Closes a still-running dump session linked to an exited Hunt process."""
    session_id = row["dump_session_id"] if "dump_session_id" in row.keys() else None
    if not session_id:
        return
    current = con.execute(
        "SELECT status FROM dump_sessions WHERE id=?", (session_id,)).fetchone()
    if current and current["status"] == "running":
        dumpsessions.finish_session(con, session_id, ended, status)


def _refresh_run(con, row):
    with _LOCK:
        proc = _PROCESSES.get(row["id"])
        if not proc:
            return
        rc = proc.poll()
        if rc is None:
            return
        _PROCESSES.pop(row["id"], None)
    status = "done" if rc == 0 else "error"
    session_status = "done" if rc == 0 else "stopped"
    ended = _now()
    con.execute(
        "UPDATE hunt_runs SET status=?,ended=?,returncode=? WHERE id=? AND owner=?",
        (status, ended, rc, row["id"], _OWNER))
    _finish_linked_dump(con, row, ended, session_status)
    con.commit()


def dump_status(q):
    ensure_schema()
    con = _connect()
    try:
        dumpsessions.expire_stale_sessions(con)
        session_id = _int_param(q, "session_id", 0, 0, 2147483647)
        if session_id:
            rows = con.execute(
                "SELECT * FROM hunt_runs WHERE session_id=? ORDER BY id DESC LIMIT 20",
                (session_id,)).fetchall()
        else:
            rows = con.execute(
                "SELECT * FROM hunt_runs ORDER BY id DESC LIMIT 20").fetchall()
        for row in rows:
            _refresh_run(con, row)
        rows = con.execute(
            "SELECT * FROM hunt_runs WHERE " +
            ("session_id=?" if session_id else "1=1") + " ORDER BY id DESC LIMIT 20",
            (session_id,) if session_id else ()).fetchall()
        return {"runs": [_run_dict(r) for r in rows]}
    finally:
        con.close()


def start_dump(q):
    if q.get("confirm") != "1":
        raise ValueError("Confirmation required before starting a dump.")
    session_id = _session_id(q)
    scope = str(q.get("scope") or "hunt").strip()
    if scope not in ("hunt", "csv", "live"):
        raise ValueError("Invalid dump scope.")
    minutes = _float_param(q, "minutes", 30, 1, 1440)
    ensure_schema()
    con = _connect()
    try:
        _session(con, session_id)
        if scope == "hunt":
            count = con.execute("SELECT COUNT(*) n FROM hunt").fetchone()["n"]
            if not count:
                raise ValueError("The Hunt list is empty; add registers before dumping.")
        started = _now()
        cur = con.execute(
            """INSERT INTO hunt_runs
               (session_id,owner,scope,minutes,status,started,dump_date,date_source)
               VALUES (?,?,?,?,'starting',?,?,'script')""",
            (session_id, _OWNER, scope, minutes, started, started))
        run_id = cur.lastrowid
        con.commit()
    finally:
        con.close()

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    rel_log = f"logs/hunt_dump_{run_id}_{stamp}.log"
    log_path = os.path.join(BASE, rel_log)
    os.makedirs(LOGDIR, exist_ok=True)
    cmd = [sys.executable, os.path.join(BASE, "dump_registres.py"),
           "--minutes", f"{minutes:g}",
           "--tracking-source", "advanced-hunt",
           "--hunt-run-id", str(run_id)]
    if scope == "hunt":
        cmd.append("--hunt")
    elif scope == "csv":
        cmd.append("--csv-only")
    else:
        cmd.extend(("--live-only", "--exclude-dead"))
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    try:
        with open(log_path, "w", encoding="utf-8") as output:
            proc = subprocess.Popen(
                cmd, cwd=BASE, stdin=subprocess.DEVNULL, stdout=output,
                stderr=subprocess.STDOUT, **kwargs)
        with _LOCK:
            _PROCESSES[run_id] = proc
        con = _connect()
        try:
            con.execute(
                "UPDATE hunt_runs SET status='running',pid=?,logfile=? WHERE id=? AND owner=?",
                (proc.pid, rel_log, run_id, _OWNER))
            con.commit()
        finally:
            con.close()
        log(f"ADVANCED HUNT dump {run_id} started (pid {proc.pid}, scope {scope})")
        return {"ok": True, "run_id": run_id, "pid": proc.pid, "logfile": rel_log}
    except (OSError, subprocess.SubprocessError) as exc:
        con = _connect()
        try:
            con.execute(
                "UPDATE hunt_runs SET status='error',ended=?,error=?,logfile=?"
                " WHERE id=? AND owner=?",
                (_now(), str(exc), rel_log, run_id, _OWNER))
            con.commit()
        finally:
            con.close()
        raise ValueError("Cannot start dump: " + str(exc))


def add_manual_dump_date(q):
    """Adds a manually entered dump date to an advanced-hunt session."""
    session_id = _session_id(q)
    dump_date = _timestamp(q.get("dump_date"))
    ensure_schema()
    con = _connect()
    try:
        _session(con, session_id)
        cur = con.execute(
            """INSERT INTO hunt_runs
               (session_id,owner,scope,minutes,status,started,ended,dump_date,date_source)
               VALUES (?,'manual','manual',0,'manual',?,?,?,'manual')""",
            (session_id, dump_date, dump_date, dump_date))
        con.commit()
        return {"ok": True, "run_id": cur.lastrowid, "dump_date": dump_date,
                "date_source": "manual"}
    finally:
        con.close()


def stop_dump(q):
    if q.get("confirm") != "1":
        raise ValueError("Confirmation required before stopping a dump.")
    run_id = _int_param(q, "run_id", 0, 1, 2147483647)
    ensure_schema()
    con = _connect()
    try:
        row = con.execute("SELECT * FROM hunt_runs WHERE id=? AND owner=?",
                          (run_id, _OWNER)).fetchone()
        if not row:
            raise ValueError("Active dump not found for this viewer instance.")
        with _LOCK:
            proc = _PROCESSES.get(run_id)
        if not proc or proc.poll() is not None:
            raise ValueError("This dump is no longer running.")
        try:
            if os.name == "nt":
                proc.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                os.killpg(proc.pid, signal.SIGINT)
            proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
        rc = proc.poll()
        with _LOCK:
            _PROCESSES.pop(run_id, None)
        ended = _now()
        con.execute(
            "UPDATE hunt_runs SET status='stopped',ended=?,returncode=? WHERE id=?",
            (ended, rc, run_id))
        _finish_linked_dump(con, row, ended, "stopped")
        con.commit()
        log(f"ADVANCED HUNT dump {run_id} stopped")
        return {"ok": True, "returncode": rc}
    finally:
        con.close()


def dump_log(q):
    run_id = _int_param(q, "run_id", 0, 1, 2147483647)
    ensure_schema()
    con = _connect()
    try:
        row = con.execute("SELECT * FROM hunt_runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            raise ValueError("Dump run not found.")
        _refresh_run(con, row)
        item = _run_dict(con.execute("SELECT * FROM hunt_runs WHERE id=?",
                                    (run_id,)).fetchone())
        rel = str(item.get("logfile") or "").replace("\\", "/")
        if not re.match(r"^logs/hunt_dump_[0-9]+_[0-9]{8}-[0-9]{6}\.log$", rel):
            return {**item, "log": ""}
        path = os.path.join(BASE, rel)
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
            text = "".join(lines[-200:])[-30000:]
        except OSError as exc:
            text = "Log unavailable: " + str(exc)
        return {**item, "log": text}
    finally:
        con.close()


# ---- Correlation -------------------------------------------------------------

def _float_or_none(value):
    if value in (None, ""):
        return None
    try:
        number = float(str(value).strip().replace(",", "."))
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _fmt_number(value):
    return f"{value:.6g}"


def _add_point(channels, reg, col, moment, timestamp, value, label="", unit="",
               field="", reply=""):
    number = _float_or_none(value)
    if number is None or moment is None:
        return
    key = (reg, col)
    channel = channels.setdefault(key, {
        "register": reg, "col": col, "csv_id": csvconfig.CFG_NAME.get(reg, ""),
        "unit": unit or "", "field": field or "", "points": [],
        "sample_reply": "", "nn_values": set(),
    })
    if unit and not channel["unit"]:
        channel["unit"] = unit
    if field and not channel["field"]:
        channel["field"] = field
    if reply:
        if not channel["sample_reply"]:
            channel["sample_reply"] = reply
        first = reply.split()[0]
        if (len(first) >= 2 and len(first) % 2 == 0
                and re.match(r"^[0-9a-f]+$", first)):
            channel["nn_values"].add(int(first[:2], 16))
    channel["points"].append({
        "t": moment, "ts": timestamp, "y": number,
        "label": str(label if label not in (None, "") else _fmt_number(number)),
    })


def _build_channels(rows):
    channels = {}
    for row in rows:
        reg = row["register"]
        reply = row.get("reply") or ""
        moment = _parse_timestamp(row.get("timestamp"))
        if not moment or not reply or reply.startswith("ERR"):
            continue
        timestamp = row["timestamp"]
        decoded = decode_dump(reply)
        cfg = csvconfig.CFG_FMT.get(reg) or {}
        for col in VALUE_COLS:
            raw = row.get(col)
            if raw in (None, ""):
                raw = decoded.get(col)
            unit = cfg.get("unit", "") if cfg.get("col") == col else ""
            _add_point(channels, reg, col, moment, timestamp, raw,
                       unit=unit, reply=reply)
        main = num_from_reply(reg, reply)
        if main is not None:
            shown = val_from_reply(reg, reply)
            _add_point(channels, reg, "dec", moment, timestamp, main, shown,
                       cfg.get("unit", ""), cfg.get("name", "main"), reply)
        fields = csvconfig.CFG_FIELDS.get(reg, [])
        if fields:
            for index, field in enumerate(decode_telegram(reply, fields, reg=reg)):
                name = field.get("name") or ""
                if (not name or name.startswith("_")
                        or str(field.get("typ") or "").startswith("IGN")):
                    continue
                _add_point(channels, reg, f"field:{index}", moment, timestamp,
                           field.get("raw_num"), field.get("value"),
                           field.get("unit", ""), name, reply)
    for channel in channels.values():
        channel["points"].sort(key=lambda p: (p["t"], p["ts"]))
        channel["nn_values"] = sorted(channel["nn_values"])
    return channels


def _fetch_rows(con, start, end, registers=None):
    base = """ FROM mesures
       WHERE timestamp BETWEEN ? AND ?
       AND (erreur IS NULL OR erreur='')
       AND reply IS NOT NULL AND reply<>'' AND reply NOT LIKE 'ERR%'"""
    columns = ("register,timestamp,reply,csv_id,erreur," + ",".join(VALUE_COLS))
    groups = [None] if registers is None else [
        registers[i:i + 400] for i in range(0, len(registers), 400)]
    if registers is not None and not registers:
        return []
    total = 0
    for group in groups:
        sql = "SELECT COUNT(*) n" + base
        params = [start, end]
        if group is not None:
            sql += " AND register IN (" + ",".join("?" for _ in group) + ")"
            params.extend(group)
        total += con.execute(sql, params).fetchone()["n"]
    if total > MAX_ROWS:
        raise ValueError(
            f"Analysis window contains {total} measurements (limit {MAX_ROWS}). "
            "Shorten the session or the before/after windows.")
    rows = []
    for group in groups:
        sql = "SELECT " + columns + base
        params = [start, end]
        if group is not None:
            sql += " AND register IN (" + ",".join("?" for _ in group) + ")"
            params.extend(group)
        sql += " ORDER BY register,timestamp"
        rows.extend(dict(r) for r in con.execute(sql, params))
    return rows


def _percentile(values, ratio):
    if not values:
        return 0.0
    values = sorted(values)
    pos = (len(values) - 1) * ratio
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return values[lo]
    return values[lo] + (values[hi] - values[lo]) * (pos - lo)


def _event_match(channel, event, before, after):
    moment = _parse_timestamp(event["timestamp"])
    points = channel["points"]
    if not moment:
        return None, 0.0
    pre = [p for p in points if moment - timedelta(seconds=before) <= p["t"] < moment]
    post = [p for p in points if moment <= p["t"] <= moment + timedelta(seconds=after)]
    if not pre or not post:
        return None, 0.0
    before_value = statistics.median(p["y"] for p in pre)
    after_value = statistics.median(p["y"] for p in post)
    delta = after_value - before_value
    effect = abs(delta)
    values = [p["y"] for p in points]
    span = _percentile(values, 0.9) - _percentile(values, 0.1)
    differences = [abs(b["y"] - a["y"]) for a, b in zip(points, points[1:])]
    noise = statistics.median(differences) if differences else 0.0
    threshold = max(2 * noise, 0.02 * span, 1e-9)
    if effect <= threshold:
        return None, 0.0
    strength = min(1.0, effect / max(span + noise, 1e-9))
    snr = effect / max(noise, 1e-9)
    quality = strength * (0.7 + 0.3 * min(1.0, snr / 5.0))
    changed = next((p for p in post if abs(p["y"] - before_value) > threshold), post[0])
    evidence = {
        "event_id": event["id"], "timestamp": event["timestamp"],
        "kind": event["kind"], "description": event.get("description", ""),
        "before": _fmt_number(before_value), "after": _fmt_number(after_value),
        "delta": _fmt_number(delta), "pre_ts": pre[-1]["ts"],
        "post_ts": changed["ts"],
        "delay": max(0, (changed["t"] - moment).total_seconds()),
        "strength": round(quality, 3),
    }
    return evidence, quality


def _unit_key(value):
    unit = "".join(str(value or "").lower().split())
    return {
        "°c": "c", "degc": "c", "celsius": "c", "degree": "c", "degrees": "c", "c": "c",
        "°f": "f", "degf": "f", "fahrenheit": "f", "f": "f",
        "percent": "%", "pct": "%", "%": "%",
        "lmin": "l/min", "liter/min": "l/min", "litre/min": "l/min",
        "m3h": "m3/h", "m³/h": "m3/h",
        "seconds": "s", "second": "s", "sec": "s",
        "minutes": "min", "minute": "min", "hours": "h", "hour": "h",
        "µbar": "ubar",
    }.get(unit, unit)


def _observation_match(channel, observation, window):
    moment = _parse_timestamp(observation["timestamp"])
    if not moment:
        return None, 0.0
    observed_unit = _unit_key(observation.get("unit"))
    channel_unit = _unit_key(channel.get("unit"))
    if observed_unit and channel_unit and observed_unit != channel_unit:
        return None, 0.0
    nearby = [p for p in channel["points"]
              if abs((p["t"] - moment).total_seconds()) <= window]
    if not nearby:
        return None, 0.0
    observed_text = str(observation["value"]).strip()
    observed = _float_or_none(observed_text)
    best = None
    if observed is not None:
        tolerance = float(observation.get("tolerance") or 0)
        if tolerance <= 0:
            tolerance = max(0.05, abs(observed) * 0.001)
        point = min(nearby, key=lambda p: abs(p["y"] - observed))
        difference = abs(point["y"] - observed)
        if difference <= tolerance:
            quality = max(0.2, 1.0 - difference / max(tolerance, 1e-9))
            best = (point, quality, difference)
    else:
        wanted = " ".join(observed_text.lower().split())
        for point in nearby:
            label = " ".join(str(point.get("label") or "").lower().split())
            if wanted and (wanted == label or wanted in label or label in wanted):
                quality = 1.0 if wanted == label else 0.7
                best = (point, quality, 0.0)
                break
    if not best:
        return None, 0.0
    point, quality, difference = best
    evidence = {
        "observation_id": observation["id"], "timestamp": observation["timestamp"],
        "label": observation["label"], "observed": observed_text,
        "unit": observation.get("unit", ""), "actual": point["label"],
        "actual_numeric": _fmt_number(point["y"]), "measurement_ts": point["ts"],
        "difference": _fmt_number(difference), "source": observation.get("source", ""),
    }
    return evidence, quality


def _sequence_bonus(events, evidence):
    by_id = {e["event_id"]: e for e in evidence}
    kinds = {}
    for event in events:
        kinds.setdefault(event["kind"], []).append(event["id"])
    bonuses = []
    for first, second in (("tap_open", "tap_close"),
                          ("tap_open_second", "tap_close"),
                          ("heating_on", "heating_off")):
        for left in kinds.get(first, []):
            for right in kinds.get(second, []):
                if left in by_id and right in by_id:
                    a = _float_or_none(by_id[left]["delta"]) or 0
                    b = _float_or_none(by_id[right]["delta"]) or 0
                    bonuses.append(1.0 if a * b < 0 else 0.0)
    return statistics.mean(bonuses) if bonuses else 0.0


def _score_channel(channel, events, observations, before, after, obs_window):
    evidence = []
    qualities = []
    for event in events:
        match, quality = _event_match(channel, event, before, after)
        if match:
            evidence.append(match)
            qualities.append(quality)
    observation_evidence = []
    observation_qualities = []
    for observation in observations:
        match, quality = _observation_match(channel, observation, obs_window)
        if match:
            observation_evidence.append(match)
            observation_qualities.append(quality)
    if not evidence and not observation_evidence:
        return None
    observation_quality = (statistics.mean(observation_qualities)
                           if observation_qualities else 0.0)
    if events:
        top = sorted(qualities, reverse=True)[:2]
        quality = statistics.mean(top) if top else 0.0
        coverage = len(evidence) / len(events)
        sequence = _sequence_bonus(events, evidence)
        score = 100 * (0.65 * quality + 0.15 * coverage
                       + 0.05 * sequence + 0.15 * observation_quality)
    else:
        score = 100 * observation_quality
    return {
        "register": channel["register"], "col": channel["col"],
        "csv_id": channel["csv_id"], "unit": channel["unit"],
        "field": channel["field"], "score": round(score, 1),
        "event_hits": len(evidence), "event_count": len(events),
        "observation_hits": len(observation_evidence),
        "observation_count": len(observations), "evidence": evidence,
        "observations": observation_evidence,
        "point_count": len(channel["points"]),
        "sample_reply": channel.get("sample_reply", ""),
        "nn_values": channel.get("nn_values", []),
    }


# ---- Register, measurement and CSV restitution -------------------------------

def _unique_text(values, limit=4):
    out = []
    for value in values:
        text = " ".join(str(value or "").split())
        if text and text not in out:
            out.append(text)
    return out[:limit]


def _event_behavior(events):
    if not events:
        return "Matches the manual observation(s) at the recorded time."
    kinds = {str(e.get("kind") or "") for e in events}
    deltas = [_float_or_none(e.get("delta")) for e in events]
    deltas = [d for d in deltas if d is not None]
    positive = any(d > 0 for d in deltas)
    negative = any(d < 0 for d in deltas)
    behaviors = []
    if kinds & {"tap_open", "tap_open_second", "tap_close"}:
        if positive and negative:
            behaviors.append("Reversible value change during the DHW draw sequence.")
        elif positive:
            behaviors.append("Value tends to rise during the DHW draw sequence.")
        elif negative:
            behaviors.append("Value tends to fall during the DHW draw sequence.")
        else:
            behaviors.append("Value changes around the DHW draw events.")
    if kinds & {"heating_on", "heating_off"}:
        if positive and negative:
            behaviors.append("Reversible value change during the heating sequence.")
        elif positive:
            behaviors.append("Value tends to rise during the heating sequence.")
        elif negative:
            behaviors.append("Value tends to fall during the heating sequence.")
        else:
            behaviors.append("Value changes around the heating events.")
    if "setpoint" in kinds:
        behaviors.append("Value responds to a temperature setpoint change.")
    if not behaviors:
        behaviors.append("Event-related variation; its physical meaning remains unknown.")
    return " ".join(behaviors)


def _measurement_hypothesis(candidate):
    observations = candidate.get("observations") or []
    events = candidate.get("evidence") or []
    labels = _unique_text(o.get("label") for o in observations)
    kinds = _unique_text(EVENT_KINDS.get(str(e.get("kind") or ""),
                                       str(e.get("kind") or "")) for e in events)
    if labels:
        label = " / ".join(labels)
    else:
        event_labels = []
        for e in events:
            kind = str(e.get("kind") or "")
            mapped = {
                "tap_open": "DHW draw response",
                "tap_open_second": "DHW draw response",
                "tap_close": "DHW draw response",
                "heating_on": "Central heating demand response",
                "heating_off": "Central heating demand response",
                "setpoint": "Temperature setpoint or controlled temperature",
                "note": "Unclassified event-related measurement",
            }.get(kind, "Event-related measurement")
            if mapped not in event_labels:
                event_labels.append(mapped)
        label = " / ".join(event_labels[:3]) or "Unidentified measurement"
    observed_units = _unique_text(o.get("unit") for o in observations if o.get("unit"))
    unit = str(candidate.get("unit") or "") or (observed_units[0] if observed_units else "")
    basis = []
    if labels:
        basis.append("Manual observation label(s): " + ", ".join(labels))
    if kinds:
        basis.append("Structured event(s): " + ", ".join(kinds))
    return {
        "label": label,
        "unit": unit,
        "behavior": _event_behavior(events),
        "basis": "; ".join(basis) or "No semantic evidence; identification required.",
        "confidence": ("Observation-backed hypothesis" if labels
                       else "Event-only hypothesis" if events else "Unconfirmed hypothesis"),
    }


def _csv_cell(value):
    return " ".join(str(value if value is not None else "").replace(",", ";").split())


def _csv_cells(values):
    return ",".join(_csv_cell(v) for v in values)


def _slug(value):
    ascii_text = (unicodedata.normalize("NFKD", str(value or ""))
                  .encode("ascii", "ignore").decode("ascii"))
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_text.lower()).strip("_")
    return slug[:48].strip("_")


def _field_divider(field):
    if field.get("enum"):
        return ";".join(f"{k}={v}" for k, v in field["enum"].items())
    divider = field.get("div", 1.0)
    try:
        number = float(divider or 1.0)
    except (TypeError, ValueError):
        return str(divider or "")
    if number == 1.0:
        return ""
    return f"{number:g}"


def _field_block(field, name=None):
    return [name if name is not None else field.get("name", ""),
            field.get("part", ""), field.get("typ", ""),
            _field_divider(field), field.get("unit", ""), ""]


def _config_summary(typ, divider="", unit=""):
    text = str(typ or "unknown type")
    if divider:
        text += " / " + str(divider)
    if unit:
        text += " · " + str(unit)
    return text


def _manual_config(candidate, reason):
    return {
        "status": "manual", "summary": "Manual determination required",
        "csv_line": "", "csv_field": "", "warning": reason,
        "sample_reply": candidate.get("sample_reply", ""),
        "confidence": "Insufficient or unsupported decoding evidence",
    }


def _existing_config(candidate, field, field_index=None):
    block = _field_block(field)
    warning = ("Existing CSV definition; validate that it represents the intended physical measurement. "
               "Use the copied row to compare or replace the existing definition, not to append a duplicate ID.")
    if field_index:
        warning += " This is one field block only; preceding fields determine its byte offset."
    return {
        "status": "existing", "summary": _config_summary(
            field.get("typ"), _field_divider(field), field.get("unit", "")),
        "csv_line": csvconfig.CFG_LINES.get(str(candidate.get("register") or ""), ""),
        "csv_field": _csv_cells(block), "warning": warning,
        "sample_reply": candidate.get("sample_reply", ""),
        "confidence": "Existing configuration, physical meaning still to validate",
    }


def _draft_config(candidate, measurement):
    col = str(candidate.get("col") or "")
    reg = str(candidate.get("register") or "")
    if col in ("uin_be", "uin_be_div10"):
        return _manual_config(
            candidate, "Big-endian decoding is not covered by this viewer's CSV decoder; determine the offset and type manually.")
    if col == "bcd":
        return _manual_config(
            candidate, "The historical raw BCD column concatenates decimal byte values and is not consistently equivalent to ebusd BCD/PIN; determine the type and byte order manually.")
    try:
        nns = sorted({int(n) for n in candidate.get("nn_values") or []})
    except (TypeError, ValueError):
        return _manual_config(candidate, "Invalid payload-length evidence; run the analysis again.")
    if not nns:
        return _manual_config(
            candidate, "Payload lengths are unavailable for this saved candidate; run the analysis again before drafting CSV.")
    unit = measurement.get("unit") or candidate.get("unit") or ""
    fields = None
    typ = ""
    divider = ""
    if col in ("uch", "uch_signed"):
        if not all(n >= 1 for n in nns):
            return _manual_config(candidate, "The payload is too short for a one-byte value.")
        typ = "SCH" if col == "uch_signed" else "UCH"
        fields = [["", "s", typ, "", unit, ""]]
    elif col in ("uin_le", "uin_le_div10", "sin_le", "sin_le_div10"):
        if not all(n >= 3 for n in nns):
            return _manual_config(candidate, "The payload is too short for IGN:1 plus a two-byte value.")
        typ = "SIN" if col.startswith("sin_") else "UIN"
        divider = "10" if col.endswith("_div10") else ""
        fields = [["", "s", "IGN:1", "", "", ""],
                  ["", "s", typ, divider, unit, ""]]
    elif col in ("uin3_le", "uin3_le_div10"):
        if not all(n >= 4 for n in nns):
            return _manual_config(candidate, "The payload is too short for IGN:1 plus a three-byte value.")
        typ = "U3N"
        divider = "10" if col.endswith("_div10") else ""
        fields = [["", "s", "IGN:1", "", "", ""],
                  ["", "s", typ, divider, unit, ""]]
    if fields is None:
        return _manual_config(
            candidate, "This decoding column has no safe automatic CSV mapping; determine the byte layout manually.")
    source_name = (candidate.get("field") or candidate.get("csv_id")
                   or measurement.get("label") or "hunt_" + reg)
    name = _slug(source_name) or ("hunt_" + reg)
    circuit = str(candidate.get("csv_id") or "").split(".", 1)[0]
    if not re.match(r"^[a-z0-9_]+$", circuit):
        circuit = "boiler"
    known = reg in csvconfig.CFG_NAME or reg in csvconfig.CFG_FMT or reg in csvconfig.CFG_FIELDS
    leading = ["r", circuit, name, "HUNT DRAFT - validate before use",
               "", "3c", "2000", reg]
    all_cells = leading + [cell for block in fields for cell in block]
    warning = ("Draft only: validate record type, circuit, read command, byte offset, data type, "
               "divider and unit on the boiler before adding it to the CSV. No file is changed automatically.")
    if known:
        warning += " This register already has a CSV definition; do not create a duplicate ID."
    value_field = fields[-1]
    return {
        "status": "alternative" if known else "draft",
        "summary": _config_summary(value_field[2], value_field[3], value_field[4]),
        "csv_line": _csv_cells(all_cells), "csv_field": "", "warning": warning,
        "sample_reply": candidate.get("sample_reply", ""),
        "confidence": "Draft hypothesis - human validation required",
    }


def _configuration_for(candidate, measurement):
    col = str(candidate.get("col") or "")
    reg = str(candidate.get("register") or "")
    if col.startswith("field:"):
        try:
            index = int(col.split(":", 1)[1])
        except (ValueError, IndexError):
            return _manual_config(candidate, "Invalid CSV field index.")
        fields = csvconfig.CFG_FIELDS.get(reg) or []
        if 0 <= index < len(fields):
            return _existing_config(candidate, fields[index], index)
        return _manual_config(candidate, "The referenced CSV field no longer exists; reload the configuration and analyze again.")
    if col == "dec":
        field = csvconfig.CFG_FMT.get(reg)
        if field:
            return _existing_config(candidate, field)
        return _manual_config(candidate, "No positional CSV definition exists for this register.")
    return _draft_config(candidate, measurement)


def _enrich_candidate(candidate):
    measurement = _measurement_hypothesis(candidate)
    configuration = _configuration_for(candidate, measurement)
    reg = str(candidate.get("register") or "")
    status = str(candidate.get("status") or "candidate")
    candidate["identification"] = {
        "register": reg,
        "csv_id": candidate.get("csv_id", ""),
        "channel": str(candidate.get("col") or "") + (
            " · " + str(candidate.get("field")) if candidate.get("field") else ""),
        "documented": bool(reg in csvconfig.CFG_NAME or reg in csvconfig.CFG_FMT
                           or reg in csvconfig.CFG_FIELDS),
        "confidence": ("Human-confirmed candidate" if status == "confirmed"
                       else "Rejected candidate" if status == "rejected"
                       else "Heuristic candidate - validation required"),
        "measurement": measurement,
        "configuration": configuration,
    }
    return candidate


def _analysis_params(q):
    return {
        "before": _int_param(q, "before", 60, 1, 86400),
        "after": _int_param(q, "after", 120, 1, 86400),
        "obs_window": _int_param(q, "obs_window", 120, 0, 86400),
        "scope": str(q.get("scope") or "all").strip(),
        "limit": _int_param(q, "limit", 50, 1, 200),
        "min_score": _float_param(q, "min_score", 20, 0, 100),
    }


def _analysis_window(events, observations, params):
    starts, ends = [], []
    for event in events:
        moment = _parse_timestamp(event["timestamp"])
        if moment:
            starts.append(moment - timedelta(seconds=params["before"]))
            ends.append(moment + timedelta(seconds=params["after"]))
    for observation in observations:
        moment = _parse_timestamp(observation["timestamp"])
        if moment:
            starts.append(moment - timedelta(seconds=params["obs_window"]))
            ends.append(moment + timedelta(seconds=params["obs_window"]))
    if not starts:
        raise ValueError("Add at least one event or observation before analysis.")
    return (min(starts).strftime("%Y-%m-%d %H:%M:%S"),
            max(ends).strftime("%Y-%m-%d %H:%M:%S"))


def _scope_registers(con, scope):
    if scope not in ("all", "hunt", "csv"):
        raise ValueError("Invalid analysis scope.")
    if scope == "all":
        return None
    if scope == "csv":
        return sorted(set(csvconfig.CFG_NAME) | set(csvconfig.CFG_FMT)
                      | set(csvconfig.CFG_FIELDS))
    return [r[0] for r in con.execute("SELECT register FROM hunt ORDER BY register")]


def analyze(q):
    session_id = _session_id(q)
    params = _analysis_params(q)
    ensure_schema()
    con = _connect()
    try:
        _session(con, session_id)
        events = [dict(r) for r in con.execute(
            "SELECT * FROM hunt_events WHERE session_id=? ORDER BY timestamp,id",
            (session_id,))]
        observations = [dict(r) for r in con.execute(
            "SELECT * FROM hunt_observations WHERE session_id=? ORDER BY timestamp,id",
            (session_id,))]
        start, end = _analysis_window(events, observations, params)
        registers = _scope_registers(con, params["scope"])
        rows = _fetch_rows(con, start, end, registers)
        channels = _build_channels(rows)
        scored = []
        for channel in channels.values():
            result = _score_channel(channel, events, observations, params["before"],
                                    params["after"], params["obs_window"])
            if result and result["score"] >= params["min_score"]:
                scored.append(result)
        scored.sort(key=lambda c: (-c["score"], c["register"], c["col"]))
        best_by_register = {}
        alternatives = {}
        for candidate in scored:
            reg = candidate["register"]
            alternatives.setdefault(reg, []).append({
                "col": candidate["col"], "field": candidate["field"],
                "score": candidate["score"],
            })
            if reg not in best_by_register:
                best_by_register[reg] = candidate
        selected = list(best_by_register.values())[:params["limit"]]
        for candidate in selected:
            candidate["alternatives"] = alternatives[candidate["register"]][:4]
            candidate["analysis"] = {**params, "start": start, "end": end}
        con.execute("DELETE FROM hunt_candidates WHERE session_id=? AND status='candidate'",
                    (session_id,))
        for candidate in selected:
            con.execute(
                """INSERT INTO hunt_candidates
                   (session_id,register,col,score,status,payload,updated)
                   VALUES (?,?,?,?,'candidate',?,?)
                   ON CONFLICT(session_id,register,col) DO UPDATE SET
                   score=excluded.score,payload=excluded.payload,updated=excluded.updated""",
                (session_id, candidate["register"], candidate["col"],
                 candidate["score"], json.dumps(candidate, ensure_ascii=False), _now()))
        con.commit()
        candidates = [_candidate(r) for r in con.execute(
            "SELECT * FROM hunt_candidates WHERE session_id=?"
            " ORDER BY score DESC,register,col LIMIT 200", (session_id,))]
        warnings = [
            "Heuristic temporal correlation: testing many registers increases false positives; validate every candidate on the boiler.",
            "Measurement labels and draft CSV configurations are hypotheses only; copying a draft never modifies the CSV file.",
        ]
        if not events:
            warnings.append("No timed event: ranking uses manual observations only.")
        if any(_float_or_none(o["value"]) is None for o in observations):
            warnings.append("Text observations are matched only against decoded enum labels.")
        if not rows:
            warnings.append("No usable measurement in this window; start a dump and add events while it runs.")
        return {
            "ok": True, "candidates": candidates, "params": params,
            "window": {"start": start, "end": end},
            "row_count": len(rows), "channel_count": len(channels),
            "register_count": len(best_by_register),
            "event_count": len(events), "observation_count": len(observations),
            "warnings": warnings,
        }
    finally:
        con.close()


def series(q):
    session_id = _session_id(q)
    reg = str(q.get("reg") or "").strip().lower()
    col = str(q.get("col") or "").strip()
    if not RX_REG.match(reg) or not RX_COL.match(col):
        raise ValueError("Invalid register or decoding column.")
    params = _analysis_params(q)
    ensure_schema()
    con = _connect()
    try:
        _session(con, session_id)
        events = [dict(r) for r in con.execute(
            "SELECT * FROM hunt_events WHERE session_id=? ORDER BY timestamp,id",
            (session_id,))]
        observations = [dict(r) for r in con.execute(
            "SELECT * FROM hunt_observations WHERE session_id=? ORDER BY timestamp,id",
            (session_id,))]
        start, end = _analysis_window(events, observations, params)
        rows = _fetch_rows(con, start, end, [reg])
        channel = _build_channels(rows).get((reg, col))
        if not channel:
            return {"register": reg, "col": col, "points": [],
                    "events": events, "observations": observations}
        points = [{"ts": p["ts"], "y": p["y"], "label": p["label"]}
                  for p in channel["points"]]
        return {"register": reg, "col": col, "csv_id": channel["csv_id"],
                "unit": channel["unit"], "field": channel["field"],
                "points": points, "events": events, "observations": observations,
                "window": {"start": start, "end": end}}
    finally:
        con.close()


def handle(view, q):
    """Dispatches ha_* views and turns expected failures into JSON errors."""
    try:
        if view == "ha_sessions":
            return list_sessions()
        if view == "ha_session_new":
            return new_session(q)
        if view == "ha_session":
            return get_session(q)
        if view == "ha_event_add":
            return add_event(q)
        if view == "ha_event_delete":
            return delete_event(q)
        if view == "ha_observation_add":
            return add_observation(q)
        if view == "ha_observation_delete":
            return delete_observation(q)
        if view == "ha_candidate_status":
            return set_candidate_status(q)
        if view == "ha_dump_start":
            return start_dump(q)
        if view == "ha_dump_date_manual":
            return add_manual_dump_date(q)
        if view == "ha_dump_stop":
            return stop_dump(q)
        if view == "ha_dump_status":
            return dump_status(q)
        if view == "ha_dump_log":
            return dump_log(q)
        if view == "ha_analyze":
            return analyze(q)
        if view == "ha_series":
            return series(q)
        raise ValueError("Unknown advanced hunt view.")
    except (ValueError, OSError, sqlite3.Error, subprocess.SubprocessError) as exc:
        log(f"ADVANCED HUNT {view}: {exc}")
        return {"error": str(exc)}
