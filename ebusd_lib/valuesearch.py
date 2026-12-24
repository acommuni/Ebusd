# -*- coding: utf-8 -*-
"""Read-only numeric value search across stored eBUS measurements.

The search compares every generic dump encoding and every numeric positional
CSV field. History requests are paginated by rowid so a whole-history search
can continue without an unbounded query. No bus access and no database writes.
"""
import math
import re
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import config, csvconfig
from .decoding import decode_dump, decode_telegram
from .logutil import log
from .paths import DB


SCAN_BATCH = 20000
MAX_RESULTS = 500
MAX_LIST_REGISTERS = 500

# label/value column, unscaled raw column. Both raw and scaled interpretations
# are searched: 6, 60 with /10 and 600 with a CSV /100 are distinct candidates.
FORMATS = (
    ("uch", "uch"),
    ("uch_signed", "uch_signed"),
    ("bcd", "bcd"),
    ("uin_le", "uin_le"),
    ("uin_le_div10", "uin_le"),
    ("sin_le", "sin_le"),
    ("sin_le_div10", "sin_le"),
    ("uin_be", "uin_be"),
    ("uin_be_div10", "uin_be"),
    ("uin3_le", "uin3_le"),
    ("uin3_le_div10", "uin3_le"),
)
DB_COLS = (
    "uch", "uch_signed", "bcd", "uin_le", "uin_le_div10", "sin_le",
    "sin_le_div10", "uin_be", "uin_be_div10", "uin3_le", "uin3_le_div10",
)
SELECT_COLS = ("m.rowid AS rid, m.register, m.timestamp, m.csv_id, m.reply, "
               + ", ".join("m." + c for c in DB_COLS))
RX_NUM = re.compile(r"^-?(?:\d+(?:\.\d*)?|\.\d+)$")
RX_DT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?$")


