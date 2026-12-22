# -*- coding: utf-8 -*-
"""Decoding test suite, inspired by the official ebusd tests.

Vector source: src/lib/ebus/test/test_data.cpp (commit 38db2d2) of john30/ebusd.
Each ebusd vector is a master telegram "10feffff NN data..."; here we
keep the project convention: reply = "NN data" (NN then payload).

Two test families:
  1. decode_telegram: field by field, compared with the expected ebusd value.
  2. decode_dump: raw columns nn/ign/uch/bcd/uin_le... (dump convention).

The intentional gaps with ebusd (replacement values displayed raw
instead of "-", non-Mira-CSV types unsupported) are marked as such and
counted separately as "documented gaps".

Usage: test_decode.bat (or: python test_decode.py)
"""

import ast
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def load_funcs():
    """Extracts decode_dump and decode_telegram from viewer.py without starting the server."""
    path = os.path.join(HERE, "viewer.py")
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    wanted = {"decode_dump", "decode_telegram"}
    body = [n for n in tree.body
            if isinstance(n, ast.FunctionDef) and n.name in wanted]
    missing = wanted - {n.name for n in body}
    if missing:
        raise RuntimeError("functions not found in viewer.py: " + ", ".join(missing))
    ns = {"re": re}
    exec(compile(ast.Module(body=body, type_ignores=[]), path, "exec"), ns)
    return ns


# ---- Vectors taken from test_data.cpp (downloaded as-is from ebusd) ----
# (label, ebusd type, divider, "NN+data" reply, expected ebusd value, documented gap)
VEC = [
    # UCH (uch / u1l)
    ("uch 38",            "UCH", None, "0126", 38, None),
    ("uch 0",             "UCH", None, "0100", 0, None),
    ("uch 254",           "UCH", None, "01fe", 254, None),
    ("uch replacement",  "UCH", None, "01ff", 255, "ebusd displays '-' ; raw by project convention"),
    ("uch/10",            "UCH", 10,   "0126", 3.8, None),
    ("uch x10 (div<0)",   "UCH", -10,  "0126", 380, None),
    # SCH (sch / s1l)
    ("sch -90",           "SCH", None, "01a6", -90, None),
    ("sch 0",             "SCH", None, "0100", 0, None),
    ("sch -1",            "SCH", None, "01ff", -1, None),
    ("sch -127",          "SCH", None, "0181", -127, None),
    ("sch 127",           "SCH", None, "017f", 127, None),
    ("sch/10",            "SCH", 10,   "01a6", -9.0, None),
    # D1B / D1C (1 byte, internal divider 2 for D1C)
    ("d1b -90",           "D1B", None, "01a6", -90, None),
    ("d1c 19.5",          "D1C", None, "0127", 19.5, None),
    ("d1c 100.0",         "D1C", None, "01c8", 100.0, None),
    # UIN (uin / u2l): little-endian
    ("uin 38",            "UIN", None, "022600", 38, None),
    ("uin 0",             "UIN", None, "020000", 0, None),
    ("uin 65534",         "UIN", None, "02feff", 65534, None),
    ("uin replacement",  "UIN", None, "02ffff", 65535, "ebusd displays '-' ; raw by project convention"),
    ("uin/10",            "UIN", 10,   "022600", 3.8, None),
    ("uin x10 (div<0)",   "UIN", -10,  "022600", 380, None),
    # SIN (sin / s2l): little-endian, two.s complement
    ("sin -90",           "SIN", None, "02a6ff", -90, None),
    ("sin 0",             "SIN", None, "020000", 0, None),
    ("sin -1",            "SIN", None, "02ffff", -1, None),
    ("sin -32767",        "SIN", None, "020180", -32767, None),
    ("sin 32767",         "SIN", None, "02ff7f", 32767, None),
    ("sin/10",            "SIN", 10,   "02a6ff", -9.0, None),
    # BCD: little-endian (26 01 -> 126), decimal nibbles
    ("bcd 26",            "BCD", None, "0126", 26, None),
    ("bcd 0",             "BCD", None, "0100", 0, None),
    ("bcd 99",            "BCD", None, "0199", 99, None),
    ("bcd:1 26",          "BCD:1", None, "0126", 26, None),
    ("bcd:2 126",         "BCD:2", None, "022601", 126, None),
    ("bcd:2 9999",        "BCD:2", None, "029999", 9999, None),
    ("bcd:3 12346",       "BCD:3", None, "03462301", 12346, None),
    ("bcd:4 1234567",     "BCD:4", None, "0467452301", 1234567, None),
    ("bcd invalid nibble", "BCD", None, "01ff", 165, "ebusd displays '-' ; raw by project convention"),
    # HCD: little-endian, hex value of the byte
    ("hcd:1 26",          "HCD:1", None, "011a", 26, None),
    ("hcd:2 126",         "HCD:2", None, "021a01", 126, None),
    ("hcd:3 12346",       "HCD:3", None, "032e1701", 12346, None),
    # PIN: big-endian BCD (1234 from bytes "12 34")
    ("pin 1234",          "PIN", None, "021234", 1234, None),
    ("pin 9999",          "PIN", None, "029999", 9999, None),
    # U3N/S3N (3 bytes little-endian, S3N signed two.s complement) - Mira CSV types
    ("u3n 38",            "U3N", None, "03260000", 38, None),
    ("u3n 0",             "U3N", None, "03000000", 0, None),
    ("u3n 16777214",      "U3N", None, "03feffff", 16777214, None),
    ("u3n replacement",  "U3N", None, "03ffffff", 16777215, "ebusd displays '-' ; raw by project convention"),
    ("u3n/10",            "U3N", 10,   "03260000", 3.8, None),
    ("s3n -90",           "S3N", None, "03a6ffff", -90, None),
    ("s3n 0",             "S3N", None, "03000000", 0, None),
    ("s3n -1",            "S3N", None, "03ffffff", -1, None),
    ("s3n -8388607",      "S3N", None, "03010080", -8388607, None),
    # Bits BI0-BI7 (most significant bit of the type; suffix = number of bits)
    ("bi7=0",             "BI7", None, "015f", 0, None),
    ("bi7=1",             "BI7", None, "01df", 1, None),
    ("bi6:2 = 0b00",      "BI6:2", None, "012f", 0, None),
    ("bi6:2 = 0b10",      "BI6:2", None, "01af", 2, None),
    ("bi0:7",             "BI0:7", None, "017f", 127, None),
]

