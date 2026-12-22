#!/usr/bin/env python3
"""
correlate_unknowns.py
=====================
Reverse-engineering helper for eBUS/BridgeNet logs (Chaffoteaux/Ariston).

Purpose
-------
ebusd logs contain both *decoded* values (temperatures, setpoints, status...)
and *unknown* telegrams whose bytes have no meaning yet. This script:

1. Parses one or more ebusd log files.
2. Builds time series for every decoded numeric value it sees
   (e.g. "received update-read broadcast z1_setpoint_temp_bcast QQ=37: 19.0").
3. Extracts every unknown telegram's data bytes as time series
   ("received unknown BC cmd: 37fe2000026047" -> bytes 60 47 at time T).
4. Correlates each unknown byte position with each decoded signal
   (Pearson correlation on aligned nearest-in-time samples).
5. Prints a ranked report: for every unknown byte position, the decoded
   signals that follow it most closely (|r| close to 1.0 = likely same
   physical quantity, possibly scaled/offset).

A strong correlation is a *hypothesis*, not a proof. Confirm it by changing
one thing at a time on the thermostat/boiler and re-running the script.

Usage
-----
    python3 correlate_unknowns.py file1.log [file2.log ...]
    python3 correlate_unknowns.py /path/to/log/directory

If an argument is a directory, every file in it (recursively) is treated as a
log file. If no argument is given, the current directory is scanned instead.

Notes
-----
* Only numeric decoded values are used (int/float, optionally signed,
  with a /10 hint when both series correlate at factor ~10).
* Broadcast frame layout: QQ ZZ PBSB NN <data...>  (NN = length byte).
  The two bytes after the length byte are treated as a "register ID"
  when they are stable for a given telegram signature.
* Correlations require at least MIN_SAMPLES matching points to be reported.

License: MIT - use freely, contribute findings back to:
https://github.com/ysard/ebusd_configuration_chaffoteaux_bridgenet
"""

import re
import sys
import os
import math
from collections import defaultdict
from datetime import datetime

# ----------------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------------

MIN_SAMPLES = 6          # minimum aligned points to report a correlation
TOP_N = 8                # best matches shown per unknown byte position
ABS_R_MIN = 0.60         # correlation strength threshold for the report
MAX_LAG_SEC = 30         # decoded value must be within N seconds of the byte

TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\.(\d{3})")

# decoded value lines, e.g.
# "... received update-read broadcast z1_setpoint_temp_bcast QQ=37: 19.0"
# "... sent poll-read boiler water_temp_in QQ=31: 36.3"
DECODED_RE = re.compile(
    r"(?:received|sent)[^:]*?\s(?:update-read |read |poll-read |write )?"
    r"([a-z][a-z0-9_]*)(?: QQ=[0-9a-f]+)?: (-?\d+(?:\.\d+)?)\s*$"
)

# unknown telegram lines, e.g. "received unknown BC cmd: 37fe2000026047"
UNKNOWN_RE = re.compile(r"received unknown (MS|BC) cmd: ([0-9a-f]+)")

# multi-value decoded lines (semicolon separated), e.g. "on;off;off" -> skipped
MULTI_SEP = ";"


def parse_ts(line):
    m = TS_RE.match(line)
    if not m:
        return None
    dt = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
    return dt.timestamp() + int(m.group(2)) / 1000.0


