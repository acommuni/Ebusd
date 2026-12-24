# -*- coding: utf-8 -*-
"""Unitary viewer reads tracked as one dump session and one cycle.

A basic-Hunt round uses hunt_poll/hunt_once. A direct register Query uses get.
Each unit has one cycle; its recorded measurements reference both IDs. Live
reads with record=0 and raw hex commands deliberately remain untracked.
"""
import sqlite3
from datetime import datetime

from . import config, csvconfig, dbstore, decodeprefs, dumpsessions, ebusd
from .decoding import decode_dump, decode_telegram, num_from_reply, val_from_reply
from .paths import DB


UNIT_TYPES = {"get", "hunt_poll", "hunt_once"}


def read_values(reg, resp):
    """Main CSV value for a live/read response, without writing history."""
    cfg = csvconfig.CFG_FMT.get(reg)
    ignore_first = decodeprefs.ignore_first_byte(reg)
    return {
        "value": val_from_reply(reg, resp),
        "num": num_from_reply(reg, resp),
        "configured": cfg is not None,
        "text": bool(cfg and cfg.get("col") == "dec"),
        "generic": decode_dump(resp, ignore_first=ignore_first),
        "ignore_first": ignore_first,
    }


def _result(reg, resp, inserted):
    values = read_values(reg, resp)
    fields = []
    if not resp.startswith("ERR"):
        fields = [{"name": f["name"], "typ": f["typ"],
                   "div": f["div"], "unit": f["unit"], "value": f["value"]}
                  for f in decode_telegram(resp, csvconfig.CFG_FIELDS.get(reg, []), reg=reg)]
    return {"reg": reg, "resp": resp, "inserted": inserted,
            **values, "fields": fields}


def read_untracked(reg):
    """Live display only: no measurement and no dump session."""
    return _result(reg, ebusd.read_reg(reg), False)


def start_unit(dump_type, planned, options=""):
    """Starts one viewer session and its single cycle."""
    if dump_type not in UNIT_TYPES:
        raise ValueError("Invalid unit read type.")
    planned = int(planned)
    if not 1 <= planned <= 500:
        raise ValueError("A unit read must contain between 1 and 500 registers.")
    con = sqlite3.connect(DB, timeout=15)
    try:
        started = datetime.now()
        session_id = dumpsessions.start_session(
            con, dump_type, started, planned, source="viewer", options=options)
        try:
            cycle_id = dumpsessions.start_cycle(con, session_id, 1, started, planned)
        except Exception:
            # Do not leave an orphan running session if cycle creation fails.
            try:
                dumpsessions.finish_session(con, session_id, datetime.now(), "error")
            except (sqlite3.Error, ValueError):
                pass
            raise
        return {"dump_session_id": session_id, "dump_cycle_id": cycle_id}
    finally:
        con.close()


def _unit_row(con, session_id, cycle_id, closing=False):
    row = con.execute(
        """SELECT s.dump_type,s.source,s.status session_status,
                  c.status cycle_status,c.registers_planned
           FROM dump_cycles c
           JOIN dump_sessions s ON s.id=c.session_id
           WHERE s.id=? AND c.id=? AND c.cycle_number=1""",
        (session_id, cycle_id)).fetchone()
    if (not row or row["source"] != "viewer"
            or row["dump_type"] not in UNIT_TYPES):
        raise ValueError("Unit read session not found.")
    if closing:
        # A retry must be able to finish the session after a partial close.
        if (row["session_status"] not in {"running", "done", "error"}
                or row["cycle_status"] not in {"running", "done", "error"}):
            raise ValueError("Unit read session cannot be closed.")
    elif row["session_status"] != "running" or row["cycle_status"] != "running":
        raise ValueError("Running unit read session not found.")
    return row


def read_linked(reg, session_id, cycle_id):
    """Reads one register into an existing running unit session/cycle."""
    reg = str(reg or "").strip().lower()
    if not config.RX_ID.match(reg):
        raise ValueError("Invalid register.")
    session_id = str(session_id or "").strip()
    try:
        cycle_id = int(cycle_id)
    except (TypeError, ValueError):
        raise ValueError("Invalid unit read cycle.")
    con = sqlite3.connect(DB, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        row = _unit_row(con, session_id, cycle_id)
        already = con.execute(
            "SELECT COUNT(*) FROM mesures WHERE dump_cycle_id=?",
            (cycle_id,)).fetchone()[0]
        if already >= row["registers_planned"]:
            raise ValueError("Unit read session already contains all planned measurements.")
        resp = ebusd.read_reg(reg)
        inserted = False
        if not resp.startswith("ERR"):
            inserted = dbstore.insert_measure(
                reg, resp, session_id=session_id, cycle_id=cycle_id, con=con)
        return {**_result(reg, resp, inserted),
                "dump_session_id": session_id, "dump_cycle_id": cycle_id}
    finally:
        con.close()


def finish_unit(session_id, cycle_id):
    """Closes a unit from actual linked measures.

    A retry is allowed after a partial cycle/session close.
    """
    session_id = str(session_id or "").strip()
    try:
        cycle_id = int(cycle_id)
    except (TypeError, ValueError):
        raise ValueError("Invalid unit read cycle.")
    con = sqlite3.connect(DB, timeout=15)
    con.row_factory = sqlite3.Row
    try:
        row = _unit_row(con, session_id, cycle_id, closing=True)
        planned = int(row["registers_planned"])
        read_count = con.execute(
            "SELECT COUNT(*) FROM mesures WHERE dump_cycle_id=?",
            (cycle_id,)).fetchone()[0]
        read_count = min(read_count, planned)
        errors = max(planned - read_count, 0)
        status = "done" if read_count else "error"
        ended = datetime.now()
        dumpsessions.finish_cycle(
            con, cycle_id, ended, status, read_count, errors)
        dumpsessions.finish_session(con, session_id, ended, status)
        return {"dump_session_id": session_id, "dump_cycle_id": cycle_id,
                "status": status, "registers_read": read_count, "errors": errors}
    finally:
        con.close()


def read_get(reg):
    """Direct register Query: one get session, one cycle, one possible measure."""
    unit = start_unit("get", 1, "register-" + str(reg).strip().lower())
    try:
        result = read_linked(reg, unit["dump_session_id"], unit["dump_cycle_id"])
    finally:
        summary = finish_unit(unit["dump_session_id"], unit["dump_cycle_id"])
    return {**result, **summary}