# Multi-field vectors: expected output fields (decoded value per field).
# Anchors tth/bi6:2 and ttq/bi7 from test_data.cpp + real project cases.
VEC_MULTI = [
    ("bits in a shared byte",
     "022f01", [{"typ": "BI6:2"}, {"typ": "BI0"}],
     [0, 1]),   # BI6:2 covers byte 0x2f (bits 6-7 = 00), BI0 reads bit 0 of the next byte
    ("partial bit then byte: alignment on the next byte",
     "020526", [{"typ": "BI0"}, {"typ": "UCH"}],
     [1, 38]),  # BI0 reads bit 0 of the 1st byte, UCH starts at the 2nd byte
    ("IGN then field (real registers 6847/4013)",
     "020526", [{"typ": "IGN"}, {"typ": "UCH"}],
     [None, 38]),
    ("IGN:2 padding (6475 dump_zones_9)",
     "04010226ab", [{"typ": "IGN:2"}, {"typ": "BCD"}, {"typ": "UCH"}],
     [None, 26, 171]),   # BCD of byte 0x26 -> 26
    ("field beyond data -> None",
     "0100", [{"typ": "IGN"}, {"typ": "UCH"}],
     [None, None]),
    ("BCD:2 enum (0191 heat_request_status_1)",
     "020100", [{"typ": "BCD:2", "enum": {1: "off", 2: "on"}}],
     ["off"]),   # with a value list, ebusd displays the label
    ("0191 fixed: 2 separate bytes (z1, z2), each 0=off;1=on",
     "020101", [{"typ": "BCD", "enum": {0: "off", 1: "on"}},
                {"typ": "BCD", "enum": {0: "off", 1: "on"}}],
     ["on", "on"]),
    ("0191 fixed: z2 at off",
     "020100", [{"typ": "BCD", "enum": {0: "off", 1: "on"}},
                {"typ": "BCD", "enum": {0: "off", 1: "on"}}],
     ["on", "off"]),
]

# decode_dump: real telegrams validated during the project.
VEC_DUMP = [
    # (reply, {column: expected})
    ("0301000001", {"nn": "3", "ign": "1", "uch": "1", "bcd": "10000",
                    "uin_le": "0", "uin_le_div10": "0"}),
    ("02b0a7",     {"nn": "2", "ign": "176", "uch": "176"}),   # nibble >9 and nn<3: bcd/uin empty
    ("020100",     {"nn": "2", "uch": "1", "bcd": "100"}),
    ("01ff",       {"nn": "1", "ign": "255"}),
    ("02010",      {"nn": ""}),          # odd length -> invalid (historical %4 bug)
    ("",           {"nn": ""}),
]


def eq(got, exp):
    if exp is None or got is None:
        return got is None and exp is None
    if isinstance(exp, float) or isinstance(got, float):
        try:
            return abs(float(got) - float(exp)) < 1e-9
        except (TypeError, ValueError):
            return False
    return got == exp


def main():
    ns = load_funcs()
    decode_telegram = ns["decode_telegram"]
    decode_dump = ns["decode_dump"]

    ok = bad = ecart = 0
    fails = []

    for label, typ, div, reply, exp, note in VEC:
        n = None
        m = re.match(r"^([A-Z]+)(?::(\d+))?$", typ)
        if m and m.group(2):
            n = int(m.group(2))
        fld = {"typ": typ}
        if n:
            fld["n"] = n
        if div is not None:
            fld["div"] = div
        got = decode_telegram(reply, [fld])[0]["value"]
        if eq(got, exp):
            if note:
                ecart += 1
                print(f"  [doc. gap] {label}: {got} (ebusd expected '{exp}')")
            else:
                ok += 1
        else:
            bad += 1
            fails.append(f"{label}: got {got!r}, expected {exp!r}"
                         + (f"  [documented gap: {note}]" if note else ""))

    for label, reply, fields, exps in VEC_MULTI:
        got = [f["value"] for f in decode_telegram(reply, fields)]
        if all(eq(g, e) for g, e in zip(got, exps)):
            ok += 1
        else:
            bad += 1
            fails.append(f"{label}: got {got!r}, expected {exps!r}")

    for reply, cols in VEC_DUMP:
        d = decode_dump(reply)
        badcol = {c: (d.get(c), v) for c, v in cols.items() if not eq(d.get(c), v)}
        if not badcol:
            ok += 1
        else:
            bad += 1
            fails.append(f"decode_dump {reply!r}: got {badcol}")

    print()
    for f in fails:
        print("  FAIL " + f)
    print()
    print(f"Tests: {ok} OK, {bad} failure(s), {ecart} documented gaps (project convention).")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
