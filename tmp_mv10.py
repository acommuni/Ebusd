# -*- coding: utf-8 -*-
"""One-shot: registers ~0 before 23:57, ~10 in between, back to ~0 after ~00:16.
Run: python tmp_mv10.py
"""
import sys, sqlite3

BASE = r"E:\Programmation\Workspace\Ebusd"
sys.path.insert(0, BASE)
from ebusd_lib import csvconfig, config  # noqa: E402
from ebusd_lib.decoding import fmt_display  # noqa: E402

csvconfig.load_all()
con = sqlite3.connect(config.DB)
con.row_factory = sqlite3.Row

VALCOLS = ["uch", "bcd", "uin_le", "uin_le_div10", "sin_le_div10",
           "uin_be_div10", "uin3_le_div10"]

rows = con.execute(
    "SELECT register, csv_id, timestamp, reply, " + ",".join(VALCOLS) +
    " FROM mesures WHERE timestamp >= '2026-12-22 22:00:00'"
    " AND timestamp <= '2026-12-23 01:00:00'"
    " AND (erreur IS NULL OR erreur = '')"
    " ORDER BY register, csv_id, timestamp").fetchall()

series = {}   # (reg, csv) -> [(ts, [values])]
for r in rows:
    cfg = csvconfig.CFG_FMT.get(r["register"])
    vals = []
    if cfg and cfg["col"] in VALCOLS:
        d = fmt_display(cfg, r[cfg["col"]])
        try:
            vals.append(float(d))
        except (ValueError, TypeError):
            pass
    else:
        for c in VALCOLS:
            raw = r[c]
            if raw in (None, ""):
                continue
            try:
                f = float(str(raw).strip())
            except ValueError:
                continue
            vals.extend([f, f / 10.0, f / 100.0])
    if vals:
        series.setdefault((r["register"], r["csv_id"]), []).append(
            (r["timestamp"], vals))

def near(v, t, tol=0.55):
    return abs(v - t) <= tol

def iszero(v):
    return abs(v) <= 0.05

hits = []
for (reg, cid), pts in series.items():
    pre = [v for ts, vs in pts if ts < "2026-12-22 23:57:00" for v in vs]
    mid = [v for ts, vs in pts if "2026-12-22 23:55:00" <= ts <= "2026-12-23 00:17:00" for v in vs]
    post = [v for ts, vs in pts if ts >= "2026-12-23 00:16:00" for v in vs]
    if any(iszero(v) for v in pre) and any(near(v, 10) for v in mid) \
            and any(iszero(v) for v in post):
        cfg = csvconfig.CFG_FMT.get(reg)
        detail = [(ts, [v for v in vs if iszero(v) or near(v, 10)][:3])
                  for ts, vs in pts
                  if any(iszero(v) or near(v, 10) for v in vs)]
        hits.append((reg, cid,
                     (cfg or {}).get("col", "?"),
                     (cfg or {}).get("unit", ""),
                     detail))

print(f"{len(hits)} register(s) match the 0 -> ~10 -> 0 pattern:")
for reg, cid, col, unit, detail in sorted(hits):
    print(f"\n{reg}  {cid}  (fmt col {col} {unit})")
    for ts, vs in detail:
        print(f"  {ts}  {vs}")

con.close()
