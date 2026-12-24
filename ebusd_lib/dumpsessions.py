# -*- coding: utf-8 -*-
"""Dump session/cycle tracking, inactivity reconciliation and viewer queries.

One `dump_sessions` row is created per connected script launch or unitary viewer
action (direct get or one Hunt round). Each cycle gets its own `dump_cycles` row
linked to that session. New measurements can reference both IDs; legacy and
untracked readings stay NULL.
"""
import math
import re
import sqlite3
from datetime import datetime, timedelta

from . import config
from .paths import DB


SCHEMA = (
    """CREATE TABLE IF NOT EXISTS dump_sessions (
       id TEXT PRIMARY KEY,
       dump_type TEXT NOT NULL,
       options TEXT NOT NULL DEFAULT '',
       source TEXT NOT NULL DEFAULT 'script',
       hunt_run_id INTEGER,
       started TEXT NOT NULL,
       ended TEXT,
       status TEXT NOT NULL DEFAULT 'running',
       registers_planned INTEGER NOT NULL DEFAULT 0,
       registers_read INTEGER NOT NULL DEFAULT 0,
       errors INTEGER NOT NULL DEFAULT 0,
       cycles INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS dump_cycles (
       id INTEGER PRIMARY KEY AUTOINCREMENT,
       session_id TEXT NOT NULL REFERENCES dump_sessions(id) ON DELETE CASCADE,
       cycle_number INTEGER NOT NULL,
       started TEXT NOT NULL,
       ended TEXT,
       status TEXT NOT NULL DEFAULT 'running',
       registers_planned INTEGER NOT NULL DEFAULT 0,
       registers_read INTEGER NOT NULL DEFAULT 0,
       errors INTEGER NOT NULL DEFAULT 0,
       UNIQUE(session_id, cycle_number))""",
)

INDEXES = (
    """CREATE INDEX IF NOT EXISTS idx_mes_dump_session
       ON mesures(dump_session_id)""",
    """CREATE INDEX IF NOT EXISTS idx_mes_dump_cycle
       ON mesures(dump_cycle_id)""",
)

STATUSES = {"running", "done", "stopped", "error"}
SOURCES = {"script", "advanced-hunt", "viewer"}
RX_TYPE = re.compile(r"^[a-z][a-z0-9_+:-]{0,39}$")


def _connect():
    con = sqlite3.connect(DB, timeout=15)
    con.row_factory = sqlite3.Row
    return con


def _as_datetime(value):
    if isinstance(value, datetime):
        return value
    text = str(value).strip().replace("T", " ")
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S.%f")
    except ValueError:
        return datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S")


def _ts(value):
    return _as_datetime(value).strftime("%Y-%m-%d %H:%M:%S")


def _now():
    return datetime.now()


def new_session_id(started=None):
    """Launch timestamp as ID; microseconds avoid same-second collisions."""
    return _as_datetime(started or _now()).strftime("%Y%m%d-%H%M%S-%f")


def ensure_schema(con=None):
    """Creates/migrates tracking objects, preserving every existing measure."""
    own = con is None
    if own:
        con = _connect()
    try:
        for statement in SCHEMA:
            con.execute(statement)
        columns = {row[1] for row in con.execute("PRAGMA table_info(mesures)")}
        if columns:
            additions = (
                ("dump_session_id", "TEXT REFERENCES dump_sessions(id)"),
                ("dump_cycle_id", "INTEGER REFERENCES dump_cycles(id)"),
            )
            for name, declaration in additions:
                if name in columns:
                    continue
                try:
                    con.execute(f"ALTER TABLE mesures ADD COLUMN {name} {declaration}")
                except sqlite3.Error as exc:
                    # Another viewer/dump may win the migration race.
                    if "duplicate column name" not in str(exc).lower():
                        raise
            for statement in INDEXES:
                con.execute(statement)
        con.commit()
    finally:
        if own:
            con.close()


