# -*- coding: utf-8 -*-
"""Filter construction: SQL WHERE (viewer /data) + Excel-like value filters
(SQL dynamic filters and Python-side detail filters). All inputs are
regex-validated server side; columns are on a whitelist (SQL safety)."""
import json
import re

from . import csvconfig

# Raw columns accepted by the serie view (charts)
FMT_OK = {"uch", "bcd", "uin_le", "uin_le_div10", "sin_le", "sin_le_div10",
          "uin_be", "uin_be_div10", "uin3_le", "uin3_le_div10"}
# Value columns scanned by the value/tolerance filter
VALCOLS = ["uch", "bcd", "uin_le", "uin_le_div10", "sin_le_div10",
           "uin_be_div10", "uin3_le_div10"]
# Filterable columns (empty / non-empty)
FILT_COLS = {"csv_id", "enum", "reply", "erreur", "uch", "uch_signed", "bcd",
             "uin_le", "uin_le_div10", "sin_le", "sin_le_div10", "uin_be",
             "uin_be_div10", "uin3_le", "uin3_le_div10"}
# Dynamic filter (column + operator + value)
FILT_ALL = FILT_COLS | {"register", "timestamp"}
FILT_OPS = {"eq", "ne", "contains", "starts", "lt", "gt", "empty", "nonempty"}
# Columns of the detail history table that accept Excel-like value filters
DETAIL_FCOLS = {"timestamp", "val_dec", "unit", "reply", "uch", "uch_signed", "bcd",
                "uin_le", "uin_le_div10", "sin_le", "sin_le_div10", "uin_be",
                "uin_be_div10", "sin_be", "sin_be_div10", "uin3_le", "uin3_le_div10"}
RX_NUM = re.compile(r"^-?\d+(\.\d+)?$")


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
        regs_c = sorted(r for r, n in csvconfig.CFG_NAME.items() if n.startswith(circuit + "."))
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
