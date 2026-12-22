# -*- coding: utf-8 -*-
"""Config CSV + templates parsing -> register field definitions.

- CFG_FMT[register]:   main displayable field {col, div, unit, enum}
- CFG_FIELDS[register]: ALL CSV fields [{name, part, typ, div, unit, col, enum}...]
- CFG_NAME[register]:   circuit.name (csv_id, like the dump)
- CFG_TPL[template]:    (base column, {value: label}, base type)
Loaded by load_all() at viewer/dump startup (nothing is read at import).
"""
import re

from . import config
from .logutil import log

CFG_FMT = {}
CFG_FIELDS = {}
CFG_NAME = {}
CFG_TPL = {}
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
        with open(config.CFG_TPLF, encoding="utf-8", errors="replace") as f:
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
        log(f"WARNING: templates file unreadable ({config.CFG_TPLF}): {e}")


def load_cfg_formats():
    """Config CSV (register in column 7, fields in blocks of 6 columns)."""
    rx_id = re.compile(r"^[0-9a-f]{4}$")
    rx_typ = re.compile(r"^([A-Z][A-Z0-9]*)(:\d+)?$")
    rx_inline_enum = re.compile(r"^(\d+=[^;=]+)(;\d+=[^;=]+)*;?$")   # 0=off;1=on (inline values)
    type_map = {"UCH": "uch", "BCD": "bcd", "IGN": "uch"}
    try:
        with open(config.CFG_CSV, encoding="utf-8", errors="replace") as f:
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
        log(f"WARNING: config CSV unreadable ({config.CFG_CSV}): {e}")
        return
    if CFG_FMT:
        log(f"Config CSV: {config.CFG_CSV}")
        n_enum = sum(1 for v in CFG_FMT.values() if v["enum"])
        log(f"Formats loaded: {len(CFG_FMT)} registers, {n_enum} with template labels")


def load_all():
    """Loads templates then formats (templates are referenced by field types)."""
    load_templates()
    load_cfg_formats()
