#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Viewer for the dump_registres.sqlite database (localhost only).

BACKEND architecture: this server queries SQLite (stdlib module) and serves JSON (/data).
No more database transfer nor sql.js/WASM in the browser.
Usage: python viewer.py   (or viewer.bat)
Ctrl+C to stop the server.
"""
import json
import os
import re
import socket
import sqlite3
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "data", "dump_registres.sqlite")
HTML = os.path.join(BASE, "viewer", "index.html")
ASSETS = os.path.join(BASE, "viewer_assets")
LOGDIR = os.path.join(BASE, "logs")
LOGFILE = os.path.join(LOGDIR, "viewer.log")
os.makedirs(LOGDIR, exist_ok=True)
_log_lock = threading.Lock()


def log(msg):
    """Logs to the console AND to logs\viewer.log."""
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(line)
    try:
        with _log_lock:
            with open(LOGFILE, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except OSError:
        pass


# ---- Configuration (ebusd.conf.yaml, minimal parser, no dependency) ----
EBUSD_IP, EBSD_PORT, VIEWER_PORT = "127.0.0.1", 8888, 8787   # fallback without conf; real IP in ebusd.conf.yaml
DEAD_N = 10          # never a value + N x 0100 => dead/unimplemented (conf: dump.dead_count)
CFG_CSV, CFG_TPLF = None, None
conf = os.path.join(BASE, "ebusd.conf.yaml")
CONF_SRC = "ebusd.conf.yaml" if os.path.exists(conf) else "fallback values"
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
                elif sec == "viewer" and k == "port":
                    VIEWER_PORT = int(v)
                elif sec == "csv" and k == "file":
                    CFG_CSV = os.path.join(BASE, v)
                elif sec == "csv" and k == "templates":
                    CFG_TPLF = os.path.join(BASE, v)
                elif sec == "dump" and k == "dead_count":
                    try:
                        DEAD_N = max(1, int(v))
                    except ValueError:
                        pass
if not CFG_CSV:
    CFG_CSV = os.path.join(BASE, "mira_master_20260307", "mira_c_green_custom.csv")
if not CFG_TPLF:
    CFG_TPLF = os.path.join(BASE, "mira_master_20260307", "_templates.csv")

# ---- Format map from the config CSV ----
# Column 7 = register; fields = (name, part, type, divider, unit) starting at column 8.
# CFG_FMT[register]: main displayable field {"col", "div", "unit", "enum"}
# CFG_FIELDS[register]: ALL CSV fields [{name, part, typ, div, unit, col, enum}...]
CFG_FMT = {}
CFG_FIELDS = {}
CFG_NAME = {}     # register -> circuit.name (csv_id, like the dump)
CFG_TPL = {}      # template -> (base column, {value: label})
# ebusd units -> displayable symbol (normalized at parsing, reused everywhere)
UNIT_MAP = {"pct": "%", "percent": "%", "degree": "°C", "seconds": "s", "minutes": "min",
            "hours": "h", "kwh": "kWh", "wh": "Wh", "kw": "kW", "w": "W", "bar": "bar",
            "lmin": "l/min", "m3h": "m³/h", "celsius": "°C", "fahrenheit": "°F",
            "ubar": "µbar", "mbar": "mbar", "bar_abs": "bar"}


def unit_disp(u):
    """Normalizes an ebusd unit into a readable symbol (pct -> %)."""
    u = (u or "").strip()
    return UNIT_MAP.get(u.lower(), u)


def load_templates():
    """_templates.csv file: name, type, values "0=off;1=on"."""
    try:
        with open(CFG_TPLF, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("#") or "," not in line:
                    continue
                c = line.rstrip("\n").split(",")
                if len(c) < 3 or not c[0].strip():
                    continue
                name, typ, vals = c[0].strip(), c[1].strip(), c[2].strip()
                base = typ.split(":")[0]
                col = "bcd" if base == "BCD" else "uch"
                m = {}
                for part in vals.split(";"):
                    if "=" in part:
                        k, v = part.split("=", 1)
                        k = k.strip()
                        try:
                            m[int(k)] = v.strip()
                        except ValueError:
                            m[k] = v.strip()
                if m:
                    CFG_TPL[name] = (col, m, typ)   # (base column, {value: label}, base type)
        if CFG_TPL:
            log(f"Templates loaded: {len(CFG_TPL)} ({', '.join(sorted(CFG_TPL)[:8])}...)")
    except OSError as e:
        log(f"WARNING: templates file unreadable ({CFG_TPLF}): {e}")


def load_cfg_formats():
    rx_id = re.compile(r"^[0-9a-f]{4}$")
    rx_typ = re.compile(r"^([A-Z][A-Z0-9]*)(:\d+)?$")
    rx_inline_enum = re.compile(r"^(\d+=[^;=]+)(;\d+=[^;=]+)*;?$")   # 0=off;1=on (inline values)
    type_map = {"UCH": "uch", "BCD": "bcd", "IGN": "uch"}
    try:
        with open(CFG_CSV, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("#") or "," not in line:
                    continue
                c = line.rstrip("\n").split(",")
                if len(c) <= 8 or not rx_id.match(c[7] or ""):
                    continue
                reg = c[7]
                if reg not in CFG_NAME and len(c) > 2 and (c[1] or c[2]):
                    CFG_NAME[reg] = (c[1] or "") + "." + (c[2] or "")
                if reg in CFG_FIELDS:
                    continue
                # fields: blocks of 6 columns (name, part, type, divider, unit, comment) starting at column 8
                fields, fallback = [], None
                for k in range(8, len(c) - 4, 6):
                    name, part = (c[k] or "").strip(), (c[k + 1] or "").strip()
                    typ, div, unit = (c[k + 2] or "").strip(), (c[k + 3] or "").strip(), (c[k + 4] or "").strip()
                    if not (name or typ):
                        continue
                    fld = {"name": name, "part": part, "typ": typ, "div": 1.0,
                           "unit": unit_disp(unit),
                           "col": None, "enum": None}
                    # values column: either a divider ("10", "100") or inline values "0=off;1=on"
                    if div and rx_inline_enum.match(div):
                        em = {}
                        for p2 in div.strip(";").split(";"):
                            if "=" in p2:
                                kk, vv = p2.split("=", 1)
                                try:
                                    em[int(kk.strip())] = vv.strip()
                                except ValueError:
                                    em[kk.strip()] = vv.strip()
                        fld["enum"] = em or None
                    else:
                        try:
                            fld["div"] = float(div.replace("/", "")) if div else 1.0
                        except ValueError:
                            fld["div"] = 1.0
                    m = rx_typ.match(typ)
                    if m:
                        base = m.group(1)
                        if base in ("UIN", "ULG"):
                            fld["col"] = "uin_le"
                        elif base == "U3N":
                            fld["col"] = "uin3_le"
                        elif base in ("SIN", "SLG"):
                            fld["col"] = "sin_le"
                        elif base in ("UCH", "BCD", "SCH", "D1B", "D1C", "PIN"):
                            fld["col"] = type_map.get(base, "uch" if base != "BCD" and base != "PIN" else "bcd")
                        # IGN = ignored data: no value, never displayed
                    else:
                        # templates (onoff, boiler_status...) possibly separated by ;
                        for p2 in [t for t in typ.split(";") if t.strip()]:
                            if p2 in CFG_TPL:
                                col, tplmap, _tt = CFG_TPL[p2]
                                fld["col"], fld["enum"] = col, tplmap
                                break
                    fields.append(fld)
                    fld["idx"] = len(fields) - 1
                    # main displayable field: first value field, else template, else IGN
                    if reg not in CFG_FMT:
                        if fld["col"] and fld["enum"]:
                            CFG_FMT[reg] = fld
                        elif fld["col"] in ("uch", "bcd", "uin_le", "sin_le") and m and m.group(1) != "IGN":
                            CFG_FMT[reg] = fld
                CFG_FIELDS[reg] = fields
                if reg not in CFG_FMT and fallback:
                    CFG_FMT[reg] = fallback
    except OSError as e:
        log(f"WARNING: config CSV unreadable ({CFG_CSV}): {e}")
        return
    if CFG_FMT:
        log(f"Config CSV: {CFG_CSV}")
        n_enum = sum(1 for v in CFG_FMT.values() if v["enum"])
        log(f"Formats loaded: {len(CFG_FMT)} registers, {n_enum} with template labels")


def fmt_display(cfg, raw):
    """Display value from the field definition and the raw value.
    div 10 -> value /10; other divider -> raw value; enum -> label if present,
    else raw value. The unit is rendered separately (dedicated column)."""
    if raw in (None, ""):
        return ""
    if cfg and cfg.get("enum"):
        try:
            lbl = cfg["enum"].get(int(str(raw).strip()))
            if lbl is not None:
                return lbl
        except (ValueError, TypeError):
            pass
    try:
        f = float(str(raw).strip())
        if cfg:
            d = cfg.get("div") or 1.0
            if d == 10:
                f = f / 10.0
            elif d < 0:
                f = f * (-d)   # ebusd semantics: negative divider = multiplier
            # other divider > 1: raw value kept (project convention, e.g. fan_speed UIN/100 -> 992)
        return f"{f:.2f}".rstrip("0").rstrip(".") if f % 1 else str(int(f))
    except (ValueError, TypeError):
        return str(raw)


def fmt_label(cfg):
    """Format label: column + divider."""
    if not cfg or not cfg.get("col"):
        return ""
    s = cfg["col"]
    if cfg.get("div") and cfg["div"] != 1:
        s += "/" + (str(int(cfg["div"])) if cfg["div"] == int(cfg["div"]) else str(cfg["div"]))
    return s


def enum_str(enum):
    """Enum value list: {0:'off',1:'on'} -> '0=off;1=on'."""
    if not enum:
        return ""
    return ";".join(f"{k}={v}" for k, v in enum.items())


def val_from_reply(reg, reply):
    """Positional value of the main field, decoded from the telegram.
    Needed when the field follows IGN bytes: the raw column (uch...)
    in the database holds the first payload byte, not necessarily the field."""
    fields = CFG_FIELDS.get(reg, [])
    cfg = CFG_FMT.get(reg)
    if not cfg or not reply:
        return None
    idx = cfg.get("idx")
    if idx is None or idx >= len(fields):
        return None
    dec = decode_telegram(reply, fields)
    if idx < len(dec) and dec[idx].get("value") is not None:
        return dec[idx]["value"]
    return None


def decode_dump(reply):
    """Multi-format decoding identical to the dump (dump_registres.ps1 Decode).
    Returns a dict with columns nn..uin3_le_div10 (empty strings if invalid)."""
    cols = ["nn", "ign", "uch", "uch_signed", "bcd", "uin_le", "uin_le_div10",
            "sin_le", "sin_le_div10", "uin_be", "uin_be_div10", "uin3_le", "uin3_le_div10"]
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
    data = b[1:1 + nn]                    # IGN byte included (dump convention)
    out["uch"] = str(data[0])
    out["uch_signed"] = str(data[0] - 256 if data[0] > 127 else data[0])
    if all((x >> 4) <= 9 and (x & 15) <= 9 for x in data):
        out["bcd"] = str(int("".join(f"{x:02d}" for x in data)))
    if nn >= 3:
        lo, hi = data[1], data[2]
        u = lo + hi * 256
        out["uin_le"], out["uin_le_div10"] = str(u), f"{u / 10:g}"
        s = u - 65536 if u > 32767 else u
        out["sin_le"], out["sin_le_div10"] = str(s), f"{s / 10:g}"
        ub = lo * 256 + hi
        out["uin_be"], out["uin_be_div10"] = str(ub), f"{ub / 10:g}"
    if nn >= 4:
        u3 = data[1] + data[2] * 256 + data[3] * 65536
        out["uin3_le"], out["uin3_le_div10"] = str(u3), f"{u3 / 10:g}"
    return out


def insert_measure(reg, reply):
    """Inserts an ad-hoc read into the history, like the dump (same decoding).
    Returns True if inserted."""
    d = decode_dump(reply)
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    cfg = CFG_FMT.get(reg)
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
    csv_id = CFG_NAME.get(reg, "")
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


def num_from_reply(reg, reply):
    """NUMERIC value of the main field (before the enum label), positional decoding.
    Used by charts: c300 (IGN:1+UCH) has its value in no raw column."""
    fields = CFG_FIELDS.get(reg, [])
    cfg = CFG_FMT.get(reg)
    if not cfg or not reply:
        return None
    idx = cfg.get("idx")
    if idx is None or idx >= len(fields):
        return None
    dec = decode_telegram(reply, fields)
    if idx < len(dec):
        v = dec[idx].get("raw_num")
        if v is not None:
            return v
        lbl = dec[idx].get("value")
        try:
            return float(lbl)
        except (TypeError, ValueError):
            return None
    return None


def decode_telegram(reply, fields):
    """Decodes a hex telegram field by field (complex multi-value blocks).
    ebusd types (official doc): IGN = ignored data (n bytes, not bits);
    BCD:n = n BCD bytes; UIN/SIN = 2 bytes; U3N/S3N = 3 bytes; ULG/SLG = 4 bytes;
    BI0-BI7 = bits."""
    out = []
    hx = "".join((reply or "").split())
    if not re.match(r"^[0-9a-f]+$", hx) or len(hx) < 2:
        return [{**f, "value": None} for f in fields]
    b = [int(hx[i:i + 2], 16) for i in range(0, len(hx), 2)]
    nn = b[0] if b else 0
    data = b[1:1 + nn]
    pos, bit = 0, 0
    for f in fields:
        typ = (f.get("typ") or "").strip()
        # template types (boiler_status, onoff, ...): decode with the template's base type
        tpl = (globals().get("CFG_TPL") or {}).get(typ)
        if tpl:
            f = {**f, "typ": tpl[2]}
            typ = f["typ"]
        m = re.match(r"^([A-Z][A-Z0-9]*)(?::(\d+))?$", typ)   # accepts D1B/BI6:2 (test_data.cpp)
        if not m:
            out.append({**f, "value": None})
            continue
        base, n = m.group(1), m.group(2)
        if base == "IGN":
            # ignored data: n bytes to skip (1 by default), no value
            ln = int(n) if n else 1
            if pos + ln > len(data):
                out.append({**f, "value": None})
                continue
            out.append({**f, "value": None})
            pos += ln
            bit = 0
            continue
        if re.match(r"^BI[0-7]$", base):
            # bit position = last digit of the type; suffix = number of bits (1 by default)
            bitpos, nbits = int(base[2]), int(n) if n else 1
            if pos >= len(data):
                out.append({**f, "value": None})
                continue
            mask = (1 << nbits) - 1
            val = (data[pos] >> bitpos) & mask if bitpos + nbits <= 8 else None
            out.append({**f, "value": val})
            if bitpos + nbits >= 8:
                pos += 1
                bit = 0
            else:
                bit = 1               # shared byte: the next byte field skips it
            continue
        if bit:            # byte alignment after bit fields
            pos += 1
            bit = 0
        if base in ("UCH", "SCH", "D1B", "D1C"):
            ln = 1
        elif base in ("BCD", "HCD"):
            ln = int(n) if n else 1        # BCD:2 = 2 bytes (0-9999)
        elif base == "PIN":
            ln = int(n) if n else 2        # PIN: 2 bytes by default (ebusd test_data.cpp)
        elif base in ("UIN", "SIN", "FLT", "D2B", "D2C"):
            ln = 2
        elif base in ("U3N", "S3N"):
            ln = 3                      # 3-byte little-endian integers (ebusd datatype.h)
        elif base in ("ULG", "SLG"):
            ln = 4
        else:
            out.append({**f, "value": None})
            continue
        if pos + ln > len(data):
            out.append({**f, "value": None})
            continue
        chunk = data[pos:pos + ln]
        if base in ("UCH", "D1C"):
            val = chunk[0]
        elif base in ("SCH", "D1B"):
            val = chunk[0] - 256 if chunk[0] > 127 else chunk[0]
        elif base == "PIN":
            # PIN: big-endian BCD (bytes in order, cf. ebusd test_data.cpp)
            val = 0
            for byte in chunk:
                val = val * 100 + (byte >> 4) * 10 + (byte & 15)
        elif base in ("BCD", "HCD"):
            # BCD/HCD: little-endian (test_data.cpp: bytes 26 01 -> 126).
            # BCD = decimal nibbles; HCD = hex value of the byte.
            val, exp = 0, 1
            for byte in chunk:
                d = byte if base == "HCD" else (byte >> 4) * 10 + (byte & 15)
                val += d * exp
                exp *= 100
        elif base in ("SIN", "SLG", "S3N"):
            u = int.from_bytes(bytes(chunk), "little")
            half = 1 << (8 * ln - 1)
            full = 1 << (8 * ln)
            val = u - full if u >= half else u
        else:               # UIN, ULG, U3N: little-endian
            val = int.from_bytes(bytes(chunk), "little")
        pos += ln
        # divider (ebusd semantics): > 1 -> division; < 0 -> multiply by -div
        if f.get("div"):
            if f["div"] > 1:
                val = val / f["div"]
            elif f["div"] < 0:
                val = val * (-f["div"])
        # internal divider of the type (ebusd doc)
        tdiv = {"D1C": 2, "FLT": 1000, "D2B": 256, "D2C": 16}.get(base)
        if tdiv:
            val = val / tdiv
        # template label if applicable
        shown = val
        if val is not None and f.get("enum"):
            try:
                lbl = f["enum"].get(int(val))
                shown = lbl if lbl is not None else val
            except (ValueError, TypeError):
                pass
        out.append({**f, "value": shown, "raw_num": val})
    return out


# ---- Database check at startup ----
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

FMT_OK = {"uch", "bcd", "uin_le", "uin_le_div10", "sin_le", "sin_le_div10",
          "uin_be", "uin_be_div10", "uin3_le", "uin3_le_div10"}
VALCOLS = ["uch", "bcd", "uin_le", "uin_le_div10", "sin_le_div10",
           "uin_be_div10", "uin3_le_div10"]
# Filterable columns (empty / non-empty)
FILT_COLS = {"csv_id", "enum", "reply", "erreur", "uch", "uch_signed", "bcd",
             "uin_le", "uin_le_div10", "sin_le", "sin_le_div10", "uin_be",
             "uin_be_div10", "uin3_le", "uin3_le_div10"}


def db_json(sql, params=()):
    """Executes a SELECT and returns the JSON (list of dicts)."""
    con = sqlite3.connect(DB, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(sql, params).fetchall()
        return json.dumps([dict(r) for r in rows], ensure_ascii=False)
    finally:
        con.close()


# Filterable columns (dynamic filter: column + operator + value)
FILT_ALL = FILT_COLS | {"register", "timestamp"}
FILT_OPS = {"eq", "ne", "contains", "starts", "lt", "gt", "empty", "nonempty"}


def add_filters(conds, params, fl):
    """Dynamic filters: JSON list [{c: colonne, o: operateur, v: valeur}]."""
    try:
        items = json.loads(fl) if fl else []
    except (ValueError, TypeError):
        items = []
    for it in items if isinstance(items, list) else []:
        col, op, v = (it or {}).get("c", ""), (it or {}).get("o", ""), (it or {}).get("v", "")
        if col not in FILT_ALL or op not in FILT_OPS:
            continue
        if op == "eq":
            conds.append(f"{col} = ?"); params.append(v)
        elif op == "ne":
            conds.append(f"({col} IS NULL OR {col} <> ?)"); params.append(v)
        elif op == "contains":
            conds.append(f"{col} LIKE ?"); params.append("%" + v + "%")
        elif op == "starts":
            conds.append(f"{col} LIKE ?"); params.append(v + "%")
        elif op in ("lt", "gt"):
            if re.match(r"^-?\d+(\.\d+)?$", str(v)):
                conds.append(f"CAST({col} AS REAL) {'<' if op == 'lt' else '>'} ?")
                params.append(float(v))
            else:
                conds.append(f"{col} {'<' if op == 'lt' else '>'} ?")
                params.append(v)
        elif op == "empty":
            conds.append(f"({col} IS NULL OR {col} = '')")
        elif op == "nonempty":
            conds.append(f"({col} IS NOT NULL AND {col} <> '')")
    return conds, params


# Columns of the detail history table that accept Excel-like value filters
DETAIL_FCOLS = {"timestamp", "val_dec", "unit", "reply", "uch", "bcd",
                "uin_le", "uin_le_div10", "sin_le_div10", "uin_be_div10",
                "uin3_le_div10"}
RX_NUM = re.compile(r"^-?\d+(\.\d+)?$")


def dflt_match(r, col, op, v):
    """Excel-like filter op on one displayed value of the detail history.

    Works on the enriched rows (val_dec / unit are computed, not SQL columns),
    so the filtering is done in Python after the rows are decoded."""
    x = r.get(col)
    s = "" if x is None else str(x)
    if op == "empty":
        return s == ""
    if op == "nonempty":
        return s != ""
    lo, lv = s.lower(), v.lower()
    if op == "contains":
        return lv in lo
    if op == "starts":
        return lo.startswith(lv)
    num = RX_NUM.match(s) and RX_NUM.match(v)
    if op == "eq":
        return float(s) == float(v) if num else s == v
    if op == "ne":
        return not (float(s) == float(v) if num else s == v)
    if num:
        return float(s) < float(v) if op == "lt" else float(s) > float(v)
    return s < v if op == "lt" else s > v


def build_where(q):
    """Builds the common WHERE; all parameters are valid/escaped."""
    rx_dt = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")
    frm = q.get("from", "")
    to = q.get("to", "")
    if not rx_dt.match(frm):
        frm = "0000-01-01T00:00"
    if not rx_dt.match(to):
        to = "9999-12-31T23:59"
    where = ["timestamp BETWEEN ? AND ?"], [frm.replace("T", " "), to.replace("T", " ")]
    conds, params = where
    rx_pat = re.compile(r"^[0-9a-zA-Z%*-]+$")
    reg = q.get("reg", "")
    if reg:
        parts = [p.strip().replace("*", "%") for p in reg.split(",") if rx_pat.match(p.strip())]
        if parts:
            conds.append("(" + " OR ".join(["register LIKE ?"] * len(parts)) + ")")
            params.extend(parts)
    csv = q.get("csv", "")
    if csv and re.match(r"^[0-9a-zA-Z%*_. -]+$", csv):
        conds.append("csv_id LIKE ?")
        params.append(csv.replace("*", "%"))
    rx_num = re.compile(r"^-?\d+(\.\d+)?$")
    val, tol, mode = q.get("val", ""), q.get("tol", ""), q.get("mode", "")
    if rx_num.match(val):
        if not rx_num.match(tol):
            tol = "0"
        v, t = float(val), float(tol)
        lo, hi = (v, t) if mode == "range" else (v - t, v + t)
        ors = []
        for c in VALCOLS:
            ors.append(f"CAST({c} AS REAL) BETWEEN ? AND ?")
            params.extend([lo, hi])
        conds.append("(erreur IS NULL OR erreur = '') AND (" + " OR ".join(ors) + ")")
    # Empty / non-empty column filter (fixed field, kept for compatibility)
    col, fil = q.get("col", ""), q.get("fil", "")
    if col in FILT_COLS and fil in ("vide", "nonvide"):
        if fil == "vide":
            conds.append(f"({col} IS NULL OR {col} = '')")
        else:
            conds.append(f"({col} IS NOT NULL AND {col} <> '')")
    # Circuit filter (2nd CSV column: boiler, dhw, broadcast...)
    circuit = q.get("circuit", "")
    if circuit:
        regs_c = sorted(r for r, n in CFG_NAME.items() if n.startswith(circuit + "."))
        if regs_c:
            conds.append("register IN (" + ",".join("?" * len(regs_c)) + ")")
            params.extend(regs_c)
        else:
            conds.append("1 = 0")   # unknown circuit: no rows
    # Measurements without reply (the register did not answer on the bus)
    if q.get("norep", "") == "1":
        conds.append("(reply IS NULL OR reply = '')")
    # Dynamic filters added/removed from the page
    add_filters(conds, params, q.get("fl", ""))
    return " AND ".join(conds), params


def read_reg(reg):
    """Live read of a register via ebusd (hex 3c200002XXXX)."""
    if not re.match(r"^[0-9a-f]{4}$", reg or ""):
        return "ERR invalid register"
    try:
        with socket.create_connection((EBUSD_IP, EBSD_PORT), timeout=2) as s:
            s.sendall(("hex 3c200002" + reg + "\r\n").encode("ascii"))
            s.settimeout(1.5)
            buf = b""
            try:
                while b"\n" not in buf:
                    buf += s.recv(4096)
            except socket.timeout:
                pass
            return buf.decode("ascii", "replace").strip().replace("\r", " ").replace("\n", " ")
    except OSError as e:
        return "ERR " + str(e)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass  # custom logging below

    # ---- response helpers ----
    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def send_file(self, path, ctype):
        if not os.path.exists(path):
            self._send(404, b"not found", "text/plain")
            return
        # read with retries: the dump writes to the database continuously
        for _ in range(6):
            try:
                with open(path, "rb") as f:
                    self._send(200, f.read(), ctype)
                return
            except OSError:
                time.sleep(0.25)
        self._send(503, b"read failed (lock?)", "text/plain")

    # ---- routes ----
    def do_GET(self):
        u = urlparse(self.path)
        route, q = u.path, {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if route == "/":
                self.send_file(HTML, "text/html; charset=utf-8")
            elif route == "/chart.umd.js":
                self.send_file(os.path.join(ASSETS, "chart.umd.js"), "application/javascript")
            elif route == "/chartjs-adapter-date-fns.bundle.min.js":
                self.send_file(os.path.join(ASSETS, "chartjs-adapter-date-fns.bundle.min.js"),
                               "application/javascript")
            elif route == "/poll":
                resp = read_reg(q.get("reg", ""))
                if not resp.startswith("ERR"):
                    log(f"LIVE {q.get('reg', '')} -> {resp}")
                self._send(200, resp.encode("utf-8"), "text/plain; charset=utf-8")
            elif route == "/data":
                self.route_data(q)
            else:
                self._send(404, b"not found", "text/plain")
        except BrokenPipeError:
            pass
        except Exception as e:  # never let the server crash
            try:
                self.send_json({"error": str(e)}, 500)
            except Exception:
                pass
            print(time.strftime("%H:%M:%S"), "/data ERROR:", e)

    def route_data(self, q):
        view = q.get("view", "stats")
        w, params = build_where(q)
        t0 = time.time()
        if q.get("reg") or q.get("csv"):
            # trace active filters for diagnosis (console + viewer.log)
            log(f"FILTERS view={view} reg={q.get('reg','')!r} csv={q.get('csv','')!r} -> WHERE {w} {params}")
        if view == "stats":
            out = db_json(
                "SELECT COUNT(*) n, MIN(timestamp) mn, MAX(timestamp) mx,"
                " SUM(CASE WHEN erreur IS NULL OR erreur = '' THEN 0 ELSE 1 END) nerr"
                " FROM mesures WHERE " + w, params)
        elif view == "mesures":
            try:
                limit = min(int(q.get("limit", 1000)), 5000)
                offset = max(int(q.get("offset", 0)), 0)
            except ValueError:
                limit, offset = 1000, 0
            tot = db_json("SELECT COUNT(*) n FROM mesures WHERE " + w, params)
            rows = db_json(
                "SELECT register, timestamp, csv_id, enum, reply, uch, uch_signed, bcd,"
                " uin_le, uin_le_div10, sin_le, sin_le_div10, uin_be, uin_be_div10,"
                " uin3_le, uin3_le_div10, erreur FROM mesures WHERE " + w +
                " ORDER BY timestamp DESC LIMIT ? OFFSET ?", params + [limit, offset])
            # decoded value + unit from each register's CSV definition
            rws = json.loads(rows)
            extra_rows = []
            for r in rws:
                reg = r["register"]
                cfg = CFG_FMT.get(reg)
                r["val_dec"] = ""
                r["unit"] = ""
                if cfg:
                    raw = r.get(cfg["col"])
                    if raw not in (None, ""):
                        r["val_dec"] = fmt_display(cfg, raw)
                    r["unit"] = (cfg.get("unit") or "").strip()
                    r["fmt_used"] = fmt_label(cfg)
                    r["has_fmt"] = True                 # charts: register with CSV format -> col dec
                # main field: positional decoding (handles leading IGN bytes)
                vp = val_from_reply(reg, r.get("reply"))
                if vp is not None:
                    r["val_dec"] = str(vp)
                # mismatch: the positional decoded value disagrees with the raw column
                # of the defined format (e.g. boiler_status: 2=heating vs bcd 102)
                r["val_mismatch"] = ""
                if cfg:
                    vm = num_from_reply(reg, r.get("reply"))
                    raw = r.get(cfg["col"])
                    raw = "" if raw in (None, "") else str(raw).strip()
                    if vm is not None and raw != "":
                        try:
                            same = abs(float(raw) - float(vm)) < 1e-9
                        except ValueError:
                            same = False
                        if not same:
                            dec = str(int(vm)) if float(vm).is_integer() else f"{vm:g}"
                            lbl = r.get("val_dec") or ""
                            r["val_mismatch"] = dec + (f" ({lbl})" if lbl and lbl != dec else "") \
                                + f" ≠ {cfg['col']} {raw}"
                # Breakdown: one row per intermediate field (multi-value registers)
                fields = CFG_FIELDS.get(reg, [])
                named = [f for f in fields
                         if f.get("name") and not f["name"].startswith("_")
                         and f.get("typ") and not f["typ"].startswith("IGN")]
                if len(named) > 1 and r.get("reply"):
                    dec = decode_telegram(r["reply"], fields)
                    for f in dec:
                        if f.get("name") in [nf["name"] for nf in named]:
                            sub = dict(r)
                            sub["csv_id"] = (r.get("csv_id") or "") + " · " + f["name"]
                            v = f.get("value")
                            sub["val_dec"] = "" if v is None else str(v)
                            sub["unit"] = f.get("unit") or ""
                            sub["fmt_typ"] = f["typ"] + (
                                "/" + str(int(f["div"])) if f.get("div") and f["div"] != 1 else "") + (
                                " (" + enum_str(f.get("enum")) + ")" if f.get("enum") else "")
                            extra_rows.append(sub)
            # re-insert each sub-row right after its main row
            final = []
            for r in rws:
                final.append(r)
                for e in extra_rows:
                    if e["timestamp"] == r["timestamp"] and e["reply"] == r["reply"] and "·" in (e.get("csv_id") or ""):
                        # sub-row of the same telegram (same timestamp + same reply)
                        if e["csv_id"].split(" · ")[0] == (r.get("csv_id") or ""):
                            final.append(e)
            rows = json.dumps(final, ensure_ascii=False)
            out = '{"tot":' + str(json.loads(tot)[0]["n"]) + ',"rows":' + rows + "}"
        elif view == "registres":
            regrows = json.loads(db_json(
                "SELECT register, csv_id, COUNT(*) n, MAX(timestamp) last,"
                # distinct values: empty strings excluded (empty -> value is a
                # retrieval gap, not a real value change)
                " COUNT(DISTINCT uch) FILTER (WHERE uch IS NOT NULL AND uch <> '') d_uch,"
                " COUNT(DISTINCT bcd) FILTER (WHERE bcd IS NOT NULL AND bcd <> '') d_bcd,"
                " COUNT(DISTINCT uin_le) FILTER (WHERE uin_le IS NOT NULL AND uin_le <> '') d_uin_le,"
                " COUNT(DISTINCT uin_le_div10) FILTER (WHERE uin_le_div10 IS NOT NULL AND uin_le_div10 <> '') d_uin_le_div10,"
                " COUNT(DISTINCT sin_le_div10) FILTER (WHERE sin_le_div10 IS NOT NULL AND sin_le_div10 <> '') d_sin_le_div10,"
                " COUNT(DISTINCT uin_be_div10) FILTER (WHERE uin_be_div10 IS NOT NULL AND uin_be_div10 <> '') d_uin_be_div10,"
                " COUNT(DISTINCT uin3_le_div10) FILTER (WHERE uin3_le_div10 IS NOT NULL AND uin3_le_div10 <> '') d_uin3_le_div10,"
                # measurements without any value (no reply): empty -> value transition
                " SUM(CASE WHEN coalesce(uch,'') = '' AND coalesce(bcd,'') = ''"
                " AND coalesce(uin_le,'') = '' AND coalesce(uin_le_div10,'') = ''"
                " AND coalesce(sin_le_div10,'') = '' AND coalesce(uin_be_div10,'') = ''"
                " AND coalesce(uin3_le_div10,'') = '' THEN 1 ELSE 0 END) n_gap,"
                # unimplemented detection: total 0100 answers, real answers
                " SUM(CASE WHEN reply = '0100' THEN 1 ELSE 0 END) n_0100,"
                " SUM(CASE WHEN coalesce(uch,'') <> '' OR coalesce(bcd,'') <> ''"
                " OR coalesce(uin_le,'') <> '' OR coalesce(uin_le_div10,'') <> ''"
                " OR coalesce(sin_le_div10,'') <> '' OR coalesce(uin_be_div10,'') <> ''"
                " OR coalesce(uin3_le_div10,'') <> '' THEN 1 ELSE 0 END) n_val"
                " FROM mesures WHERE " + w +
                " AND (erreur IS NULL OR erreur = '') GROUP BY register, csv_id", params))
            # Last value per register: config CSV format if defined, else auto
            con = sqlite3.connect(DB, timeout=10)
            con.row_factory = sqlite3.Row
            cols = ["uch", "bcd", "uin_le", "uin_le_div10", "sin_le_div10",
                    "uin_be_div10", "uin3_le_div10"]
            dcols = ["d_" + c for c in cols]
            n_fmt = 0
            # unimplemented registers: never a real value, only 0100/empty
            # answers (dead: n_0100 >= dead_count, possibly_dead otherwise)
            n_dead = sum(1 for r in regrows
                         if (r.get("n_val") or 0) == 0
                         and (r.get("n_0100") or 0) >= DEAD_N)
            out_rows = []
            try:
                for r in regrows:
                    reg = r["register"]
                    cfg = CFG_FMT.get(reg)
                    r["has_fmt"] = bool(cfg)      # charts: mark registers with a CSV format (col dec)
                    r["n_val"] = r.get("n_val") or 0
                    r["n_0100"] = r.get("n_0100") or 0
                    r["dead"] = r["n_val"] == 0 and r["n_0100"] >= DEAD_N
                    if cfg:
                        n_fmt += 1
                    last = con.execute(
                        "SELECT " + ",".join(cols) + ", reply FROM mesures"
                        " WHERE register = ? AND (erreur IS NULL OR erreur = '')"
                        # last row WITH a decoded value: an empty reply is a
                        # retrieval gap, not the register being empty (same
                        # rule as the detail view, e.g. c07d alternating
                        # 020101 / no answer)
                        " AND (" + " OR ".join("coalesce(" + c + ",'') <> ''" for c in cols) + ")"
                        " ORDER BY timestamp DESC LIMIT 1", (reg,)).fetchone()
                    if not last:
                        r["last_val"], r["fmt_used"] = "", fmt_label(cfg)
                        r["prev_val"], r["prev_ts"] = "", ""
                        r["sub"] = False
                        out_rows.append(r)
                        continue
                    if cfg and cfg["col"] in cols:
                        use = cfg["col"]
                    else:
                        best = max(dcols, key=lambda c: (r.get(c) or 0))
                        use = best[2:]
                    val = last[use] if last[use] not in (None, "") else None
                    if val is None:   # fall back to the first non-empty column
                        for c in cols:
                            if last[c] not in (None, ""):
                                val, use = last[c], c
                                break
                    r["last_raw"] = ("" if val is None else str(val))
                    r["last_val"] = fmt_display(cfg, val) if (val is not None and cfg) else ("" if val is None else str(val))
                    # positional decoding: the main field may follow IGN bytes
                    vp = val_from_reply(reg, last["reply"])
                    if vp is not None:
                        r["last_val"] = str(vp)
                    r["unit"] = (cfg or {}).get("unit", "") or ""
                    r["fmt_used"] = fmt_label(cfg) if cfg else use
                    # Previous different value: the last value that differs
                    # from the current one (shows that the register varies).
                    # Positional decoding: scan the previous replies and decode
                    # them the same way; otherwise a single SQL query on the
                    # decoded column is enough.
                    r["prev_val"], r["prev_ts"] = "", ""
                    cur = r["last_val"]
                    if cur != "":
                        if vp is not None:
                            scan = con.execute(
                                "SELECT timestamp, reply FROM mesures"
                                " WHERE register = ? AND (erreur IS NULL OR erreur = '')"
                                " AND reply IS NOT NULL AND reply <> ''"
                                " ORDER BY timestamp DESC LIMIT 200", (reg,)).fetchall()
                            for s in scan:
                                sv = val_from_reply(reg, s["reply"])
                                if sv is not None and str(sv) != cur:
                                    r["prev_val"], r["prev_ts"] = str(sv), \
                                        (s["timestamp"] or "")[:19]
                                    break
                        elif val is not None:
                            pv = con.execute(
                                "SELECT " + use + " v, timestamp FROM mesures"
                                " WHERE register = ? AND (erreur IS NULL OR erreur = '')"
                                " AND " + use + " IS NOT NULL AND " + use + " <> ''"
                                " AND " + use + " <> ?"
                                " ORDER BY timestamp DESC LIMIT 1",
                                (reg, str(val))).fetchone()
                            if pv and pv["v"] not in (None, ""):
                                r["prev_val"] = fmt_display(cfg, pv["v"]) if cfg else str(pv["v"])
                                r["prev_ts"] = (pv["timestamp"] or "")[:19]
                    out_rows.append(r)
                    # Breakdown: a multi-value register -> one row per intermediate field
                    # (anonymous fields count too; IGN = ignored fields, counted)
                    fields = CFG_FIELDS.get(reg, [])
                    valfields = [f for f in fields
                                 if f.get("typ") and not f["typ"].startswith("IGN")
                                 and not (f.get("name") or "").startswith("_")]
                    nign = len([f for f in fields if (f.get("typ") or "").startswith("IGN")])
                    if len(valfields) > 1 and last["reply"]:
                        dec = decode_telegram(last["reply"], fields)
                        ndec = len([f for f in dec if f.get("value") is not None])
                        # global row: number of decoded fields and ignored fields
                        r["fmt_used"] = (r.get("fmt_used") or "") + \
                            f" | {ndec} decoded, {nign} ignored"
                        for i, f in enumerate(dec):
                            if ((f.get("typ") or "").startswith("IGN")
                                    or (f.get("name") or "").startswith("_")):
                                continue
                            sub = dict(r)
                            sub["n"] = 1
                            sub["sub"] = True
                            sub["parent"] = reg
                            sub["csv_id"] = (r.get("csv_id") or "") + " · " + \
                                (f["name"] or f"(Anonymous {i})")
                            sub["last_raw"] = ""
                            sub["prev_val"], sub["prev_ts"] = "", ""
                            v = f.get("value")
                            sub["last_val"] = "" if v is None else str(v)
                            sub["unit"] = f.get("unit") or ""
                            sub["fmt_used"] = f["typ"] + (
                                "/" + str(int(f["div"])) if f.get("div") and f["div"] != 1 else "") + (
                                " (" + enum_str(f.get("enum")) + ")" if f.get("enum") else "")
                            out_rows.append(sub)
            finally:
                con.close()
            log(f"REGISTERS: {len(regrows)} registers, {n_fmt} with a config CSV format, "
                f"{n_dead} dead (no value, {DEAD_N}x 0100)")
            out = json.dumps(out_rows, ensure_ascii=False)
        elif view == "circuits":
            # CSV categories (2nd column: boiler, dhw, broadcast...)
            cs = sorted({n.split(".")[0] for n in CFG_NAME.values() if n and "." in n})
            out = json.dumps([{"circuit": c} for c in cs])
        elif view == "csvids":
            out = db_json("SELECT DISTINCT csv_id FROM mesures"
                          " WHERE csv_id IS NOT NULL AND csv_id <> '' ORDER BY csv_id")
        elif view == "read":
            # Immediate register read on the ebusd bus, with field decoding
            reg = q.get("reg", "")
            if re.match(r"^[0-9a-f]{4}$", reg):
                resp = read_reg(reg)
                if resp.startswith("ERR"):
                    out = json.dumps({"resp": resp, "fields": []})
                else:
                    flds = decode_telegram(resp, CFG_FIELDS.get(reg, []))
                    # Added to history (same decoding as the dump)
                    inserted = insert_measure(reg, resp)
                    out = json.dumps({"resp": resp, "inserted": inserted,
                                      "fields": [{"name": f["name"], "typ": f["typ"],
                                                  "div": f["div"], "unit": f["unit"],
                                                  "value": f["value"]} for f in flds]},
                                     ensure_ascii=False)
                log(f"READ {reg} -> {resp}" + (" (+ history)" if not resp.startswith("ERR") and out and '"inserted": true' in out else ""))
            else:
                out = json.dumps({"resp": "ERR invalid register", "fields": []})
        elif view == "detail":
            reg = q.get("reg", "")
            # history pagination: page of 20 rows (front), 200 max
            try:
                dlimit = min(max(int(q.get("limit", 20)), 1), 200)
                doffset = max(int(q.get("offset", 0)), 0)
            except ValueError:
                dlimit, doffset = 20, 0
            # Excel-like value filters on the displayed columns (front: "dfl")
            dflts = []
            try:
                items = json.loads(q.get("dfl", "") or "[]")
                if isinstance(items, list):
                    dflts = [it for it in items if isinstance(it, dict)
                             and it.get("c") in DETAIL_FCOLS
                             and it.get("o") in FILT_OPS]
            except (ValueError, TypeError):
                dflts = []
            if re.match(r"^[0-9a-f]{4}$", reg):
                nall = json.loads(db_json("SELECT COUNT(*) n FROM mesures"
                                         " WHERE register = ?", (reg,)))[0]["n"]
                if dflts:
                    # filtered history: val_dec is computed per row, so fetch all,
                    # enrich, filter in Python, then paginate the result
                    con = sqlite3.connect(DB, timeout=10)
                    con.row_factory = sqlite3.Row
                    try:
                        rr = con.execute("SELECT * FROM mesures WHERE register = ?"
                                         " ORDER BY timestamp DESC", (reg,)).fetchall()
                    finally:
                        con.close()
                    rws = [dict(r) for r in rr]
                else:
                    rows = db_json("SELECT * FROM mesures WHERE register = ?"
                                   " ORDER BY timestamp DESC LIMIT ? OFFSET ?",
                                   (reg, dlimit, doffset))
                    # decoded value + unit for each history row (CSV definition)
                    rws = json.loads(rows)
                fields = CFG_FIELDS.get(reg, [])
                multi = len([f for f in fields
                             if f.get("name") and not f["name"].startswith("_")
                             and f.get("typ") and not f["typ"].startswith("IGN")]) > 1
                for r in rws:
                    cfg = CFG_FMT.get(reg)
                    r["val_dec"] = ""
                    r["unit"] = ""
                    if cfg:
                        raw = r.get(cfg["col"])
                        if raw not in (None, ""):
                            r["val_dec"] = fmt_display(cfg, raw)
                        r["unit"] = (cfg.get("unit") or "").strip()
                    # main field: positional decoding (handles leading IGN bytes)
                    vp = val_from_reply(reg, r.get("reply"))
                    if vp is not None:
                        r["val_dec"] = str(vp)
                    # sub-elements: one row per intermediate field of the telegram
                    r["_subs"] = []
                    if multi and r.get("reply"):
                        for f in decode_telegram(r["reply"], fields):
                            if (f.get("name") and not f["name"].startswith("_")
                                    and not f["typ"].startswith("IGN")):
                                r["_subs"].append({"name": f["name"], "typ": f["typ"],
                                                   "unit": f.get("unit") or "",
                                                   "value": "" if f.get("value") is None else f.get("value")})
                n = nall
                if dflts:
                    # Excel-like filters: keep the matching rows, then paginate
                    rws = [r for r in rws
                           if all(dflt_match(r, f["c"], f["o"], str(f.get("v", "")))
                                   for f in dflts)]
                    n = len(rws)
                    rws = rws[doffset:doffset + dlimit]
                    log(f"TRACE detail {reg}: filters {dflts} -> {n}/{nall} rows")
                rows = json.dumps(rws, ensure_ascii=False)
                # definitions of all CSV fields, with multi-value decoding of the last telegram
                lastreply = None
                rr = json.loads(rows)
                if rr:
                    lastreply = rr[0].get("reply")
                decoded = decode_telegram(lastreply, CFG_FIELDS.get(reg, []))
                flds = [{"name": f["name"], "part": f["part"], "typ": f["typ"],
                         "div": (f["div"] if f["div"] != int(f["div"]) else int(f["div"])),
                         "unit": f["unit"], "col": f["col"], "value": f["value"],
                         "vals": enum_str(f.get("enum"))}
                        for f in decoded]
                out = ('{"n":' + str(n)
                       + ',"nall":' + str(nall)
                       + ',"fields":' + json.dumps(flds, ensure_ascii=False)
                       + ',"rows":' + rows + "}")
            else:
                out = '{"n":0,"fields":[],"rows":[]}'
        elif view == "serie":
            reg, col = q.get("reg", ""), q.get("col", "")
            if re.match(r"^[0-9a-f]{4}$", reg) and col in FMT_OK:
                out = db_json("SELECT timestamp ts, " + col + " y FROM mesures"
                              " WHERE register = ? AND " + w + " ORDER BY timestamp",
                              [reg] + params)
                npts = len(json.loads(out))
                log(f"TRACE register {reg} column {col}: {npts} points [{params[0]} .. {params[1]}]")
            elif re.match(r"^[0-9a-f]{4}$", reg) and col == "dec":
                # positional decoded value (handles IGN bytes before the field,
                # e.g. c300 pump_current_modulation absent from raw columns)
                con = sqlite3.connect(DB, timeout=10)
                con.row_factory = sqlite3.Row
                try:
                    rr = con.execute("SELECT timestamp ts, reply FROM mesures"
                                     " WHERE register = ? AND " + w + " ORDER BY timestamp",
                                     [reg] + params).fetchall()
                finally:
                    con.close()
                pts = []
                for r in rr:
                    v = num_from_reply(reg, r["reply"])
                    if v is not None:
                        pts.append({"ts": r["ts"], "y": v})
                # enum map of the main field: lets the front display labels on the y axis
                cfg = CFG_FMT.get(reg)
                emap = None
                if cfg and cfg.get("enum"):
                    emap = {str(k): v for k, v in cfg["enum"].items()}
                out = json.dumps({"pts": pts, "enum": emap}, ensure_ascii=False)
                log(f"TRACE register {reg} column dec: {len(pts)} points [{params[0]} .. {params[1]}]")
            else:
                out = "[]"
        else:
            out = "[]"
        print(time.strftime("%H:%M:%S"), f"/data view={view} ->",
              len(out), "bytes", f"({time.time()-t0:.2f}s)")
        self._send(200, out.encode("utf-8"), "application/json; charset=utf-8")

def main():
    load_templates()
    load_cfg_formats()
    # echo the loaded configuration (console + logs\viewer.log)
    log(f"Configuration: ebusd {EBUSD_IP}:{EBSD_PORT} ({CONF_SRC})")
    log(f"Configuration: viewer port {VIEWER_PORT}, CSV {os.path.relpath(CFG_CSV, BASE)},"
        f" templates {os.path.relpath(CFG_TPLF, BASE)}")
    if not os.path.exists(DB):
        print("Database not found:", DB)
        sys.exit(1)
    server = None
    for p in range(VIEWER_PORT, VIEWER_PORT + 5):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", p), Handler)
            print(f"Viewer: http://localhost:{p}/  (Ctrl+C to stop)")
            break
        except OSError:
            continue
    if not server:
        print("Cannot open a local port (%d-%d in use). Close old viewers."
              % (VIEWER_PORT, VIEWER_PORT + 4))
        sys.exit(1)
    threading.Timer(0.5, lambda: webbrowser.open(f"http://localhost:{server.server_address[1]}/")).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")
        server.shutdown()


if __name__ == "__main__":
    main()
