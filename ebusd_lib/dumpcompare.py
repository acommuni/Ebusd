"""Read-only comparison of values linked to recorded dump cycles.

Table mode produces one dynamic column per selected cycle, whatever the parent
dump type. Relations mode evaluates explicit `=`/`<>` pairs on raw replies per register.
Values are rebuilt from raw replies with the current CSV definitions,
then the last reading of each register/decoding channel is compared. Multiple
readings inside one cycle and missing readings are reported explicitly.
Comparison reads use read-only SQLite; inactivity status reconciliation is
delegated to dumpsessions first. No measurement value is changed and no ebusd
connection is opened. Legacy session-only selections remain supported.
"""

import fnmatch
import json
import math
import re
import sqlite3
from pathlib import Path

from . import csvconfig, dumpsessions
from .decoding import (decode_dump, decode_telegram, num_from_reply,
                      val_from_reply)
from .logutil import log
from .paths import DB


VALUE_COLS = (
    "uch", "uch_signed", "bcd", "uin_le", "uin_le_div10", "sin_le",
    "sin_le_div10", "uin_be", "uin_be_div10", "uin3_le", "uin3_le_div10",
)
MAX_ROWS = 300000
MAX_DUMPS = 8
RX_REG = re.compile(r"^(?:[0-9a-f]{2}|[0-9a-f]{4})$")
RX_COL = re.compile(r"^(?:dec|reply|[a-z][a-z0-9_]*|field:[0-9]+)$")
RX_SESSION = re.compile(r"^\d{8}-\d{6}-\d{6}$")
RX_CYCLE = re.compile(r"^(\d{8}-\d{6}-\d{6}):(\d+)$")
RX_REG_FILTER = re.compile(r"^[0-9a-f*? ,]*$")
VALID_MEASURE = """(erreur IS NULL OR erreur='')
   AND reply IS NOT NULL AND reply<>'' AND reply NOT LIKE 'ERR%'"""


def _connect():
    """Opens SQLite in read-only mode; comparison reads cannot write."""
    uri = Path(DB).resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=15)
    con.row_factory = sqlite3.Row
    return con


def _int_param(q, key, default, minimum, maximum):
    try:
        value = int(q.get(key, default))
    except (TypeError, ValueError):
        raise ValueError(key + " must be an integer.")
    if not minimum <= value <= maximum:
        raise ValueError(f"{key} must be between {minimum} and {maximum}.")
    return value


