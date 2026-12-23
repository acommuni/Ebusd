# -*- coding: utf-8 -*-
"""Lists and cleans the communication errors stored in the mesures table.

Matched rows: erreur column non-empty OR reply starting with ERR
(e.g. "ERR: no signal" returned by ebusd when the bus has no signal).

Usage:
  python clean_errors.py                       list the errors (nothing deleted)
  python clean_errors.py --from 2026-12-23     restrict to a period (prefix match)
  python clean_errors.py --clean               delete them (confirmation asked,
                                               a CSV backup is written first)
  python clean_errors.py --clean --yes         delete without confirmation
  python clean_errors.py --clean --dry-run     show what would be deleted
"""
import argparse
import csv
import datetime
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ebusd_lib.paths import DB, LOGDIR  # noqa: E402

WHERE = "(coalesce(erreur,'') <> '' OR coalesce(reply,'') LIKE 'ERR%')"


def main():
    ap = argparse.ArgumentParser(description="List/clean communication errors")
    ap.add_argument("--clean", action="store_true", help="delete the matched rows")
    ap.add_argument("--yes", action="store_true", help="no confirmation with --clean")
    ap.add_argument("--dry-run", action="store_true", help="show, do not delete")
    ap.add_argument("--from", dest="frm", default="", help="start timestamp prefix (YYYY-MM-DD...)")
    ap.add_argument("--to", dest="to", default="", help="end timestamp prefix")
    ap.add_argument("--backup", default="", help="backup CSV path (default: logs/clean_errors_<stamp>.csv)")
    a = ap.parse_args()

    conds = [WHERE]
    params = []
    if a.frm:
        conds.append("timestamp >= ?")
        params.append(a.frm)
    if a.to:
        conds.append("timestamp <= ?")
        params.append(a.to + "~")   # prefix: '~' sorts after any time suffix
    where = " AND ".join(conds)

    con = sqlite3.connect(DB, timeout=10)
    con.row_factory = sqlite3.Row
    total = con.execute(f"SELECT COUNT(*) n FROM mesures WHERE {where}", params).fetchone()["n"]
    print(f"Database: {DB}")
    print(f"Matched communication errors: {total}")
    if not total:
        con.close()
        return

    print("\nBy error message:")
    for r in con.execute(
            "SELECT coalesce(nullif(erreur,''), reply) msg, COUNT(*) n,"
            " MIN(timestamp) mn, MAX(timestamp) mx FROM mesures"
            f" WHERE {where} GROUP BY msg ORDER BY n DESC", params):
        print(f"  {r['n']:6d}  {r['msg']!r}  [{r['mn']} .. {r['mx']}]")
    print("\nTop registers:")
    for r in con.execute(
            "SELECT register, COUNT(*) n FROM mesures"
            f" WHERE {where} GROUP BY register ORDER BY n DESC LIMIT 15", params):
        print(f"  {r['register']}  {r['n']}")

    if not a.clean:
        print("\nNothing deleted. Use --clean to remove these rows (backup CSV first).")
        con.close()
        return

    rows = con.execute(
        "SELECT rowid, register, timestamp, reply, erreur FROM mesures"
        f" WHERE {where} ORDER BY timestamp", params).fetchall()
    if a.dry_run:
        print(f"\n[dry-run] {len(rows)} rows would be deleted, nothing done.")
        con.close()
        return
    if not a.yes:
        ans = input(f"Delete {len(rows)} rows? A CSV backup is written first. [y/N] ").strip().lower()
        if ans not in ("y", "yes", "o", "oui"):
            print("Aborted, nothing deleted.")
            con.close()
            return

    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    bpath = a.backup or os.path.join(LOGDIR, f"clean_errors_{stamp}.csv")
    os.makedirs(os.path.dirname(bpath) or ".", exist_ok=True)
    with open(bpath, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["register", "timestamp", "reply", "erreur"])
        for r in rows:
            w.writerow([r["register"], r["timestamp"], r["reply"], r["erreur"]])
    print(f"Backup written: {bpath} ({len(rows)} rows)")

    cur = con.execute(f"DELETE FROM mesures WHERE {where}", params)
    con.commit()
    print(f"Deleted {cur.rowcount} rows.")
    con.close()


if __name__ == "__main__":
    main()
