# -*- coding: utf-8 -*-
"""Multi-format decoding: raw columns (dump convention), full telegrams
(field by field, ebusd types), reply classification and display helpers."""
import re

from . import csvconfig


# ---- Raw columns (dump convention: IGN byte included in the payload) ----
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


def decode(reply):
    """Dump script variant of decode_dump: same values, dump column names
    (uch_s, *_x10 instead of uch_signed, *_div10)."""
    d = decode_dump(reply)
    return {"nn": d["nn"], "ign": d["ign"], "uch": d["uch"], "uch_s": d["uch_signed"],
            "uin_le": d["uin_le"], "uin_le_x10": d["uin_le_div10"],
            "sin_le": d["sin_le"], "sin_le_x10": d["sin_le_div10"],
            "uin_be": d["uin_be"], "uin_be_x10": d["uin_be_div10"],
            "bcd": d["bcd"], "uin3_le": d["uin3_le"], "uin3_le_x10": d["uin3_le_div10"]}


def reply_kind(reply):
    """Classifies a raw reply for the dead/no-value detection, based on the
    telegram itself (NOT on the decoded columns: old dumps written by the
    PowerShell version left them empty for some telegram lengths, e.g. 0081
    answering 020101 => nn=2, real value byte after the IGN byte).
    'val' = payload with at least one value byte, '0100' = empty answer
    (possibly repeated/stale tokens), 'none' = gap or undecodable."""
    toks = (reply or "").split()
    for t in toks:
        if len(t) >= 6 and len(t) % 2 == 0 and re.match(r"^[0-9a-f]+$", t):
            nn = int(t[:2], 16)
            if nn >= 2 and len(t) // 2 >= nn + 1:
                return "val"
    if toks and all(t == "0100" for t in toks):
        return "0100"
    return "none"


# ---- Display helpers ----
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
    s = (cfg.get("typ") or "dec") if cfg["col"] == "dec" else cfg["col"]
    if cfg.get("div") and cfg["div"] != 1:
        s += "/" + (str(int(cfg["div"])) if cfg["div"] == int(cfg["div"]) else str(cfg["div"]))
    return s


def enum_str(enum):
    """Enum value list: {0:'off',1:'on'} -> '0=off;1=on'."""
    if not enum:
        return ""
    return ";".join(f"{k}={v}" for k, v in enum.items())


# ---- Positional decoding of the main field ----
def val_from_reply(reg, reply):
    """Positional value of the main field, decoded from the telegram.
    Needed when the field follows IGN bytes: the raw column (uch...)
    in the database holds the first payload byte, not necessarily the field."""
    fields = csvconfig.CFG_FIELDS.get(reg, [])
    cfg = csvconfig.CFG_FMT.get(reg)
    if not cfg or not reply:
        return None
    idx = cfg.get("idx")
    if idx is None or idx >= len(fields):
        return None
    dec = decode_telegram(reply, fields)
    if idx < len(dec) and dec[idx].get("value") is not None:
        return dec[idx]["value"]
    return None


def num_from_reply(reg, reply):
    """NUMERIC value of the main field (before the enum label), positional decoding.
    Used by charts: c300 (IGN:1+UCH) has its value in no raw column."""
    fields = csvconfig.CFG_FIELDS.get(reg, [])
    cfg = csvconfig.CFG_FMT.get(reg)
    if not cfg or not reply or cfg.get("col") == "dec":
        return None                       # textual main fields never become chart numbers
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


