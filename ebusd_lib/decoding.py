# -*- coding: utf-8 -*-
"""Multi-format decoding: raw columns (dump convention), full telegrams
(field by field, ebusd types), reply classification and display helpers."""
import re

from . import csvconfig, datatypes


# ---- Raw columns (dump convention: IGN byte included in the payload) ----
def decode_dump(reply, ignore_first=False):
    """Multi-format decoding using the dump convention (IGN byte included).
    Returns a dict with the generic raw conversions (empty strings if invalid).
    SIN BE is derived for analysis views; it is not a database column.
    With ignore_first=True, every generic conversion behaves as if the first
    payload byte were an IGN:1 status byte; nn and ign still describe the input."""
    cols = ["nn", "ign", "uch", "uch_signed", "bcd", "uin_le", "uin_le_div10",
            "sin_le", "sin_le_div10", "uin_be", "uin_be_div10",
            "sin_be", "sin_be_div10", "uin3_le", "uin3_le_div10"]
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
    data = b[1:1 + nn]                    # IGN byte included (dump convention)
    if ignore_first:
        # Generic equivalents of IGN:1 + value: single-byte values and BCD start
        # after the status byte; multi-byte values use the remaining bytes from
        # their first byte, exactly like positional IGN:1 + UIN/U3N decoding.
        value_data = data[1:]
        if not value_data:
            return out
        out["uch"] = str(value_data[0])
        out["uch_signed"] = str(value_data[0] - 256 if value_data[0] > 127 else value_data[0])
        if all((x >> 4) <= 9 and (x & 15) <= 9 for x in value_data):
            out["bcd"] = str(int("".join(f"{x:02d}" for x in value_data)))
        if len(value_data) >= 2:
            lo, hi = value_data[0], value_data[1]
            u = lo + hi * 256
            out["uin_le"], out["uin_le_div10"] = str(u), f"{u / 10:g}"
            s = u - 65536 if u > 32767 else u
            out["sin_le"], out["sin_le_div10"] = str(s), f"{s / 10:g}"
            ub = lo * 256 + hi
            out["uin_be"], out["uin_be_div10"] = str(ub), f"{ub / 10:g}"
            sb = ub - 65536 if ub > 32767 else ub
            out["sin_be"], out["sin_be_div10"] = str(sb), f"{sb / 10:g}"
        if len(value_data) >= 3:
            u3 = value_data[0] + value_data[1] * 256 + value_data[2] * 65536
            out["uin3_le"], out["uin3_le_div10"] = str(u3), f"{u3 / 10:g}"
        return out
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
        sb = ub - 65536 if ub > 32767 else ub
        out["sin_be"], out["sin_be_div10"] = str(sb), f"{sb / 10:g}"
    if nn >= 4:
        u3 = data[1] + data[2] * 256 + data[3] * 65536
        out["uin3_le"], out["uin3_le_div10"] = str(u3), f"{u3 / 10:g}"
    return out


def decode(reply, ignore_first=False):
    """Dump script variant of the stored decode_dump values, with dump column
    names (uch_s, *_x10 instead of uch_signed, *_div10). Analysis-only SIN BE
    is intentionally not added to the dump schema."""
    d = decode_dump(reply, ignore_first=ignore_first)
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
RIGHT_ALIGNABLE_BASES = frozenset({
    "UCH", "SCH", "D1B", "D1C", "UIN", "SIN", "U3N", "S3N",
    "ULG", "SLG", "FLT", "D2B", "D2C",
})


def _complete_payload(reply):
    """Return a strict NN + payload byte sequence, or None."""
    try:
        raw = bytes.fromhex(str(reply).replace(" ", ""))
    except (TypeError, ValueError):
        return None
    if len(raw) < 2 or len(raw) != raw[0] + 1:
        return None
    return raw


def decode_telegram(reply, fields, reg=None):
    """Decode positionally, with a narrow right-aligned fallback.

    The fallback is limited to the main field of a broadcast-only register
    whose definition has exactly one trailing status byte. All other fields
    and callers without a register keep the historical left alignment.
    """
    dec = _decode_telegram_positional(reply, fields)
    if reg is None:
        return dec
    cfg = csvconfig.CFG_FMT.get(reg)
    if not cfg or not csvconfig.right_aligned_fallback_allowed(reg):
        return dec
    idx = cfg.get("idx")
    if idx is None or idx >= len(dec):
        return dec
    original = dec[idx]
    base = str(original.get("base") or "").upper()
    if base not in RIGHT_ALIGNABLE_BASES or original.get("offset") != 0:
        return dec
    raw = _complete_payload(reply)
    size = original.get("size")
    if raw is None or size is None or len(raw) != size + 2:
        return dec
    # NN covers the value bytes: drop the leading status byte, keep NN = size.
    synthetic = bytes([size]) + raw[-size:]
    aligned = _decode_telegram_positional(synthetic.hex(), [cfg])
    if not aligned or aligned[0].get("error"):
        return dec
    aligned[0]["right_aligned"] = True
    dec[idx] = aligned[0]
    return dec