def start_session(con, dump_type, started, registers_planned, source="script",
                  options="", hunt_run_id=None, session_id=None):
    """Starts the main session and optionally links an advanced-hunt run."""
    if not RX_TYPE.match(dump_type or ""):
        raise ValueError("Invalid dump type.")
    if source not in SOURCES:
        raise ValueError("Invalid dump source.")
    ensure_schema(con)
    sid = session_id or new_session_id(started)
    started_ts = _ts(started)
    con.execute(
        """INSERT INTO dump_sessions
           (id,dump_type,options,source,hunt_run_id,started,status,registers_planned)
           VALUES (?,?,?,?,?,?,'running',?)""",
        (sid, dump_type, options or "", source, hunt_run_id,
         started_ts, int(registers_planned)))
    if hunt_run_id is not None:
        con.execute(
            """UPDATE hunt_runs
               SET dump_session_id=?,dump_date=?,date_source='script'
               WHERE id=?""",
            (sid, started_ts, int(hunt_run_id)))
    con.commit()
    return sid


def start_cycle(con, session_id, cycle_number, started, registers_planned):
    """Adds one cycle linked to its main session and returns the cycle ID."""
    ensure_schema(con)
    cur = con.execute(
        """INSERT INTO dump_cycles
           (session_id,cycle_number,started,status,registers_planned)
           VALUES (?,?,?, 'running',?)""",
        (session_id, int(cycle_number), _ts(started), int(registers_planned)))
    con.commit()
    return cur.lastrowid


def _session_totals(con, session_id):
    con.execute(
        """UPDATE dump_sessions SET
           cycles=(SELECT COUNT(*) FROM dump_cycles WHERE session_id=?),
           registers_read=(SELECT COALESCE(SUM(registers_read),0)
                           FROM dump_cycles WHERE session_id=?),
           errors=(SELECT COALESCE(SUM(errors),0)
                   FROM dump_cycles WHERE session_id=?)
           WHERE id=?""",
        (session_id, session_id, session_id, session_id))


def finish_cycle(con, cycle_id, ended, status, registers_read, errors):
    """Closes a cycle and refreshes the aggregate totals of its session."""
    if status not in STATUSES - {"running"}:
        raise ValueError("Invalid cycle status.")
    row = con.execute("SELECT session_id FROM dump_cycles WHERE id=?",
                      (cycle_id,)).fetchone()
    if not row:
        raise ValueError("Dump cycle not found.")
    session_id = row[0]
    con.execute(
        """UPDATE dump_cycles
           SET ended=?,status=?,registers_read=?,errors=? WHERE id=?""",
        (_ts(ended), status, int(registers_read), int(errors), int(cycle_id)))
    _session_totals(con, session_id)
    con.commit()


def _finish_linked_run(con, session_id, ended, status):
    """Closes a compatible advanced-hunt run without requiring its schema."""
    table = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='hunt_runs'").fetchone()
    if not table:
        return
    columns = {row[1] for row in con.execute("PRAGMA table_info(hunt_runs)")}
    if not {"dump_session_id", "status", "ended"}.issubset(columns):
        return
    con.execute(
        """UPDATE hunt_runs SET status=?,ended=?
           WHERE dump_session_id=? AND status IN ('starting','running')""",
        (status, ended, session_id))


def finish_session(con, session_id, ended, status):
    """Closes the session, any orphaned running cycle and its linked Hunt run."""
    if status not in STATUSES - {"running"}:
        raise ValueError("Invalid session status.")
    ended_ts = _ts(ended)
    con.execute(
        """UPDATE dump_cycles SET ended=?,status=?
           WHERE session_id=? AND status='running'""",
        (ended_ts, status, session_id))
    _session_totals(con, session_id)
    con.execute("UPDATE dump_sessions SET ended=?,status=? WHERE id=?",
                (ended_ts, status, session_id))
    _finish_linked_run(con, session_id, ended_ts, status)
    con.commit()


