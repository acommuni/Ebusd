#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Dump des registres eBUS via ebusd, avec decodage multi-formats, en boucle.

Version Python du dump_registres.ps1 : memes sorties (CSV + SQLite), meme protocole.
Listes fusionnees : registres vivants (sweep*.csv) + registres du CSV de config
+ plages d'audit ; ou uniquement le CSV avec --csv-only.

Usage :
  python dump_registres.py                      (90 min par defaut)
  python dump_registres.py --minutes 240        (4 heures)
  python dump_registres.py --csv-only           (seulement les registres du CSV de config)
  python dump_registres.py --exclude-errors     (ignorer les registres en erreur des prochains cycles)
Ctrl+C pour arreter proprement (le cycle en cours est sauvegarde par lots de 100).
"""
import argparse
import os
from collections import Counter
import re
import socket
import sqlite3
import sys
import time
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "data", "dump_registres.sqlite")
LOGDIR = os.path.join(BASE, "logs")
RX_ID = re.compile(r"^[0-9a-f]{4}$")
RX_ENUM = re.compile(r"^(\d+=[^;=]+)(;\d+=[^;=]+)*;?$")


def log(msg):
    print(f"{datetime.now():%H:%M:%S} {msg}", flush=True)


# ---- Configuration (ebusd.conf.yaml, mini-parseur sans dependance) ----
EBUSD_IP, EBSD_PORT = "127.0.0.1", 8888   # repli sans conf ; IP reelle dans ebusd.conf.yaml
AUDIT_RANGES, CFG_CSV, DUMP_LIST = None, None, None
conf = os.path.join(BASE, "ebusd.conf.yaml")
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
                        EBSD_IP = v
                    elif k == "port":
                        EBSD_PORT = int(v)
                elif sec == "audit" and k == "ranges":
                    AUDIT_RANGES = [x.strip() for x in v.split(",") if x.strip()]
                elif sec == "csv" and k == "file":
                    CFG_CSV = os.path.join(BASE, v)
                elif sec == "dump" and k == "registers":
                    # liste explicite : "6847, 7647, 0120" (commentaires toleres)
                    DUMP_LIST = [x.strip().split()[0] for x in v.split(",")
                                 if x.strip() and RX_ID.match(x.strip().split()[0])]
if not CFG_CSV or not os.path.exists(CFG_CSV):
    CFG_CSV = os.path.join(BASE, "mira_master_20260307", "mira_c_green_custom.csv")


# ---- Decodage multi-formats (identique au PowerShell et au viewer) ----
def decode(reply):
    """Retourne un dict nn..uin3_le_div10 (chaines vides si invalide), comme le PS1."""
    cols = ["nn", "ign", "uch", "uch_s", "uin_le", "uin_le_x10",
            "sin_le", "sin_le_x10", "uin_be", "uin_be_x10", "bcd", "uin3_le", "uin3_le_x10"]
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
    data = b[1:1 + nn]                    # payload = IGN inclus (convention 3c2000)
    out["uch"] = str(data[0])
    out["uch_s"] = str(data[0] - 256 if data[0] > 127 else data[0])
    if all((x >> 4) <= 9 and (x & 15) <= 9 for x in data):
        out["bcd"] = str(int("".join(f"{x:02d}" for x in data)))
    if nn >= 3:
        lo, hi = data[1], data[2]
        u = lo + hi * 256
        out["uin_le"], out["uin_le_x10"] = str(u), f"{u / 10:g}"
        s = u - 65536 if u > 32767 else u
        out["sin_le"], out["sin_le_x10"] = str(s), f"{s / 10:g}"
        ub = lo * 256 + hi
        out["uin_be"], out["uin_be_x10"] = str(ub), f"{ub / 10:g}"
    if nn >= 4:
        u3 = data[1] + data[2] * 256 + data[3] * 65536
        out["uin3_le"], out["uin3_le_x10"] = str(u3), f"{u3 / 10:g}"
    return out


def main():
    ap = argparse.ArgumentParser(description="Dump des registres eBUS via ebusd")
    ap.add_argument("--minutes", type=float, default=90, help="duree totale en minutes (defaut 90)")
    ap.add_argument("--exclude-errors", action="store_true",
                    help="ignorer les registres en erreur des prochains cycles")
    ap.add_argument("--csv-only", action="store_true",
                    help="lire uniquement les registres definis dans le CSV de config")
    ap.add_argument("--list", action="store_true",
                    help="lire uniquement les registres de la section dump: registers: de ebusd.conf.yaml")
    ap.add_argument("--errors-only", action="store_true",
                    help="lire uniquement les registres apparus en erreur dans dump_erreurs_*.csv")
    ap.add_argument("--errors-window", type=float, default=24,
                    help="fenetre en heures des fichiers dump_erreurs consideres (defaut 24)")
    ap.add_argument("--live-only", action="store_true",
                    help="intersection des plages d'audit avec les registres ayant deja repondu "
                         "( DISTINCT dans la base : pas d'adresse morte)")
    args = ap.parse_args()

    os.makedirs(LOGDIR, exist_ok=True)
    os.makedirs(os.path.dirname(DB), exist_ok=True)

    # ---- 1. Liste des registres a lire ----
    regs = set()
    if args.errors_only:
        # registres en erreur dans dump_erreurs_*.csv sur la fenetre donnee
        cutoff = time.time() - args.errors_window * 3600
        nfiles = 0
        for fn in sorted(os.listdir(LOGDIR)):
            if not fn.startswith("dump_erreurs_"):
                continue
            p = os.path.join(LOGDIR, fn)
            try:
                if os.path.getmtime(p) < cutoff:
                    continue
            except OSError:
                continue
            nfiles += 1
            with open(p, encoding="utf-8", errors="replace") as f:
                for line in f:
                    l0 = line.split(";")[0].strip()
                    if RX_ID.match(l0):
                        regs.add(l0)
        lst = sorted(regs)
        log(f"Registres en erreur sur les dernieres {args.errors_window:g} h : {len(lst)}"
            f" ({nfiles} fichiers dump_erreurs)")
        if not lst:
            log("Aucun registre en erreur : rien a dumper.")
            sys.exit(0)
    if args.list and not args.errors_only:
        if not DUMP_LIST:
            log("ERREUR : aucune section 'dump: registers:' valide dans ebusd.conf.yaml")
            sys.exit(1)
        regs.update(DUMP_LIST)
    if not args.csv_only and not args.list and not args.errors_only and not args.live_only:
        for fname in ("sweep.csv", "resweep.csv", "sweep_old.csv"):
            p = os.path.join(BASE, "data", fname)
            if os.path.exists(p):
                with open(p, encoding="utf-8", errors="replace") as f:
                    for line in f:
                        l = line.split(",")
                        if len(l) >= 2 and RX_ID.match(l[0].strip()) and re.match(r"^[0-9a-f]+$", l[1].strip()):
                            regs.add(l[0].strip())
    known, enums = {}, {}
    if os.path.exists(CFG_CSV):
        with open(CFG_CSV, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("#") or "," not in line:
                    continue
                c = line.rstrip("\n").split(",")
                if len(c) > 7 and RX_ID.match(c[7] or ""):
                    reg = c[7]
                    # le CSV n'alimente la liste qu'en mode complet ou --csv-only
                    # (--list/--errors-only/--live-only gardent leur liste stricte,
                    #  mais conservent noms et enums)
                    if args.csv_only or (not args.list and not args.errors_only and not args.live_only):
                        regs.add(reg)
                    if reg not in known and (c[1] or c[2]):
                        known[reg] = (c[1] or "") + "." + (c[2] or "")
                    if reg not in enums:
                        for fcell in c:
                            if fcell and RX_ENUM.match(fcell.strip()):
                                em = {}
                                for p2 in fcell.strip().strip(";").split(";"):
                                    if "=" in p2:
                                        kk, vv = p2.split("=", 1)
                                        try:
                                            em[int(kk.strip())] = vv.strip()
                                        except ValueError:
                                            pass
                                if em:
                                    enums[reg] = em
                                    break
    if not args.csv_only and not args.list and not args.errors_only:
        ranges = []
        if AUDIT_RANGES:
            for rv in AUDIT_RANGES:
                p = rv.split("-")
                if len(p) == 2 and re.match(r"^[0-9a-fA-F]+$", p[0]) and re.match(r"^[0-9a-fA-F]+$", p[1]):
                    ranges.append((int(p[0], 16), int(p[1], 16)))
        if not ranges:
            ranges = [(0x0000, 0x0fff), (0x4000, 0x4fff), (0x5000, 0x5fff),
                      (0x6000, 0x6fff), (0x7000, 0x7fff)]
        ranges_regs = {f"{r:04x}" for lo, hi in ranges for r in range(lo, hi + 1)}
        if args.live_only:
            # intersection plages d'audit x registres ayant deja repondu (base SQLite)
            if not os.path.exists(DB):
                log(f"ERREUR : base absente ({DB}), lancez d'abord un dump complet.")
                sys.exit(1)
            try:
                lcon = sqlite3.connect(DB, timeout=10)
                live = {row[0] for row in lcon.execute(
                    "SELECT DISTINCT register FROM mesures WHERE erreur IS NULL OR erreur = ''")}
                lcon.close()
            except sqlite3.Error as e:
                log(f"ERREUR : lecture de la base impossible ({e})")
                sys.exit(1)
            inter = live & ranges_regs
            log(f"Registres ayant deja repondu : {len(live)} | dans les plages d'audit : {len(inter)}")
            regs |= inter
        else:
            regs |= ranges_regs
    lst = sorted(regs)
    log(f"Configuration : ebusd {EBUSD_IP}:{EBSD_PORT}")
    log(f"CSV de config : {CFG_CSV}")
    log(f"Registres a lire : {len(lst)}"
        + (" (liste explicite ebusd.conf.yaml)" if args.list
           else " (CSV uniquement)" if args.csv_only else ""))

    # ---- 2. Base SQLite (module stdlib, cohabitation WAL avec le viewer) ----
    con = sqlite3.connect(DB, timeout=15)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE IF NOT EXISTS mesures (register TEXT,timestamp TEXT,reply TEXT,"
               "csv_id TEXT,enum TEXT,nn TEXT,ign TEXT,uch TEXT,uch_signed TEXT,uin_le TEXT,"
               "uin_le_div10 TEXT,sin_le TEXT,sin_le_div10 TEXT,uin_be TEXT,uin_be_div10 TEXT,"
               "bcd TEXT,uin3_le TEXT,uin3_le_div10 TEXT,erreur TEXT)")
    con.commit()
    log(f"Base SQLite : {DB} ({os.path.getsize(DB)} octets)")

    # ---- 3. Fichiers de sortie (crees avant la connexion) ----
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = os.path.join(LOGDIR, f"dump_registres_{stamp}.csv")
    out_err = os.path.join(LOGDIR, f"dump_erreurs_{stamp}.csv")
    header = ("register;timestamp;reply;csv_id;enum;nn;ign;uch;uch_signed;uin_le;uin_le_div10;"
              "sin_le;sin_le_div10;uin_be;uin_be_div10;bcd;uin3_le;uin3_le_div10")
    with open(out, "w", encoding="utf-8", newline="") as f:
        f.write(header + "\n")
    with open(out_err, "w", encoding="utf-8", newline="") as f:
        f.write("register;timestamp;csv_id;erreur\n")
    log(f"Fichiers crees : {out}")
    log(f"               : {out_err}")

    # ---- 3b. Connexion a ebusd ----
    log(f"Connexion a ebusd {EBUSD_IP}:{EBSD_PORT} ...")
    try:
        s = socket.create_connection((EBUSD_IP, EBSD_PORT), timeout=5)
    except OSError as e:
        log(f"ERREUR : connexion impossible a ebusd ({e})")
        con.close()
        sys.exit(1)
    s.settimeout(0.5)

    start = datetime.now()
    end = start + timedelta(minutes=args.minutes)
    log(f"Periode : {args.minutes} min, de {start:%H:%M:%S} a {end:%H:%M:%S}")

    skip = set()
    if args.exclude_errors:
        for fn in sorted(os.listdir(LOGDIR)):
            if fn.startswith("dump_erreurs_") and fn != os.path.basename(out_err):
                with open(os.path.join(LOGDIR, fn), encoding="utf-8", errors="replace") as f:
                    for line in f:
                        l0 = line.split(";")[0].strip()
                        if RX_ID.match(l0):
                            skip.add(l0)
        log(f"Registres ignores (fichiers dump_erreurs precedents) : {len(skip)}")

    batch, err_batch = [], []

    def flush_batch():
        if not batch and not err_batch:
            return
        with open(out, "a", encoding="utf-8", newline="") as f:
            f.write("\n".join(batch) + "\n")
        if batch:
            con.executemany(
                "INSERT INTO mesures (register,timestamp,reply,csv_id,enum,nn,ign,uch,uch_signed,"
                "uin_le,uin_le_div10,sin_le,sin_le_div10,uin_be,uin_be_div10,bcd,uin3_le,"
                "uin3_le_div10) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [l.split(";") for l in batch])
        for l in err_batch:
            cells = l.split(";")
            con.execute("INSERT INTO mesures (register,timestamp,csv_id,erreur) VALUES (?,?,?,?)",
                        cells)
        con.commit()
        batch.clear()
        err_batch.clear()

    cycle = 0
    try:
        while datetime.now() < end:
            cycle += 1
            cycle_start = datetime.now()
            todo = [r for r in lst if r not in skip]
            log(f"=== Cycle {cycle} - debut {cycle_start:%Y-%m-%d %H:%M:%S} - {len(todo)} registres a dumper ===")
            i = 0
            cur_range = ""
            # compte par tranche : la trace "Plage XXnn" n'apparait que si la
            # tranche contient vraiment des registres a dumper (mode conf/liste)
            cnt = Counter(r[:2] for r in todo)
            for r in lst:
                if r in skip:
                    continue
                pref = r[:2]
                if pref != cur_range:
                    cur_range = pref
                    if cnt.get(pref, 0) > 1:
                        log(f"-- Plage {pref}nn : {cnt[pref]} registres, debut {datetime.now():%H:%M:%S}")
                try:
                    s.sendall(f"hex 3c200002{r}\r\n".encode("ascii"))
                except OSError:
                    log("ERREUR : connexion perdue avec ebusd, reconnexion...")
                    try:
                        s.close()
                    except OSError:
                        pass
                    try:
                        s = socket.create_connection((EBUSD_IP, EBSD_PORT), timeout=5)
                        s.settimeout(0.5)
                        s.sendall(f"hex 3c200002{r}\r\n".encode("ascii"))
                    except OSError as e:
                        log(f"ERREUR : reconnexion impossible ({e}), arret.")
                        break
                time.sleep(0.12)
                resp = b""
                try:
                    while True:
                        chunk = s.recv(4096)
                        if not chunk:
                            break
                        resp += chunk
                        time.sleep(0.03)
                        s.settimeout(0.05)
                except socket.timeout:
                    pass
                s.settimeout(0.5)
                resp = resp.decode("ascii", "replace").strip().replace("\r", " ").replace("\n", " ")
                ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                k = known.get(r, "")
                if "invalid numeric argument" in resp:
                    with open(out_err, "a", encoding="utf-8", newline="") as f:
                        f.write(f"{r};{ts};{k};invalid numeric argument\n")
                    err_batch.append(f"{r};{ts};{k};invalid numeric argument")
                    if args.exclude_errors:
                        skip.add(r)
                        log(f"Registre {r} : invalid numeric argument, exclu des cycles suivants")
                    continue
                d = decode(resp)
                e = ""
                if r in enums:
                    seen = []
                    if d["uch"] != "":
                        seen.append(int(d["uch"]))
                    if d["bcd"] != "":
                        seen.append(int(d["bcd"]))
                    for v in dict.fromkeys(seen):
                        if v in enums[r]:
                            e = f"{v}={enums[r][v]}"
                            break
                batch.append(";".join([r, ts, resp, k, e, d["nn"], d["ign"], d["uch"], d["uch_s"],
                                       d["uin_le"], d["uin_le_x10"], d["sin_le"], d["sin_le_x10"],
                                       d["uin_be"], d["uin_be_x10"], d["bcd"], d["uin3_le"],
                                       d["uin3_le_x10"]]))
                i += 1
                if i % 100 == 0:
                    flush_batch()
                    log(f"  Cycle {cycle} plage {cur_range}nn : {i} / {len(todo)}")
            flush_batch()
            dur = (datetime.now() - cycle_start).total_seconds() / 60
            log(f"Cycle {cycle} termine en {dur:.1f} min")
    except KeyboardInterrupt:
        log("Arret demande (Ctrl+C) : sauvegarde du lot en cours...")
        flush_batch()
    finally:
        try:
            s.close()
        except OSError:
            pass
        con.close()
    log(f"Termine : {out}")
    log(f"Registres en erreur (a retester plus tard) : {out_err}")


if __name__ == "__main__":
    main()