def main_field_from_reply(reg, reply):
    """Return ``(main field, right_aligned)`` for one register reply.

    Normal decoding stays positional. The restricted right-aligned fallback is
    applied by decode_telegram only for broadcast-only definitions with no r
    definition, a fixed-width numeric main field at offset zero, and exactly one
    extra payload byte.
    """
    fields = csvconfig.CFG_FIELDS.get(reg, [])
    cfg = csvconfig.CFG_FMT.get(reg)
    if not cfg or not reply:
        return None, False
    idx = cfg.get("idx")
    if idx is None or idx >= len(fields):
        return None, False
    dec = decode_telegram(reply, fields, reg=reg)
    if idx >= len(dec):
        return None, False
    field = dec[idx]
    return field, bool(field.get("right_aligned"))


def val_from_reply(reg, reply):
    """Value of the main field, with the guarded broadcast-only fallback."""
    field, _right_aligned = main_field_from_reply(reg, reply)
    if field is not None and field.get("value") is not None:
        return field["value"]
    return None


def num_from_reply(reg, reply):
    """Numeric main value used by charts, before any enum label."""
    cfg = csvconfig.CFG_FMT.get(reg)
    if not cfg or not reply or cfg.get("col") == "dec":
        return None                       # textual main fields never become chart numbers
    field, _right_aligned = main_field_from_reply(reg, reply)
    if field is not None:
        v = field.get("raw_num")
        if v is not None:
            return v
        lbl = field.get("value")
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
    cfg = csvconfig.CFG_FMT.get(reg)
    if not cfg or not reply or raw in (None, ""):
        return None
    field, right_aligned = main_field_from_reply(reg, reply)
    if field is None or right_aligned:
        return None                       # raw dump columns use another alignment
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


def _decode_telegram_positional(reply, fields):
    """Decode fields positionally; all value conversions come from datatypes.

    This function owns only telegram alignment (NN payload, IGN and shared bit
    bytes). Type widths, endianness, dividers, replacement values and date/time
    conversions are centralized in ebusd_lib/datatypes.py.
    """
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
        # Template types use the template's base type.
        tpl = csvconfig.CFG_TPL.get(typ)
        if tpl:
            f = {**f, "typ": tpl[2]}
            typ = f["typ"]
        m = re.match(r"^([A-Z][A-Z0-9]*)(?::(\d+))?$", typ)
        if not m:
            out.append({**f, "value": None})
            continue
        base, n = m.group(1), m.group(2)
        length = int(n) if n else None
        if bit and not re.match(r"^BI[0-7]$", base):
            # Any non-bit field after a partial bit field starts at next byte.
            pos += 1
            bit = 0
        if base == "IGN":
            spec = datatypes.resolve_type(base, length)
            ln = spec.size if spec is not None and spec.size is not None else 1
            if spec is None or pos + ln > len(data):
                out.append({**f, "value": None})
                continue
            out.append({**f, "value": None})
            pos += ln
            bit = 0
            continue
        if re.match(r"^BI[0-7]$", base):
            spec = datatypes.resolve_type(base, length)
            if spec is None or pos >= len(data):
                out.append({**f, "value": None})
                continue
            converted = datatypes.decode_spec(
                spec, bytes([data[pos]]), convention="project")
            val = converted["value"] if not converted["error"] else None
            out.append({**f, "value": val})
            if spec.first_bit + spec.bit_count >= 8:
                pos += 1
                bit = 0
            else:
                bit = 1               # next bit field shares this byte
            continue

        spec = datatypes.resolve_type(base, length)
        if spec is None or spec.size is None:
            out.append({**f, "value": None})
            continue
        ln = spec.size
        if pos + ln > len(data):
            out.append({**f, "value": None})
            continue
        chunk = data[pos:pos + ln]
        converted = datatypes.decode_spec(
            spec, bytes(chunk), convention="project")
        pos += ln
        val = converted["value"] if not converted["error"] else None
        base_num = converted.get("value")
        if spec.family != "number":
            out.append({**f, "value": val, "raw_num": None,
                        "base": base, "offset": pos - ln, "size": ln})
            continue
        # Optional CSV divider, after the type's own internal divider.
        if val is not None and f.get("div"):
            if f["div"] > 1:
                val = val / f["div"]
            elif f["div"] < 0:
                val = val * (-f["div"])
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