def _float_or_none(value):
    if value in (None, ""):
        return None
    try:
        number = float(str(value).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _fmt_number(value):
    return f"{value:.6g}"


def _columns(con, table):
    return {row[1] for row in con.execute(f"PRAGMA table_info({table})")}


def _has_tracking(con):
    session_columns = {"id", "dump_type", "source", "started", "ended", "status"}
    measure_columns = {"register", "timestamp", "dump_session_id", "reply", "erreur"}
    return (session_columns.issubset(_columns(con, "dump_sessions"))
            and measure_columns.issubset(_columns(con, "mesures")))


def _session_select():
    return """SELECT s.*,
       (SELECT COUNT(*) FROM mesures m
        WHERE m.dump_session_id=s.id AND """ + VALID_MEASURE + """) n_measures,
       (SELECT COUNT(*) FROM mesures m
        WHERE m.dump_session_id=s.id) n_linked
       FROM dump_sessions s"""


def _cycle_schema(con):
    tables = {row[0] for row in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    required = {"id", "session_id", "cycle_number", "started", "ended", "status"}
    return ("dump_cycles" in tables
            and required.issubset(_columns(con, "dump_cycles"))
            and "dump_cycle_id" in _columns(con, "mesures"))


def _public_cycle(cycle):
    public = {key: value for key, value in cycle.items() if not key.startswith("_")}
    # Virtual cycles copy their session status into `status`. Tracked cycles
    # own their status: a running parent session must not flag earlier cycles.
    statuses = {cycle.get("status")}
    issues = []
    for status in ("running", "error", "stopped"):
        if status in statuses:
            issues.append(status)
            break
    planned = cycle.get("registers_planned")
    read = cycle.get("registers_read")
    if planned is not None and read is not None and int(read) < int(planned):
        issues.append("partial")
    if not cycle.get("n_measures"):
        issues.append("empty")
    public["issues"] = issues
    public["incomplete"] = bool(issues)
    return public


def _virtual_cycle(session, measure_cycle=False):
    return {
        "key": session["id"] + ":1", "cycle_id": None,
        "session_id": session["id"], "cycle_number": 1,
        "started": session["started"], "ended": session["ended"],
        "status": session["status"], "dump_type": session["dump_type"],
        "source": session["source"], "n_measures": session["n_measures"],
        "n_linked": session.get("n_linked", session["n_measures"]),
        "registers_planned": session.get("registers_planned"),
        "registers_read": session.get("registers_read"),
        "errors": session.get("errors"),
        "session_started": session["started"], "session_ended": session["ended"],
        "session_status": session["status"], "_measure_cycle": measure_cycle,
        "_allow_unlinked": True,
    }


def _available_cycles(con, sessions):
    """Builds every selectable cycle, including empty, running and legacy ones."""
    if not sessions:
        return []
    measure_cycle = _cycle_schema(con)
    if not measure_cycle:
        return [_virtual_cycle(session) for session in sessions]
    by_id = {session["id"]: session for session in sessions}
    placeholders = ",".join("?" for _ in by_id)
    rows = con.execute(
        """SELECT c.*,c.id cycle_id,
                  (SELECT COUNT(*) FROM mesures m
                   WHERE m.dump_cycle_id=c.id AND """ + VALID_MEASURE + """) n_measures,
                  (SELECT COUNT(*) FROM mesures m
                   WHERE m.dump_cycle_id=c.id) n_linked
           FROM dump_cycles c
           WHERE c.session_id IN (""" + placeholders + """)
           ORDER BY c.started,c.session_id,c.cycle_number""",
        tuple(by_id)).fetchall()
    totals = {session_id: 0 for session_id in by_id}
    for row in rows:
        totals[row["session_id"]] += 1
    cycles = []
    for row in rows:
        cycle = dict(row)
        session = by_id[cycle["session_id"]]
        single = totals[cycle["session_id"]] == 1
        cycle.update({
            "key": f"{cycle['session_id']}:{cycle['cycle_number']}",
            "dump_type": session["dump_type"], "source": session["source"],
            "session_started": session["started"],
            "session_ended": session["ended"],
            "session_status": session["status"],
            "_measure_cycle": True, "_allow_unlinked": single,
        })
        if single:
            # A sole cycle can also own legacy rows whose cycle ID is NULL.
            cycle["n_measures"] = session["n_measures"]
            cycle["n_linked"] = session.get("n_linked", session["n_measures"])
        cycles.append(cycle)
    row_sessions = {row["session_id"] for row in rows}
    for session_id, session in by_id.items():
        if session_id not in row_sessions:
            cycles.append(_virtual_cycle(session, measure_cycle=True))
    return sorted(cycles, key=lambda cycle: (
        cycle["started"] or cycle["session_started"], cycle["session_id"],
        cycle["cycle_number"]))


def list_sessions(q):
    """Lists every dump type, with incomplete cycles flagged but selectable."""
    limit = _int_param(q, "limit", 500, 1, 500)
    dump_type = str(q.get("dump_type") or "").strip().lower()
    if dump_type and not dumpsessions.RX_TYPE.match(dump_type):
        raise ValueError("Invalid dump type filter.")
    dumpsessions.expire_stale_sessions()
    con = _connect()
    try:
        if not _has_tracking(con):
            return {
                "sessions": [], "cycles": [],
                "warning": "No dump tracking schema is available. Record new dumps or use reimport_sessions.py for older CSV logs.",
            }
        # Filter before LIMIT so older full dumps are not hidden by newer Hunt polls.
        where = " WHERE s.dump_type=?" if dump_type else ""
        params = (dump_type, limit) if dump_type else (limit,)
        rows = con.execute(
            _session_select() + where + " ORDER BY s.started DESC,s.id DESC LIMIT ?",
            params).fetchall()
        sessions = [dict(row) for row in rows]
        cycles = _available_cycles(con, sessions)
        by_session = {}
        for cycle in cycles:
            by_session.setdefault(cycle["session_id"], []).append(cycle)
        public_sessions = []
        for session in sessions:
            owned = by_session.get(session["id"], [])
            session["cycles"] = [_public_cycle(cycle) for cycle in owned]
            session["n_cycles"] = len(owned)
            session["incomplete"] = (session["status"] != "done"
                                     or not session["n_measures"]
                                     or any(c["incomplete"] for c in session["cycles"]))
            public_sessions.append(session)
        unassigned = sum(max(0, session["n_measures"] - sum(
            cycle["n_measures"] for cycle in by_session.get(session["id"], [])))
            for session in sessions)
        warning = ("All dump types are listed at cycle granularity; select 2 to 8 cycles. "
                   "Running and incomplete cycles are flagged but remain selectable; "
                   "older CSV logs must be reimported first.")
        if dump_type:
            warning += f" Type filter: {dump_type}."
        if unassigned:
            warning += (f" {unassigned} measurement(s) without an attributable cycle "
                        "are excluded from cycle values.")
        return {
            "sessions": public_sessions,
            "cycles": [_public_cycle(cycle) for cycle in cycles],
            "warning": warning,
        }
    finally:
        con.close()


def _session_ids(q):
    raw = str(q.get("session_ids") or q.get("dumps") or "")
    ids = []
    for item in raw.split(","):
        session_id = item.strip()
        if session_id and session_id not in ids:
            ids.append(session_id)
    if not 2 <= len(ids) <= MAX_DUMPS:
        raise ValueError(f"Select between 2 and {MAX_DUMPS} dumps.")
    if any(not RX_SESSION.match(session_id) for session_id in ids):
        raise ValueError("Invalid dump session ID.")
    return ids


def _selected_sessions(con, ids):
    placeholders = ",".join("?" for _ in ids)
    rows = con.execute(
        _session_select() + f" WHERE s.id IN ({placeholders})", ids).fetchall()
    by_id = {row["id"]: dict(row) for row in rows}
    missing = [session_id for session_id in ids if session_id not in by_id]
    if missing:
        raise ValueError("Unknown dump session(s): " + ", ".join(missing))
    return sorted((by_id[session_id] for session_id in ids),
                  key=lambda row: (row["started"], row["id"]))


def _cycle_ids(q):
    raw = str(q.get("cycle_ids") or q.get("cycles") or "")
    keys = []
    for item in raw.split(","):
        key = item.strip()
        if key and key not in keys:
            keys.append(key)
    if not 2 <= len(keys) <= MAX_DUMPS:
        raise ValueError(f"Select between 2 and {MAX_DUMPS} dump cycles.")
    if any(not RX_CYCLE.match(key) for key in keys):
        raise ValueError("Invalid dump cycle ID; expected session_ID:cycle_number.")
    return keys


def _selected_cycles(con, keys):
    parsed = [RX_CYCLE.match(key).groups() for key in keys]
    session_ids = list(dict.fromkeys(session_id for session_id, _number in parsed))
    placeholders = ",".join("?" for _ in session_ids)
    rows = con.execute(
        _session_select() + f" WHERE s.id IN ({placeholders})", session_ids).fetchall()
    sessions = [dict(row) for row in rows]
    by_id = {session["id"]: session for session in sessions}
    missing = [session_id for session_id in session_ids if session_id not in by_id]
    if missing:
        raise ValueError("Unknown dump session(s): " + ", ".join(missing))
    available = {cycle["key"]: cycle for cycle in _available_cycles(con, sessions)}
    missing_cycles = [key for key in keys if key not in available]
    if missing_cycles:
        raise ValueError("Unknown dump cycle(s): " + ", ".join(missing_cycles))
    return sorted((available[key] for key in keys), key=lambda cycle: (
        cycle["started"] or cycle["session_started"], cycle["session_id"],
        cycle["cycle_number"]))


def _scope_registers(con, scope):
    if scope not in ("all", "hunt", "csv"):
        raise ValueError("Invalid comparison scope.")
    if scope == "all":
        return None
    if scope == "csv":
        return sorted(set(csvconfig.CFG_NAME) | set(csvconfig.CFG_FMT)
                      | set(csvconfig.CFG_FIELDS))
    return [row[0] for row in con.execute("SELECT register FROM hunt ORDER BY register")]


def _register_patterns(q):
    text = str(q.get("reg") or "").strip().lower()
    if len(text) > 200 or not RX_REG_FILTER.match(text):
        raise ValueError("Invalid register filter; use hex IDs, commas and * wildcards.")
    return [item for item in re.split(r"[,\s]+", text) if item]


def _register_matches(reg, patterns):
    if not patterns:
        return True
    return any(fnmatch.fnmatchcase(reg, pattern) for pattern in patterns)


def _fetch_rows(con, selection, registers, budget):
    """Fetches one session or cycle within the remaining global row budget."""
    if isinstance(selection, dict) and "cycle_id" in selection:
        session_id = selection["session_id"]
        if selection["_measure_cycle"] and selection["cycle_id"] is not None:
            if selection["_allow_unlinked"]:
                base = (" FROM mesures WHERE dump_session_id=?"
                        " AND (dump_cycle_id=? OR dump_cycle_id IS NULL) AND " + VALID_MEASURE)
                base_params = [session_id, selection["cycle_id"]]
            else:
                base = " FROM mesures WHERE dump_cycle_id=? AND " + VALID_MEASURE
                base_params = [selection["cycle_id"]]
        elif selection["_measure_cycle"]:
            base = (" FROM mesures WHERE dump_session_id=? AND dump_cycle_id IS NULL AND "
                    + VALID_MEASURE)
            base_params = [session_id]
        else:
            base = " FROM mesures WHERE dump_session_id=? AND " + VALID_MEASURE
            base_params = [session_id]
    else:
        session_id = selection["id"] if isinstance(selection, dict) else selection
        base = " FROM mesures WHERE dump_session_id=? AND " + VALID_MEASURE
        base_params = [session_id]
    groups = [None] if registers is None else [
        registers[index:index + 400] for index in range(0, len(registers), 400)]
    if registers is not None and not registers:
        return []
    total = 0
    for group in groups:
        sql = "SELECT COUNT(*) n" + base
        params = list(base_params)
        if group is not None:
            sql += " AND register IN (" + ",".join("?" for _ in group) + ")"
            params.extend(group)
        total += con.execute(sql, params).fetchone()["n"]
    if total > budget:
        raise ValueError(
            f"Comparison exceeds {MAX_ROWS} measurements. Reduce the scope or select fewer cycles.")
    rows = []
    for group in groups:
        sql = ("SELECT rowid AS _rowid,register,timestamp,reply,csv_id,erreur" +
               base)
        params = list(base_params)
        if group is not None:
            sql += " AND register IN (" + ",".join("?" for _ in group) + ")"
            params.extend(group)
        sql += " ORDER BY timestamp,rowid"
        rows.extend(dict(row) for row in con.execute(sql, params))
    return rows


def _add_value(channels, row, dump_index, dump_count, col, value,
               numeric=None, numeric_allowed=True, unit="", field=""):
    if value in (None, ""):
        return
    display = str(value).strip()
    if not display:
        return
    number = (_float_or_none(numeric if numeric is not None else value)
              if numeric_allowed else None)
    value_key = ("number", number) if number is not None else (
        "text", " ".join(display.split()))
    reg = row["register"]
    key = (reg, col)
    channel = channels.setdefault(key, {
        "register": reg,
        "col": col,
        "csv_id": row.get("csv_id") or csvconfig.CFG_NAME.get(reg, ""),
        "unit": unit or "",
        "field": field or "",
        "cells": [None] * dump_count,
    })
    if not channel["csv_id"]:
        channel["csv_id"] = row.get("csv_id") or csvconfig.CFG_NAME.get(reg, "")
    if unit and not channel["unit"]:
        channel["unit"] = unit
    if field and not channel["field"]:
        channel["field"] = field
    cell = channel["cells"][dump_index]
    if cell is None:
        cell = {"reads": 0, "labels": {}, "last": None, "last_order": None}
        channel["cells"][dump_index] = cell
    cell["reads"] += 1
    cell["labels"].setdefault(value_key, display)
    order = (str(row.get("timestamp") or ""), int(row["_rowid"]))
    if cell["last_order"] is None or order >= cell["last_order"]:
        cell["last_order"] = order
        cell["last"] = {
            "value": display,
            "numeric": number,
            "timestamp": row.get("timestamp") or "",
            "reply": row.get("reply") or "",
            "key": value_key,
        }


def _row_channels(channels, row, dump_index, dump_count):
    reg = row["register"]
    reply = row.get("reply") or ""
    if not RX_REG.match(reg or "") or not reply or reply.startswith("ERR"):
        return
    _add_value(channels, row, dump_index, dump_count, "reply", reply,
               numeric_allowed=False)
    decoded = decode_dump(reply)
    cfg = csvconfig.CFG_FMT.get(reg) or {}
    for col in VALUE_COLS:
        _add_value(
            channels, row, dump_index, dump_count, col, decoded.get(col),
            unit=cfg.get("unit", "") if cfg.get("col") == col else "")
    main = num_from_reply(reg, reply)
    shown = val_from_reply(reg, reply)
    if main is not None or shown not in (None, ""):
        _add_value(
            channels, row, dump_index, dump_count, "dec",
            shown if shown not in (None, "") else main,
            numeric=main, numeric_allowed=main is not None,
            unit=cfg.get("unit", ""), field=cfg.get("name", "main"))
    fields = csvconfig.CFG_FIELDS.get(reg, [])
    if fields:
        for index, field in enumerate(decode_telegram(reply, fields, reg=reg)):
            name = field.get("name") or ""
            if (not name or name.startswith("_")
                    or str(field.get("typ") or "").startswith("IGN")):
                continue
            raw_num = field.get("raw_num")
            _add_value(
                channels, row, dump_index, dump_count, f"field:{index}",
                field.get("value"), numeric=raw_num,
                numeric_allowed=raw_num is not None,
                unit=field.get("unit", ""), field=name)


def _public_cell(cell):
    if cell is None:
        return None
    last = cell["last"]
    return {
        "value": last["value"],
        "numeric": last["numeric"],
        "timestamp": last["timestamp"],
        "reply": last["reply"],
        "reads": cell["reads"],
        "distinct": len(cell["labels"]),
        "values": list(cell["labels"].values())[:6],
    }


def _comparison_row(channel):
    cells = channel["cells"]
    present = [cell for cell in cells if cell is not None]
    if not present:
        return None
    last_keys = {cell["last"]["key"] for cell in present}
    changed = len(last_keys) > 1
    intra_dump = any(len(cell["labels"]) > 1 for cell in present)
    missing = len(cells) - len(present)
    comparable = len(present) >= 2
    if changed:
        status = "changed"
    elif intra_dump:
        status = "variable"
    elif not comparable:
        status = "single"
    elif missing:
        status = "partial"
    else:
        status = "stable"
    delta = ""
    if comparable:
        first_num = present[0]["last"]["numeric"]
        last_num = present[-1]["last"]["numeric"]
        if first_num is not None and last_num is not None:
            delta = _fmt_number(last_num - first_num)
    grouped = {}
    for dump_index, cell in enumerate(cells):
        if cell is None:
            continue
        last = cell["last"]
        group = grouped.setdefault(last["key"], {
            "value": last["value"], "count": 0, "dumps": [],
        })
        group["count"] += 1
        group["dumps"].append(dump_index)
    return {
        "register": channel["register"],
        "col": channel["col"],
        "csv_id": channel["csv_id"],
        "unit": channel["unit"],
        "field": channel["field"],
        "status": status,
        "changed": changed,
        "intra_dump": intra_dump,
        "missing": missing,
        "comparable": comparable,
        "delta": delta,
        "value_groups": list(grouped.values()),
        "cells": [_public_cell(cell) for cell in cells],
    }


def _automatic_rows(rows):
    """Keeps one preferred decoding per register, like the Registers view."""
    grouped = {}
    for row in rows:
        grouped.setdefault(row["register"], []).append(row)
    selected = []
    fallback = (
        "uin_le", "uch", "bcd", "sin_le", "uin_be", "uin3_le",
        "uch_signed", "uin_le_div10", "sin_le_div10", "uin_be_div10",
        "uin3_le_div10", "reply",
    )
    for reg, items in grouped.items():
        cfg = csvconfig.CFG_FMT.get(reg) or {}
        preferences = ["dec", cfg.get("col")] + list(fallback)
        chosen = None
        for col in preferences:
            if not col:
                continue
            chosen = next((item for item in items if item["col"] == col), None)
            if chosen is not None:
                break
        if chosen is not None:
            selected.append(chosen)
    return selected


def _relation_specs(q):
    raw = str(q.get("relations") or "").strip()
    if not raw:
        raise ValueError("Add at least one pairwise relation.")
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        raise ValueError("Invalid relations JSON.")
    if not isinstance(data, list) or not 1 <= len(data) <= 32:
        raise ValueError("Select between 1 and 32 pairwise relations.")
    relations = []
    seen = set()
    for item in data:
        if not isinstance(item, dict):
            raise ValueError("Each relation must be an object.")
        left = str(item.get("left") or "")
        right = str(item.get("right") or "")
        op = str(item.get("op") or "")
        if op not in ("=", "<>"):
            raise ValueError("Relation operator must be = or <>.")
        if not RX_CYCLE.match(left) or not RX_CYCLE.match(right) or left == right:
            raise ValueError("Each relation needs two different valid cycles.")
        key = (left, op, right)
        if key not in seen:
            seen.add(key)
            relations.append({"left": left, "op": op, "right": right})
    return relations


def _relation_value_key(cell):
    if cell is None:
        return None
    return ("text", " ".join(str(cell.get("value") or "").split()))


def _relation_result(rows, cycles, relations, sessions, fmt, scope,
                     passed_only, limit, offset, measurement_count):
    cycle_indexes = {cycle["key"]: index for index, cycle in enumerate(cycles)}
    public_relations = []
    for relation in relations:
        public = dict(relation)
        public["left_index"] = cycle_indexes[relation["left"]]
        public["right_index"] = cycle_indexes[relation["right"]]
        public_relations.append(public)
    result_rows = []
    for row in rows:
        checks = []
        for relation in relations:
            left = row["cells"][cycle_indexes[relation["left"]]]
            right = row["cells"][cycle_indexes[relation["right"]]]
            left_key = _relation_value_key(left)
            right_key = _relation_value_key(right)
            actual = None if left_key is None or right_key is None else (
                "=" if left_key == right_key else "<>")
            checks.append({
                "left": relation["left"], "right": relation["right"],
                "op": relation["op"], "actual": actual,
                "passed": None if actual is None else actual == relation["op"],
                "left_value": left.get("value") if left else None,
                "right_value": right.get("value") if right else None,
            })
        if any(check["passed"] is False for check in checks):
            status = "failed"
        elif any(check["passed"] is None for check in checks):
            status = "unknown"
        else:
            status = "passed"
        item = dict(row)
        item["checks"] = checks
        item["relation_status"] = status
        result_rows.append(item)
    all_result_rows = result_rows
    rank = {"failed": 0, "unknown": 1, "passed": 2}
    all_counts = {status: sum(row["relation_status"] == status for row in all_result_rows)
                  for status in rank}
    if passed_only:
        result_rows = [row for row in result_rows
                       if row["relation_status"] == "passed"]
    result_rows.sort(key=lambda row: (
        rank[row["relation_status"]], row["register"], row["col"], row["field"]))
    counts = {status: sum(row["relation_status"] == status for row in result_rows)
              for status in rank}
    public_cycles = [_public_cycle(cycle) for cycle in cycles]
    warnings = [
        "Each relation compares the last raw reply of the same register in two selected cycles.",
        "Reply values compare as normalized text. A missing side makes the relation undetermined, not false.",
    ]
    incomplete = [cycle for cycle in public_cycles if cycle["incomplete"]]
    if incomplete:
        warnings.append("Incomplete selected cycles: " + ", ".join(
            f"{cycle['key']} ({', '.join(cycle['issues'])})"
            for cycle in incomplete))
    if any(row["relation_status"] == "unknown" for row in all_result_rows):
        warnings.append("Some relations are undetermined because one side has no value.")
    hidden = len(all_result_rows) - len(result_rows)
    if hidden:
        warnings.append(
            f"{hidden} row(s) are hidden by the all-relations-true filter.")
    if passed_only and all_result_rows and not result_rows:
        warnings.append("No register satisfies every relation.")
    if not all_result_rows:
        warnings.append("No value matches these cycles and filters.")
    return {
        "ok": True, "mode": "relations", "sessions": sessions,
        "cycles": public_cycles, "relations": public_relations,
        "cycle_mode": True, "format": fmt, "scope": scope,
        "changes_only": False, "passed_only": passed_only,
        "rows": result_rows[offset:offset + limit],
        "total": len(result_rows), "total_all": len(all_result_rows),
        "offset": offset, "limit": limit,
        "counts": counts, "counts_all": all_counts,
        "register_count": len({row["register"] for row in result_rows}),
        "measurement_count": measurement_count, "warnings": warnings,
    }


def compare(q):
    """Compares cycles in a table or through explicit pairwise relations."""
    cycle_mode = bool(str(q.get("cycle_ids") or q.get("cycles") or "").strip())
    mode = str(q.get("mode") or "table").strip()
    if mode not in ("table", "relations"):
        raise ValueError("Comparison mode must be table or relations.")
    relation_mode = mode == "relations"
    if relation_mode and not cycle_mode:
        raise ValueError("Pairwise relations require explicit cycle selections.")
    relations = _relation_specs(q) if relation_mode else []
    ids = _cycle_ids(q) if cycle_mode else _session_ids(q)
    fmt = "reply" if relation_mode else str(q.get("format") or "auto").strip()
    if fmt not in ("auto", "all") and not RX_COL.match(fmt):
        raise ValueError("Invalid comparison decoding.")
    scope = str(q.get("scope") or "all").strip()
    patterns = _register_patterns(q)
    changes_only = str(q.get("changes_only") or "").lower() in (
        "1", "true", "yes", "on")
    passed_only = str(q.get("passed_only", "1")).strip().lower() not in (
        "0", "false", "no", "off", "")
    limit = _int_param(q, "limit", 200, 1, 500)
    offset = _int_param(q, "offset", 0, 0, 10000000)
    dumpsessions.expire_stale_sessions()
    con = _connect()
    try:
        if not _has_tracking(con):
            raise ValueError("Dump tracking is unavailable; record or reimport dumps first.")
        if cycle_mode:
            selections = _selected_cycles(con, ids)
            cycles = selections
            sessions = []
            seen = set()
            for cycle in cycles:
                session_id = cycle["session_id"]
                if session_id in seen:
                    continue
                seen.add(session_id)
                sessions.append({
                    "id": session_id, "dump_type": cycle["dump_type"],
                    "source": cycle["source"], "started": cycle["session_started"],
                    "ended": cycle["session_ended"], "status": cycle["session_status"],
                    "n_measures": sum(c["n_measures"] for c in cycles
                                      if c["session_id"] == session_id),
                })
        else:
            sessions = _selected_sessions(con, ids)
            selections = _available_cycles(con, sessions)
            cycles = selections
            if not 2 <= len(selections) <= MAX_DUMPS:
                raise ValueError(
                    f"Legacy session selection must expand to 2 to {MAX_DUMPS} cycles.")
        if relation_mode:
            selected_keys = {cycle["key"] for cycle in cycles}
            if any(relation[side] not in selected_keys
                   for relation in relations for side in ("left", "right")):
                raise ValueError("Every relation must use the selected cycles.")
        registers = _scope_registers(con, scope)
        rows_by_dump = []
        measurement_count = 0
        for selection in selections:
            rows = _fetch_rows(con, selection, registers,
                               MAX_ROWS - measurement_count)
            rows_by_dump.append(rows)
            measurement_count += len(rows)
        channels = {}
        for dump_index, rows in enumerate(rows_by_dump):
            for row in rows:
                _row_channels(channels, row, dump_index, len(selections))
        compared = [_comparison_row(channel) for channel in channels.values()]
        compared = [row for row in compared if row is not None]
        if fmt == "auto":
            compared = _automatic_rows(compared)
        elif fmt != "all":
            compared = [row for row in compared if row["col"] == fmt]
        compared = [row for row in compared
                    if _register_matches(row["register"], patterns)]
        if changes_only and not relation_mode:
            compared = [row for row in compared
                        if row["changed"] or row["intra_dump"]]
        if relation_mode:
            return _relation_result(
                compared, cycles, relations, sessions, fmt, scope,
                passed_only, limit, offset, measurement_count)
        rank = {"changed": 0, "variable": 1, "partial": 2,
                "stable": 3, "single": 4}
        compared.sort(key=lambda row: (
            rank[row["status"]], row["register"], row["col"], row["field"]))
        counts = {status: sum(row["status"] == status for row in compared)
                  for status in rank}
        page = compared[offset:offset + limit]
        public_cycles = [_public_cycle(cycle) for cycle in cycles]
        warnings = [
            "The last reading of each register/decoding is compared in every selected cycle. Multiple distinct readings inside one cycle are flagged.",
            "Missing readings are not changes. Values are rebuilt from raw replies with the current CSV definitions; measurement reads are read-only.",
        ]
        incomplete = [cycle for cycle in public_cycles if cycle["incomplete"]]
        if incomplete:
            warnings.append("Incomplete selected cycles: " + ", ".join(
                f"{cycle['key']} ({', '.join(cycle['issues'])})"
                for cycle in incomplete))
            if any("running" in cycle["issues"] for cycle in incomplete):
                warnings.append("Running cycles can change while the comparison is being read.")
        if fmt == "all":
            warnings.append("Several decodings can describe the same telegram; validate the meaningful channel before identifying a register.")
        if not compared:
            warnings.append("No value matches these cycles and filters.")
        return {
            "ok": True, "mode": "table",
            "sessions": sessions,
            "cycles": public_cycles,
            "cycle_mode": cycle_mode,
            "format": fmt,
            "scope": scope,
            "changes_only": changes_only,
            "rows": page,
            "total": len(compared),
            "offset": offset,
            "limit": limit,
            "counts": counts,
            "register_count": len({row["register"] for row in compared}),
            "measurement_count": measurement_count,
            "warnings": warnings,
        }
    finally:
        con.close()


def handle(view, q):
    """Dispatches comparison views and turns expected failures into JSON errors."""
    try:
        if view == "ha_compare_sessions":
            return list_sessions(q)
        if view == "ha_compare":
            return compare(q)
        raise ValueError("Unknown dump comparison view.")
    except (ValueError, OSError, sqlite3.Error) as exc:
        log(f"DUMP COMPARE {view}: {exc}")
        return {"error": str(exc)}