def _number(value):
    """Returns a finite int/float, or None for empty/non-numeric values."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return int(number) if number.is_integer() else number


def _input_number(q, key, default=""):
    raw = str(q.get(key, default) or "").strip()
    if not raw:
        raw = str(default)
    if not RX_NUM.match(raw):
        raise ValueError(f"Invalid {key}: enter a decimal number.")
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError(f"Invalid {key}: enter a finite decimal number.")
    return value


def _parse_datetime(raw, label):
    raw = (raw or "").strip()
    if not raw:
        return None, ""
    if not RX_DT.match(raw):
        raise ValueError(f"Invalid {label} date; use YYYY-MM-DDTHH:MM.")
    fmt = "%Y-%m-%dT%H:%M:%S" if len(raw) == 19 else "%Y-%m-%dT%H:%M"
    try:
        parsed = datetime.strptime(raw, fmt)
    except ValueError:
        raise ValueError(f"Invalid {label} date.")
    precision = "second" if len(raw) == 19 else "minute"
    return parsed, precision


def _parse_query(q):
    target = _input_number(q, "value")
    tolerance = _input_number(q, "tol", "0")
    if tolerance < 0:
        raise ValueError("Tolerance must be zero or positive.")
    mode = (q.get("mode") or "latest").strip().lower()
    if mode not in ("latest", "history"):
        raise ValueError("Mode must be latest or history.")
    scope = (q.get("scope") or "all").strip().lower()
    if scope not in ("all", "hunt", "csv", "list"):
        raise ValueError("Scope must be all, hunt, csv or list.")

    regs = []
    if scope == "list":
        raw_regs = re.split(r"[,;\s]+", (q.get("regs") or "").strip().lower())
        regs = list(dict.fromkeys(r for r in raw_regs if r))
        if not regs:
            raise ValueError("Enter at least one hexadecimal register for the list scope.")
        invalid = [r for r in regs if not config.RX_ID.match(r)]
        if invalid:
            raise ValueError("Invalid register ID(s): " + ", ".join(invalid[:8]))
        if len(regs) > MAX_LIST_REGISTERS:
            raise ValueError(f"The register list is limited to {MAX_LIST_REGISTERS} IDs.")

    start, start_precision = _parse_datetime(q.get("from", ""), "From")
    end, end_precision = _parse_datetime(q.get("to", ""), "To")
    if start and end:
        # The end is exclusive; compare at the coarsest supplied precision.
        end_exclusive = end + (timedelta(seconds=1) if end_precision == "second"
                               else timedelta(minutes=1))
        if start >= end_exclusive:
            raise ValueError("The From date must be before the To date.")

    cursor = None
    if mode == "history" and str(q.get("cursor", "")).strip():
        try:
            cursor = int(str(q.get("cursor")).strip())
        except ValueError:
            raise ValueError("Invalid history cursor.")
        if cursor <= 0:
            raise ValueError("Invalid history cursor.")
    return {
        "target": target, "tolerance": tolerance, "mode": mode, "scope": scope,
        "regs": regs, "from": start, "from_precision": start_precision,
        "to": end, "to_precision": end_precision, "cursor": cursor,
    }


def _where(parsed, con):
    """Builds the fixed-column, placeholder-only measurement filter."""
    conds = ["(m.erreur IS NULL OR m.erreur = '')",
             "(m.reply IS NULL OR m.reply NOT LIKE 'ERR%')"]
    params = []
    if parsed["from"]:
        conds.append("m.timestamp >= ?")
        params.append(parsed["from"].strftime("%Y-%m-%d %H:%M:%S"))
    if parsed["to"]:
        end = parsed["to"] + (timedelta(seconds=1) if parsed["to_precision"] == "second"
                              else timedelta(minutes=1))
        conds.append("m.timestamp < ?")
        params.append(end.strftime("%Y-%m-%d %H:%M:%S"))
    scope = parsed["scope"]
    if scope == "csv":
        conds.append("(m.csv_id IS NOT NULL AND m.csv_id <> '')")
    elif scope == "list":
        conds.append("m.register IN (" + ",".join("?" for _ in parsed["regs"]) + ")")
        params.extend(parsed["regs"])
    elif scope == "hunt":
        exists = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type = ? AND name = ?",
            ("table", "hunt")).fetchone()
        if exists:
            conds.append("EXISTS (SELECT 1 FROM hunt h WHERE h.register = m.register)")
        else:
            conds.append("1 = 0")
    return conds, params


def _field_format(field, scaled):
    typ = (field.get("typ") or "field").strip()
    if not scaled:
        return typ + " raw"
    try:
        div = float(field.get("div") or 1.0)
    except (TypeError, ValueError):
        div = 1.0
    if div > 1:
        suffix = f"{div:g}"
        return typ + "/" + suffix
    if div < 0:
        return typ + "*" + f"{-div:g}"
    return typ


def _row_matches(row, target, tolerance):
    """Returns every matching encoding of one measurement, deduplicated."""
    matches = []
    seen = set()

    def add(source, fmt, raw, value, display="", unit="", field="",
            column="", main=False):
        number = _number(value)
        if number is None or abs(float(number) - target) > tolerance + 1e-9:
            return
        key = (source, fmt, field, str(raw), str(number))
        if key in seen:
            return
        seen.add(key)
        matches.append({
            "register": row["register"], "timestamp": row["timestamp"],
            "csv_id": row["csv_id"] or "", "reply": row["reply"] or "",
            "source": source, "format": fmt, "field": field,
            "column": column, "main": bool(main), "raw": raw,
            "value": number,
            "display": str(display if display not in (None, "") else number),
            "unit": unit or "",
        })

    # Generic columns stored by the dump. Divided formats retain the unscaled
    # raw value alongside the decoded value used for comparison.
    dump = None
    for value_col, raw_col in FORMATS:
        value = _number(row[value_col])
        raw = row[raw_col]
        if (value is None or raw in (None, "")) and row["reply"]:
            # Old PowerShell rows can have empty decoded columns despite a
            # valid reply. Recompute only the missing generic interpretations.
            if dump is None:
                dump = decode_dump(row["reply"])
            if value is None:
                value = _number(dump.get(value_col))
            if raw in (None, ""):
                raw = dump.get(raw_col)
        if value is not None:
            add("column", value_col, raw, value,
                row[value_col] if row[value_col] not in (None, "") else value,
                column=value_col)

    # Positional CSV fields cover leading IGN/bits, named subfields, signed and
    # big-endian types, and dividers such as /100 that have no generic column.
    fields = csvconfig.CFG_FIELDS.get(row["register"]) or []
    if fields and row["reply"]:
        decoded = decode_telegram(row["reply"], fields, reg=row["register"])
        main_idx = (csvconfig.CFG_FMT.get(row["register"]) or {}).get("idx")
        for idx, original in enumerate(fields):
            field = decoded[idx] if idx < len(decoded) else {}
            base = _number(field.get("base_num"))
            scaled = _number(field.get("raw_num"))
            name = (original.get("name") or "").strip()
            unit = original.get("unit") or field.get("unit") or ""
            is_main = main_idx is not None and idx == main_idx
            column = "dec" if is_main else ""
            if scaled is not None:
                raw = base if base is not None else scaled
                add("csv", _field_format(original, True), raw, scaled,
                    field.get("value"), unit, name, column, is_main)
                if base is not None and abs(float(base) - float(scaled)) > 1e-9:
                    add("csv", _field_format(original, False), base, base,
                        base, unit, name, column, is_main)
            elif base is not None:
                add("csv", _field_format(original, False), base, base,
                    base, unit, name, column, is_main)
            else:
                # Bit fields expose their numeric value directly and have no
                # base_num/raw_num metadata. Textual values remain excluded.
                bit = field.get("value")
                if isinstance(bit, (int, float)) and not isinstance(bit, bool):
                    add("csv", _field_format(original, True), bit, bit,
                        bit, unit, name, column, is_main)
    return matches


def _response(results, scanned, done, next_cursor, truncated, mode, started):
    return {
        "results": results, "matched": len(results), "scanned": scanned,
        "done": bool(done), "next_cursor": next_cursor,
        "truncated": bool(truncated), "limit": MAX_RESULTS,
        "scan_batch": SCAN_BATCH, "mode": mode,
        "elapsed": round(time.time() - started, 3),
    }


def search(q):
    """Executes one read-only search page and returns a JSON-ready dict."""
    started = time.time()
    try:
        parsed = _parse_query(q)
    except ValueError as e:
        return {"error": str(e)}

    con = None
    try:
        # SQLite URI mode=ro plus query_only makes this endpoint incapable of
        # writing measurements, even when the viewer itself has write access.
        uri = Path(DB).resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=10)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA query_only = ON")
        conds, params = _where(parsed, con)
        where = " AND ".join(conds)
        results, scanned = [], 0
        done, next_cursor, truncated = True, None, False

        if parsed["mode"] == "latest":
            # Row_number is applied after scope/date/error filtering: this is
            # the latest valid stored value per register within the period.
            sql = ("SELECT * FROM (SELECT " + SELECT_COLS + ", "
                   "ROW_NUMBER() OVER (PARTITION BY m.register "
                   "ORDER BY m.timestamp DESC, m.rowid DESC) AS rn "
                   "FROM mesures m WHERE " + where + ") "
                   "WHERE rn = 1 ORDER BY timestamp DESC, rid DESC")
            cursor = con.execute(sql, tuple(params))
            for row in cursor:
                scanned += 1
                results.extend(_row_matches(row, parsed["target"], parsed["tolerance"]))
                if len(results) >= MAX_RESULTS:
                    done, truncated = False, True
                    break
        else:
            upper = parsed["cursor"]
            if upper is None:
                upper = con.execute(
                    "SELECT COALESCE(MAX(rowid), 0) + 1 FROM mesures", ()).fetchone()[0]
            sql = ("SELECT " + SELECT_COLS + " FROM mesures m WHERE " + where
                   + " AND m.rowid < ? ORDER BY m.rowid DESC LIMIT ?")
            rows = con.execute(sql, tuple(params + [upper, SCAN_BATCH + 1])).fetchall()
            batch = rows[:SCAN_BATCH]
            has_more = len(rows) > SCAN_BATCH
            processed, last_rid, stopped = 0, None, False
            for row in batch:
                processed += 1
                scanned += 1
                last_rid = row["rid"]
                results.extend(_row_matches(row, parsed["target"], parsed["tolerance"]))
                if len(results) >= MAX_RESULTS:
                    stopped = True
                    break
            more = has_more or processed < len(batch)
            done = not more
            next_cursor = None if done else last_rid
            truncated = stopped and more

        response = _response(results, scanned, done, next_cursor, truncated,
                             parsed["mode"], started)
        log(f"VALUE SEARCH mode={parsed['mode']} scope={parsed['scope']} "
            f"value={parsed['target']:g} tol={parsed['tolerance']:g}: "
            f"{len(results)} matches / {scanned} rows scanned")
        return response
    except (OSError, sqlite3.Error, TypeError, ValueError) as e:
        log(f"WARNING: value search failed: {e}")
        return {"error": f"Value search failed: {e}"}
    finally:
        if con is not None:
            con.close()