def expire_stale_sessions(con=None, now=None, timeout_hours=None):
    """Marks inactive running sessions/cycles stopped; returns expired IDs.

    Activity is the latest session/cycle timestamp or linked measurement. The
    recorded end is last activity plus the timeout, not the detection time.
    A zero timeout disables reconciliation. Measurements are never modified.
    """
    own = con is None
    if own:
        con = _connect()
    try:
        hours = config.SESSION_TIMEOUT_HOURS if timeout_hours is None else timeout_hours
        try:
            hours = float(hours)
        except (TypeError, ValueError):
            raise ValueError("Invalid dump session timeout.")
        if not math.isfinite(hours) or hours < 0:
            raise ValueError("Invalid dump session timeout.")
        if hours == 0:
            return []
        ensure_schema(con)
        current = _as_datetime(now) if now is not None else _now()
        delay = timedelta(hours=hours)
        cutoff = current - delay
        candidates = con.execute(
            "SELECT id,started FROM dump_sessions WHERE status='running'").fetchall()
        expired = []
        for candidate in candidates:
            session_id = candidate["id"] if isinstance(candidate, sqlite3.Row) else candidate[0]
            started = candidate["started"] if isinstance(candidate, sqlite3.Row) else candidate[1]
            activity = con.execute(
                """SELECT MAX(activity) FROM (
                      SELECT started AS activity FROM dump_sessions WHERE id=?
                      UNION ALL SELECT started FROM dump_cycles WHERE session_id=?
                      UNION ALL SELECT ended FROM dump_cycles
                                WHERE session_id=? AND ended IS NOT NULL
                      UNION ALL SELECT timestamp FROM mesures
                                WHERE dump_session_id=? AND timestamp IS NOT NULL
                   )""",
                (session_id, session_id, session_id, session_id)).fetchone()
            raw_last = activity[0] if activity else None
            try:
                last_activity = _as_datetime(raw_last or started)
            except (TypeError, ValueError):
                continue
            if last_activity > cutoff:
                continue
            ended_ts = _ts(last_activity + delay)
            cur = con.execute(
                """UPDATE dump_sessions SET ended=?,status='stopped'
                   WHERE id=? AND status='running'""",
                (ended_ts, session_id))
            if not cur.rowcount:
                continue
            con.execute(
                """UPDATE dump_cycles SET ended=?,status='stopped'
                   WHERE session_id=? AND status='running'""",
                (ended_ts, session_id))
            session_columns = {row[1] for row in con.execute(
                "PRAGMA table_info(dump_sessions)")}
            if {"cycles", "registers_read", "errors"}.issubset(session_columns):
                _session_totals(con, session_id)
            _finish_linked_run(con, session_id, ended_ts, "stopped")
            expired.append(session_id)
        con.commit()
        return expired
    except Exception:
        con.rollback()
        raise
    finally:
        if own:
            con.close()


def list_sessions(limit=200):
    """Latest main sessions with actual cycle and measurement counts."""
    limit = min(max(int(limit), 1), 500)
    con = _connect()
    try:
        expire_stale_sessions(con)
        rows = con.execute(
            """SELECT s.*,
               (SELECT COUNT(*) FROM dump_cycles c
                WHERE c.session_id=s.id) n_cycles,
               (SELECT COUNT(*) FROM mesures m
                WHERE m.dump_session_id=s.id) n_measures
               FROM dump_sessions s
               ORDER BY s.started DESC,s.id DESC LIMIT ?""",
            (limit,)).fetchall()
        return {"sessions": [dict(r) for r in rows]}
    finally:
        con.close()


def get_session(session_id):
    """One main session and all its cycles, oldest cycle first."""
    session_id = str(session_id or "").strip()
    if not session_id or len(session_id) > 80:
        raise ValueError("Invalid dump session ID.")
    con = _connect()
    try:
        expire_stale_sessions(con)
        row = con.execute("SELECT * FROM dump_sessions WHERE id=?",
                          (session_id,)).fetchone()
        if not row:
            return {"error": "Dump session not found."}
        cycles = con.execute(
            """SELECT c.*,
               (SELECT COUNT(*) FROM mesures m
                WHERE m.dump_cycle_id=c.id) n_measures
               FROM dump_cycles c WHERE c.session_id=?
               ORDER BY c.cycle_number,c.id""",
            (session_id,)).fetchall()
        return {"session": dict(row), "cycles": [dict(r) for r in cycles]}
    finally:
        con.close()