def parse_logs(paths):
    """Returns (decoded, unknowns, unknown_signatures)."""
    decoded = defaultdict(list)        # name -> [(t, value)]
    unknowns = defaultdict(list)       # (sig, pos) -> [(t, byte)]
    signatures = defaultdict(set)      # sig -> set of register-ids observed

    for path in paths:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                t = parse_ts(line)
                if t is None:
                    continue

                m = DECODED_RE.search(line)
                if m and MULTI_SEP not in line.rsplit(":", 1)[-1]:
                    name, raw = m.group(1), m.group(2)
                    try:
                        decoded[name].append((t, float(raw)))
                    except ValueError:
                        pass
                    continue

                m = UNKNOWN_RE.search(line)
                if m:
                    kind, hexframe = m.group(1), m.group(2)
                    data = bytes.fromhex(hexframe)
                    if len(data) < 6:
                        continue
                    qq, zz = data[0], data[1]
                    pbsb = data[2:4].hex()
                    if kind == "BC":
                        # BC: QQ ZZ PBSB NN <payload>
                        nn = data[4]
                        payload = data[5:5 + nn]
                        regid = payload[0:2].hex() if len(payload) >= 2 else ""
                        sig = f"BC QQ={qq:02x} PBSB={pbsb} ID~{regid}"
                    else:
                        # MS: QQ ZZ PBSB IDNN <master data> / response part handled coarsely
                        regid = data[4:6].hex()
                        payload = data[6:]
                        sig = f"MS QQ={qq:02x} ZZ={zz:02x} PBSB={pbsb} ID={regid}"
                    signatures[sig].add(regid)
                    for pos, b in enumerate(payload):
                        unknowns[(sig, pos)].append((t, b))
    return decoded, unknowns, signatures


def pearson(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx == 0 or vy == 0:
        return None
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    return cov / math.sqrt(vx * vy)


def align(series_a, series_b, max_lag):
    """Nearest-in-time pairing of two [(t,v)] series (b sampled at a's times)."""
    out_x, out_y = [], []
    j = 0
    for ta, va in series_a:
        while j + 1 < len(series_b) and series_b[j + 1][0] <= ta:
            j += 1
        tb, vb = series_b[j]
        if abs(ta - tb) <= max_lag:
            out_x.append(va)
            out_y.append(vb)
    return out_x, out_y


def main():
    # Collect log files: explicit paths, or directories scanned recursively.
    args = sys.argv[1:] or ["."]
    paths = []
    for arg in args:
        if os.path.isdir(arg):
            for root, _dirs, files in os.walk(arg):
                for name in files:
                    paths.append(os.path.join(root, name))
        else:
            paths.append(arg)
    if not paths:
        print("No log files found.")
        sys.exit(1)
    print(f"Reading {len(paths)} file(s)...")
    decoded, unknowns, signatures = parse_logs(paths)

    print(f"Parsed logs: decoded signals: {len(decoded)}, "
          f"unknown signatures: {len(set(s for s, _ in unknowns))}\n")

    for sig in sorted(set(s for s, _ in unknowns)):
        positions = sorted(p for s, p in unknowns if s == sig)
        print(f"\n=== {sig} ===")
        for pos in positions:
            series = unknowns[(sig, pos)]
            if len(series) < MIN_SAMPLES:
                continue
            # constant byte -> just report it
            vals = {v for _, v in series}
            if len(vals) == 1:
                print(f"  byte[{pos}] = 0x{vals.pop():02x} (constant, "
                      f"{len(series)} samples)")
                continue
            results = []
            for name, dseries in decoded.items():
                if len(dseries) < MIN_SAMPLES:
                    continue
                xs, ys = align(series, dseries, MAX_LAG_SEC)
                if len(xs) < MIN_SAMPLES:
                    continue
                r = pearson(xs, ys)
                if r is None:
                    continue
                results.append((abs(r), r, name, len(xs)))
            results.sort(reverse=True)
            shown = 0
            for absr, r, name, n in results:
                if absr < ABS_R_MIN or shown >= TOP_N:
                    break
                hint = ""
                if absr > 0.97:
                    hint = "  <-- VERY strong: likely the same quantity"
                print(f"  byte[{pos}]: r={r:+.3f} vs {name} "
                      f"(n={n}){hint}")
                shown += 1
            if shown == 0:
                uniq = " ".join(f"{v:02x}" for v in sorted(vals)[:8])
                print(f"  byte[{pos}] values: {uniq} ... (no strong match)")

    print("\nTips:")
    print("* r > +0.97 or < -0.97 with a stable offset => probable match;")
    print("  check for /10 scaling (ebusd divider) or sign (SIN vs UCH).")
    print("* Confirm any hypothesis by changing ONE setting at a time on")
    print("  the thermostat/boiler and re-running on the new log.")


if __name__ == "__main__":
    main()
