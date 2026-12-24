# -*- coding: utf-8 -*-
"""Config CSV + templates parsing -> register field definitions.

- CFG_FMT[register]:   main displayable field {col, div, unit, enum}
- CFG_FIELDS[register]: ALL CSV fields [{name, part, typ, div, unit, col, enum}...]
- CFG_NAME[register]:   circuit.name (csv_id, like the dump)
- CFG_TPL[template]:    (base column, {value: label}, base type)
- CFG_LINES[register]:  selected active source CSV row (exact r priority), kept for exact restitution
- CFG_KINDS[register]:  all active definition kinds (r, r1...r9, b, w...)
Loaded by load_all() at viewer/dump startup (nothing is read at import).
"""
import re

from . import config, datatypes
from .logutil import log

CFG_FMT = {}
CFG_FIELDS = {}
CFG_NAME = {}
CFG_TPL = {}
CFG_LINES = {}
CFG_KINDS = {}
# Textual ebusd fields are decoded positionally; they have no raw SQL column.
TEXT_TYPES = {"HEX", "HDA", "HTM", "VTM", "TTM"}
# ebusd units -> displayable symbol (normalized at parsing, reused everywhere)
UNIT_MAP = {"pct": "%", "percent": "%", "degree": "°C", "seconds": "s", "minutes": "min",
            "hours": "h", "kwh": "kWh", "wh": "Wh", "kw": "kW", "w": "W", "bar": "bar",
            "lmin": "l/min", "m3h": "m³/h", "celsius": "°C", "fahrenheit": "°F",
            "ubar": "µbar", "mbar": "mbar", "bar_abs": "bar"}


def unit_disp(u):
    """Normalizes an ebusd unit into a readable symbol (pct -> %)."""
    u = (u or "").strip()
    return UNIT_MAP.get(u.lower(), u)


def _is_read_kind(kind):
    return re.fullmatch(r"r[1-9]?", (kind or "").lower()) is not None


def right_aligned_fallback_allowed(reg):
    """Whether reg has a selected broadcast format and no explicit read definition.

    The metadata is intentionally required: manually assembled test formats do
    not opt in unless their source rows and definition kinds are also supplied.
    """
    source_kind = CFG_LINES.get(reg, "").split(",", 1)[0].strip().lower()
    kinds = CFG_KINDS.get(reg, set())
    return (source_kind == "b" and bool(kinds)
            and not any(_is_read_kind(kind) for kind in kinds))


def load_templates(target=None):
    """_templates.csv file: name, type, values "0=off;1=on"."""
    templates = CFG_TPL if target is None else target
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
                    templates[name] = (col, m, typ)   # (base column, {value: label}, base type)
        if templates:
            log(f"Templates loaded: {len(templates)} ({', '.join(sorted(templates)[:8])}...)")
    except OSError as e:
        log(f"WARNING: templates file unreadable ({config.CFG_TPLF}): {e}")
        return False
    return True


def load_cfg_formats(templates=None, formats=None, field_map=None, names=None, lines=None,
                     kinds=None):
    """Config CSV (register in column 7, fields in blocks of 6 columns)."""
    templates = CFG_TPL if templates is None else templates
    formats = CFG_FMT if formats is None else formats
    fields_by_reg = CFG_FIELDS if field_map is None else field_map
    names = CFG_NAME if names is None else names
    lines = CFG_LINES if lines is None else lines
    kinds = CFG_KINDS if kinds is None else kinds
    # The exact r definition wins over earlier b/w/other rows. Numbered read
    # variants (r1...r9) and all other kinds keep the historical file order.
    selected_kinds = {reg: line.split(",", 1)[0].strip().lower()
                      for reg, line in lines.items()}
    rx_id = config.RX_ID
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
                kind = (c[0] or "").strip().lower()
                kinds.setdefault(reg, set()).add(kind)
                if reg not in names and len(c) > 2 and (c[1] or c[2]):
                    names[reg] = (c[1] or "") + "." + (c[2] or "")
                already_defined = reg in fields_by_reg
                replace_with_r = (already_defined and kind == "r"
                                  and selected_kinds.get(reg) != "r")
                if already_defined and not replace_with_r:
                    continue
                if replace_with_r:
                    # Replace all display metadata from the former definition.
                    formats.pop(reg, None)
                    if len(c) > 2 and (c[1] or c[2]):
                        names[reg] = (c[1] or "") + "." + (c[2] or "")
                selected_kinds[reg] = kind
                lines[reg] = line.rstrip("\r\n")  # first row wins, except exact r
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
                        elif (datatypes.resolve_type(base) is not None
                              and datatypes.resolve_type(base).family in ("string", "datetime", "number")):
                            fld["col"] = "dec"  # positional value, not a raw SQL column
                        # IGN = ignored data: no value, never displayed
                    else:
                        # templates (onoff, boiler_status...) possibly separated by ;
                        for p2 in [t for t in typ.split(";") if t.strip()]:
                            if p2 in templates:
                                col, tplmap, _tt = templates[p2]
                                fld["col"], fld["enum"] = col, tplmap
                                break
                    fields.append(fld)
                    fld["idx"] = len(fields) - 1
                    # main displayable field: first value field, else template, else IGN
                    if reg not in formats:
                        if fld["col"] and fld["enum"]:
                            formats[reg] = fld
                        elif (fld["col"] in ("uch", "bcd", "uin_le", "sin_le", "dec")
                              and m and m.group(1) != "IGN"):
                            formats[reg] = fld
                fields_by_reg[reg] = fields
                if reg not in formats and fallback:
                    formats[reg] = fallback
    except OSError as e:
        log(f"WARNING: config CSV unreadable ({config.CFG_CSV}): {e}")
        return False
    if formats:
        log(f"Config CSV: {config.CFG_CSV}")
        n_enum = sum(1 for v in formats.values() if v["enum"])
        log(f"Formats loaded: {len(formats)} registers, {n_enum} with template labels")
    return True


def load_all():
    """Loads fresh templates then formats, and swaps them in only on success.

    Returns False when a file cannot be read, keeping the previous configuration
    available to the viewer. Templates are referenced by field types, so both
    files are parsed into temporary dictionaries before any global is replaced.
    """
    global CFG_FMT, CFG_FIELDS, CFG_NAME, CFG_TPL, CFG_LINES, CFG_KINDS
    templates = {}
    if not load_templates(templates):
        return False
    formats, field_map, names, lines, kinds = {}, {}, {}, {}, {}
    if not load_cfg_formats(templates, formats, field_map, names, lines, kinds):
        return False
    CFG_FMT = formats
    CFG_FIELDS = field_map
    CFG_NAME = names
    CFG_TPL = templates
    CFG_LINES = lines
    CFG_KINDS = kinds
    return True