def raw_mismatch_value(reg, reply, raw):
    """Returns the unscaled main value when it disagrees with an aligned raw column.

    Dump columns have fixed payload positions: UCH/BCD start at byte 0, while
    UIN/SIN/U3N start at byte 1. Fields after IGN or bits, incompatible types
    or widths, and multi-byte BCD values (different byte order in the dump)
    have no unambiguous raw-column counterpart. In those cases this returns
    None instead of reporting a misleading mismatch.
    """
    fields = csvconfig.CFG_FIELDS.get(reg, [])
    cfg = csvconfig.CFG_FMT.get(reg)
    if not cfg or not reply or raw in (None, ""):
        return None
    idx = cfg.get("idx")
    if idx is None or idx >= len(fields):
        return None
    dec = decode_telegram(reply, fields)
    if idx >= len(dec):
        return None
    field = dec[idx]
    base = field.get("base")
    offset = field.get("offset")
    size = field.get("size")
    value = field.get("base_num")
    if base is None or offset is None or size is None or value is None:
        return None

    hx = "".join(str(reply).split())
    if not re.match(r"^[0-9a-f]+$", hx) or len(hx) < 2 or len(hx) % 2:
        return None
    b = [int(hx[i:i + 2], 16) for i in range(0, len(hx), 2)]
    data_len = len(b[1:1 + b[0]])
    expected = {
        "uch": ({"UCH"}, 0, 1),
        "bcd": ({"BCD", "PIN"}, 0, data_len),
        "uin_le": ({"UIN"}, 1, 2),
        "sin_le": ({"SIN"}, 1, 2),
        "uin3_le": ({"U3N"}, 1, 3),
    }.get(cfg.get("col"))
    if expected is None:
        return None
    bases, expected_offset, expected_size = expected
    if base not in bases or offset != expected_offset or size != expected_size:
        return None
    # decode_dump joins BCD bytes in wire order, while positional BCD decoding
    # is little-endian. Only single-byte BCD values have the same meaning.
    if base == "BCD" and size != 1:
        return None
    try:
        raw_num = float(str(raw).strip())
        value_num = float(value)
    except (TypeError, ValueError):
        return None
    if abs(value_num - raw_num) < 1e-9:
        return None
    return value


def decode_telegram(reply, fields):
    """Decodes a hex telegram field by field (complex multi-value blocks).
    ebusd types (official doc): IGN = ignored data (n bytes, not bits);
    BCD:n = n BCD bytes; UIN/SIN = 2 bytes; U3N/S3N = 3 bytes; ULG/SLG = 4 bytes;
    BI0-BI7 = bits; HEX:n = n bytes as spaced hex; HTM/VTM = hh:mm;
    HDA[:3] = dd.mm.yyyy; TTM = truncated time as hh:m0."""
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
        tpl = csvconfig.CFG_TPL.get(typ)
        if tpl:
            f = {**f, "typ": tpl[2]}
            typ = f["typ"]
        m = re.match(r"^([A-Z][A-Z0-9]*)(?::(\d+))?$", typ)   # accepts D1B/BI6:2 (test_data.cpp)
        if not m:
            out.append({**f, "value": None})
            continue
        base, n = m.group(1), m.group(2)
        if bit and not re.match(r"^BI[0-7]$", base):  # byte alignment after bit fields
            pos += 1
            bit = 0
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
        elif base == "HEX":
            ln = int(n) if n else 1
        elif base in ("HTM", "VTM"):
            ln = 2                  # hours/minutes, in the order given by the type
        elif base == "HDA":
            ln = int(n) if n else 4  # HDA:3 excludes the weekday byte
            if ln not in (3, 4):
                out.append({**f, "value": None})
                continue
        elif base == "TTM":
            ln = 1                  # 6 units of 10 minutes per hour
        else:
            out.append({**f, "value": None})
            continue
        if pos + ln > len(data):
            out.append({**f, "value": None})
            continue
        chunk = data[pos:pos + ln]
        if base == "HEX":
            val = " ".join(f"{byte:02x}" for byte in chunk)
        elif base in ("HTM", "VTM"):
            hour, minute = ((chunk[0], chunk[1]) if base == "HTM"
                            else (chunk[1], chunk[0]))
            val = (f"{hour:02d}:{minute:02d}"
                   if 0xff not in chunk and hour <= 24 and minute <= 59
                   and (hour < 24 or minute == 0) else None)
        elif base == "HDA":
            day, month, year = chunk[0], chunk[1], 2000 + chunk[-1]
            val = (f"{day:02d}.{month:02d}.{year:04d}"
                   if 0xff not in chunk and 1 <= day <= 31 and 1 <= month <= 12 else None)
        elif base == "TTM":
            hour, minute = chunk[0] // 6, (chunk[0] % 6) * 10
            val = (f"{hour:02d}:{minute:02d}"
                   if chunk[0] not in (0x90, 0xff) and hour <= 24 else None)
        elif base in ("UCH", "D1C"):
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
        base_num = val       # unscaled numeric value, before dividers and enum labels
        if base in csvconfig.TEXT_TYPES:
            out.append({**f, "value": val, "raw_num": None})
            continue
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
        out.append({**f, "value": shown, "raw_num": val, "base_num": base_num,
                    "base": base, "offset": pos - ln, "size": ln})
    return out
