#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Visionneuse de la base dump_registres.sqlite (localhost uniquement).

Architecture BACKEND : ce serveur interroge SQLite (module stdlib) et sert du JSON (/data).
Plus de transfert de base ni de sql.js/WASM dans le navigateur.
Usage : python viewer.py   (ou viewer.bat)
Ctrl+C pour arreter le serveur.
"""
import json
import os
import re
import socket
import sqlite3
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "data", "dump_registres.sqlite")
HTML = os.path.join(BASE, "viewer", "index.html")
ASSETS = os.path.join(BASE, "viewer_assets")
LOGDIR = os.path.join(BASE, "logs")
LOGFILE = os.path.join(LOGDIR, "viewer.log")
os.makedirs(LOGDIR, exist_ok=True)
_log_lock = threading.Lock()


def log(msg):
    """Journalise dans la console ET dans logs\\viewer.log."""
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(line)
    try:
        with _log_lock:
            with open(LOGFILE, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except OSError:
        pass


# ---- Configuration (ebusd.conf.yaml, mini-parseur sans dependance) ----
EBUSD_IP, EBSD_PORT, VIEWER_PORT = "127.0.0.1", 8888, 8787   # repli sans conf ; IP reelle dans ebusd.conf.yaml
CFG_CSV, CFG_TPLF = None, None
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
                elif sec == "viewer" and k == "port":
                    VIEWER_PORT = int(v)
                elif sec == "csv" and k == "file":
                    CFG_CSV = os.path.join(BASE, v)
                elif sec == "csv" and k == "templates":
                    CFG_TPLF = os.path.join(BASE, v)
if not CFG_CSV:
    CFG_CSV = os.path.join(BASE, "mira_master_20260307", "mira_c_green_custom.csv")
if not CFG_TPLF:
    CFG_TPLF = os.path.join(BASE, "mira_master_20260307", "_templates.csv")

# ---- Carte des formats depuis le CSV de config ----
# Colonne 7 = registre ; champs = (nom, part, type, divider, unit) a partir de la colonne 8.
# CFG_FMT[registre]  : champ affichable principal {"col", "div", "unit", "enum"}
# CFG_FIELDS[registre] : TOUS les champs du CSV [{name, part, typ, div, unit, col, enum}...]
CFG_FMT = {}
CFG_FIELDS = {}
CFG_NAME = {}     # registre -> circuit.name (csv_id, comme le dump)
CFG_TPL = {}      # template -> (colonne base, {valeur: libelle})
# Unites ebusd -> symbole affichable (normalisees des le parsing, partout reprises)
UNIT_MAP = {"pct": "%", "percent": "%", "degree": "°C", "seconds": "s", "minutes": "min",
            "hours": "h", "kwh": "kWh", "wh": "Wh", "kw": "kW", "w": "W", "bar": "bar",
            "lmin": "l/min", "m3h": "m³/h", "celsius": "°C", "fahrenheit": "°F",
            "ubar": "µbar", "mbar": "mbar", "bar_abs": "bar"}


def unit_disp(u):
    """Normalise une unite ebusd en symbole lisible (pct -> %)."""
    u = (u or "").strip()
    return UNIT_MAP.get(u.lower(), u)


def load_templates():
    """Fichier _templates.csv : nom, type, valeurs "0=off;1=on"."""
    try:
        with open(CFG_TPLF, encoding="utf-8", errors="replace") as f:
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
                    CFG_TPL[name] = (col, m)
        if CFG_TPL:
            log(f"Templates charges : {len(CFG_TPL)} ({', '.join(sorted(CFG_TPL)[:8])}...)")
    except OSError as e:
        log(f"ATTENTION : fichier templates illisible ({CFG_TPLF}) : {e}")


def load_cfg_formats():
    rx_id = re.compile(r"^[0-9a-f]{4}$")
    rx_typ = re.compile(r"^([A-Z][A-Z0-9]*)(:\d+)?$")
    rx_inline_enum = re.compile(r"^(\d+=[^;=]+)(;\d+=[^;=]+)*;?$")   # 0=off;1=on (valeurs inline)
    type_map = {"UCH": "uch", "BCD": "bcd", "IGN": "uch"}
    try:
        with open(CFG_CSV, encoding="utf-8", errors="replace") as f:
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
                # champs : blocs de 6 colonnes (nom, part, type, divider, unit, comment) a partir de la colonne 8
                fields, fallback = [], None
                for k in range(8, len(c) - 4, 6):
                    name, part = (c[k] or "").strip(), (c[k + 1] or "").strip()
                    typ, div, unit = (c[k + 2] or "").strip(), (c[k + 3] or "").strip(), (c[k + 4] or "").strip()
                    if not (name or typ):
                        continue
                    fld = {"name": name, "part": part, "typ": typ, "div": 1.0,
                           "unit": unit_disp(unit),
                           "col": None, "enum": None}
                    # colonne valeurs : soit un diviseur ("10", "100"), soit des valeurs inline "0=off;1=on"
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
                        # IGN = donnees ignorees : aucune valeur, jamais un affichage
                    else:
                        # templates (onoff, boiler_status...) eventuellement separes par ;
                        for p2 in [t for t in typ.split(";") if t.strip()]:
                            if p2 in CFG_TPL:
                                col, tplmap = CFG_TPL[p2]
                                fld["col"], fld["enum"] = col, tplmap
                                break
                    fields.append(fld)
                    fld["idx"] = len(fields) - 1
                    # champ affichable principal : premier champ valeur, sinon template, sinon IGN
                    if reg not in CFG_FMT:
                        if fld["col"] and fld["enum"]:
                            CFG_FMT[reg] = fld
                        elif fld["col"] in ("uch", "bcd", "uin_le", "sin_le") and m and m.group(1) != "IGN":
                            CFG_FMT[reg] = fld
                CFG_FIELDS[reg] = fields
                if reg not in CFG_FMT and fallback:
                    CFG_FMT[reg] = fallback
    except OSError as e:
        log(f"ATTENTION : CSV de config illisible ({CFG_CSV}) : {e}")
        return
    if CFG_FMT:
        log(f"CSV de config : {CFG_CSV}")
        n_enum = sum(1 for v in CFG_FMT.values() if v["enum"])
        log(f"Formats charges : {len(CFG_FMT)} registres, dont {n_enum} avec libelles de template")


def fmt_display(cfg, raw):
    """Valeur d'affichage a partir de la definition du champ et de la valeur brute.
    div 10 -> valeur /10 ; autre diviseur -> valeur brute ; enum -> libelle si present,
    sinon valeur brute. L'unite est rendue separement (colonne dediee)."""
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
                f = f * (-d)   # semantique ebusd : diviseur negatif = multiplicateur
            # autre diviseur > 1 : valeur brute conservee (convention projet, ex fan_speed UIN/100 -> 992)
        return f"{f:.2f}".rstrip("0").rstrip(".") if f % 1 else str(int(f))
    except (ValueError, TypeError):
        return str(raw)


def fmt_label(cfg):
    """Etiquette du format : colonne + diviseur."""
    if not cfg or not cfg.get("col"):
        return ""
    s = cfg["col"]
    if cfg.get("div") and cfg["div"] != 1:
        s += "/" + (str(int(cfg["div"])) if cfg["div"] == int(cfg["div"]) else str(cfg["div"]))
    return s


def enum_str(enum):
    """Liste de valeurs d'un enum : {0:'off',1:'on'} -> '0=off;1=on'."""
    if not enum:
        return ""
    return ";".join(f"{k}={v}" for k, v in enum.items())


def val_from_reply(reg, reply):
    """Valeur positionnelle du champ principal, decodee depuis le telegramme.
    Indispensable quand le champ suit des octets IGN : la colonne brute (uch...)
    de la base contient le premier octet du payload, pas forcement le champ."""
    fields = CFG_FIELDS.get(reg, [])
    cfg = CFG_FMT.get(reg)
    if not cfg or not reply:
        return None
    idx = cfg.get("idx")
    if idx is None or idx >= len(fields):
        return None
    dec = decode_telegram(reply, fields)
    if idx < len(dec) and dec[idx].get("value") is not None:
        return dec[idx]["value"]
    return None


def decode_dump(reply):
    """Decodage multi-formats identique au dump (dump_registres.ps1 Decode).
    Retourne un dict avec les colonnes nn..uin3_le_div10 (chaines vides si invalide)."""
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
    data = b[1:1 + nn]                    # payload IGN inclus (convention du dump)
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


def insert_measure(reg, reply):
    """Insere une lecture ponctuelle dans l'historique, comme le dump (meme decodage).
    Retourne True si inseree."""
    d = decode_dump(reply)
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    cfg = CFG_FMT.get(reg)
    enum = ""
    if cfg and cfg.get("enum"):
        raw = d.get(cfg["col"])
        if raw not in ("", None):
            try:
                enum = cfg["enum"].get(int(raw)) or ""
            except ValueError:
                pass
    csv_id = CFG_NAME.get(reg, "")
    con = sqlite3.connect(DB, timeout=10)
    try:
        con.execute(
            "INSERT INTO mesures (register,timestamp,reply,csv_id,enum,nn,ign,uch,uch_signed,"
            "uin_le,uin_le_div10,sin_le,sin_le_div10,uin_be,uin_be_div10,bcd,uin3_le,"
            "uin3_le_div10) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (reg, ts, reply, csv_id, enum, d["nn"], d["ign"], d["uch"], d["uch_signed"],
             d["uin_le"], d["uin_le_div10"], d["sin_le"], d["sin_le_div10"], d["uin_be"],
             d["uin_be_div10"], d["bcd"], d["uin3_le"], d["uin3_le_div10"]))
        con.commit()
        return True
    except sqlite3.Error as e:
        log(f"ATTENTION : insertion impossible ({e})")
        return False
    finally:
        con.close()


def num_from_reply(reg, reply):
    """Valeur NUMERIQUE du champ principal (avant libelle d'enum), decodage positionnel.
    Sert aux graphes : c300 (IGN:1+UCH) n'a sa valeur dans aucune colonne brute."""
    fields = CFG_FIELDS.get(reg, [])
    cfg = CFG_FMT.get(reg)
    if not cfg or not reply:
        return None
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


def decode_telegram(reply, fields):
    """Decode un telegram hexa champ par champ (blocs complexes multi-valeurs).
    Types ebusd (doc officielle) : IGN = donnees ignorees (n octets, pas des bits) ;
    BCD:n = n octets BCD ; UIN/SIN = 2 octets ; U3N/S3N = 3 octets ; ULG/SLG = 4 octets ;
    BI0-BI7 = bits."""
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
        m = re.match(r"^([A-Z][A-Z0-9]*)(?::(\d+))?$", typ)   # accepte D1B/BI6:2 (test_data.cpp)
        if not m:
            out.append({**f, "value": None})
            continue
        base, n = m.group(1), m.group(2)
        if base == "IGN":
            # donnees ignorees : n octets a sauter (1 par defaut), pas de valeur
            ln = int(n) if n else 1
            if pos + ln > len(data):
                out.append({**f, "value": None})
                continue
            out.append({**f, "value": None})
            pos += ln
            bit = 0
            continue
        if re.match(r"^BI[0-7]$", base):
            # bit position = dernier chiffre du type ; suffixe = nombre de bits (1 par defaut)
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
                bit = 1               # octet partage : le prochain champ octet saute
            continue
        if bit:            # alignement octet apres des champs de bits
            pos += 1
            bit = 0
        if base in ("UCH", "SCH", "D1B", "D1C"):
            ln = 1
        elif base in ("BCD", "HCD"):
            ln = int(n) if n else 1        # BCD:2 = 2 octets (0-9999)
        elif base == "PIN":
            ln = int(n) if n else 2        # PIN : 2 octets par defaut (test_data.cpp ebusd)
        elif base in ("UIN", "SIN", "FLT", "D2B", "D2C"):
            ln = 2
        elif base in ("U3N", "S3N"):
            ln = 3                      # entiers 3 octets petit-boutiste (datatype.h ebusd)
        elif base in ("ULG", "SLG"):
            ln = 4
        else:
            out.append({**f, "value": None})
            continue
        if pos + ln > len(data):
            out.append({**f, "value": None})
            continue
        chunk = data[pos:pos + ln]
        if base in ("UCH", "D1C"):
            val = chunk[0]
        elif base in ("SCH", "D1B"):
            val = chunk[0] - 256 if chunk[0] > 127 else chunk[0]
        elif base == "PIN":
            # PIN : BCD gros-boutiste (octets dans l'ordre, cf. test_data.cpp ebusd)
            val = 0
            for byte in chunk:
                val = val * 100 + (byte >> 4) * 10 + (byte & 15)
        elif base in ("BCD", "HCD"):
            # BCD/HCD : petit-boutiste (test_data.cpp : octets 26 01 -> 126).
            # BCD = nibbles decimales ; HCD = valeur hexa de l'octet.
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
        else:               # UIN, ULG, U3N : petit-boutiste
            val = int.from_bytes(bytes(chunk), "little")
        pos += ln
        # diviseur (semantique ebusd) : > 1 -> division ; < 0 -> multiplication par -div
        if f.get("div"):
            if f["div"] > 1:
                val = val / f["div"]
            elif f["div"] < 0:
                val = val * (-f["div"])
        # diviseur interne du type (doc ebusd)
        tdiv = {"D1C": 2, "FLT": 1000, "D2B": 256, "D2C": 16}.get(base)
        if tdiv:
            val = val / tdiv
        # libelle de template si applicable
        shown = val
        if val is not None and f.get("enum"):
            try:
                lbl = f["enum"].get(int(val))
                shown = lbl if lbl is not None else val
            except (ValueError, TypeError):
                pass
        out.append({**f, "value": shown, "raw_num": val})
    return out


# ---- Verification de la base au demarrage ----
print("Base SQLite :", DB)
if not os.path.exists(DB):
    print("ERREUR : base introuvable. Lancez d'abord dump_registres.bat (ou verifiez data\\dump_registres.sqlite).")
if os.path.exists(DB):
    print("Taille :", os.path.getsize(DB), "octets")
    try:
        con = sqlite3.connect(DB, timeout=5)
        n, mn, mx = con.execute(
            "SELECT COUNT(*), MIN(timestamp), MAX(timestamp) FROM mesures").fetchone()
        nerr = con.execute(
            "SELECT COUNT(*) FROM mesures WHERE erreur IS NOT NULL AND erreur <> ''").fetchone()[0]
        print(f"Contenu : {n} mesures, du {mn} au {mx}")
        print(f"          {nerr} lignes en erreur")
        # Mode WAL si possible : lectures concurrentes avec les ecritures du dump
        try:
            con.execute("PRAGMA journal_mode=WAL")
        except sqlite3.Error:
            pass
        # Index pour les requetes filtrees/paginees (crees une seule fois, instantanes ici)
        try:
            con.execute("CREATE INDEX IF NOT EXISTS idx_mes_reg_ts ON mesures(register, timestamp)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_mes_ts ON mesures(timestamp)")
            con.commit()
        except sqlite3.Error as e:
            print("ATTENTION : index non crees :", e)
        con.close()
    except sqlite3.Error as e:
        print("ATTENTION : lecture impossible pour le moment :", e)

FMT_OK = {"uch", "bcd", "uin_le", "uin_le_div10", "sin_le", "sin_le_div10",
          "uin_be", "uin_be_div10", "uin3_le", "uin3_le_div10"}
VALCOLS = ["uch", "bcd", "uin_le", "uin_le_div10", "sin_le_div10",
           "uin_be_div10", "uin3_le_div10"]
# Colonnes filtrables (vide / non vide)
FILT_COLS = {"csv_id", "enum", "reply", "erreur", "uch", "uch_signed", "bcd",
             "uin_le", "uin_le_div10", "sin_le", "sin_le_div10", "uin_be",
             "uin_be_div10", "uin3_le", "uin3_le_div10"}


def db_json(sql, params=()):
    """Execute un SELECT et retourne le JSON (liste de dicts)."""
    con = sqlite3.connect(DB, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(sql, params).fetchall()
        return json.dumps([dict(r) for r in rows], ensure_ascii=False)
    finally:
        con.close()


# Colonnes filtrables (filtre dynamique : colonne + operateur + valeur)
FILT_ALL = FILT_COLS | {"register", "timestamp"}
FILT_OPS = {"eq", "ne", "contains", "starts", "lt", "gt", "empty", "nonempty"}


def add_filters(conds, params, fl):
    """Filtres dynamiques : liste JSON [{c: colonne, o: operateur, v: valeur}]."""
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


def build_where(q):
    """Construit le WHERE commun ; tous les parametres sont valides/echappes."""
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
    # Filtre colonne vide / non vide (champ fixe, concu pour rester compatible)
    col, fil = q.get("col", ""), q.get("fil", "")
    if col in FILT_COLS and fil in ("vide", "nonvide"):
        if fil == "vide":
            conds.append(f"({col} IS NULL OR {col} = '')")
        else:
            conds.append(f"({col} IS NOT NULL AND {col} <> '')")
    # Filtre par circuit (2e colonne du CSV : boiler, dhw, broadcast...)
    circuit = q.get("circuit", "")
    if circuit:
        regs_c = sorted(r for r, n in CFG_NAME.items() if n.startswith(circuit + "."))
        if regs_c:
            conds.append("register IN (" + ",".join("?" * len(regs_c)) + ")")
            params.extend(regs_c)
        else:
            conds.append("1 = 0")   # circuit inconnu : aucune ligne
    # Mesures sans reponse (le registre n'a pas repondu sur le bus)
    if q.get("norep", "") == "1":
        conds.append("(reply IS NULL OR reply = '')")
    # Filtres dynamiques ajoutes/supprimes depuis la page
    add_filters(conds, params, q.get("fl", ""))
    return " AND ".join(conds), params


def read_reg(reg):
    """Lecture live d'un registre via ebusd (hex 3c200002XXXX)."""
    if not re.match(r"^[0-9a-f]{4}$", reg or ""):
        return "ERR registre invalide"
    try:
        with socket.create_connection((EBUSD_IP, EBSD_PORT), timeout=2) as s:
            s.sendall(("hex 3c200002" + reg + "\r\n").encode("ascii"))
            s.settimeout(1.5)
            buf = b""
            try:
                while b"\n" not in buf:
                    buf += s.recv(4096)
            except socket.timeout:
                pass
            return buf.decode("ascii", "replace").strip().replace("\r", " ").replace("\n", " ")
    except OSError as e:
        return "ERR " + str(e)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass  # journal personnalise ci-dessous

    # ---- utilitaires de reponse ----
    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def send_file(self, path, ctype):
        if not os.path.exists(path):
            self._send(404, b"not found", "text/plain")
            return
        # lecture avec retries : le dump ecrit dans la base en continu
        for _ in range(6):
            try:
                with open(path, "rb") as f:
                    self._send(200, f.read(), ctype)
                return
            except OSError:
                time.sleep(0.25)
        self._send(503, b"lecture impossible (verrou ?)", "text/plain")

    # ---- routes ----
    def do_GET(self):
        u = urlparse(self.path)
        route, q = u.path, {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if route == "/":
                self.send_file(HTML, "text/html; charset=utf-8")
            elif route == "/chart.umd.js":
                self.send_file(os.path.join(ASSETS, "chart.umd.js"), "application/javascript")
            elif route == "/chartjs-adapter-date-fns.bundle.min.js":
                self.send_file(os.path.join(ASSETS, "chartjs-adapter-date-fns.bundle.min.js"),
                               "application/javascript")
            elif route == "/poll":
                resp = read_reg(q.get("reg", ""))
                if not resp.startswith("ERR"):
                    log(f"LIVE {q.get('reg', '')} -> {resp}")
                self._send(200, resp.encode("utf-8"), "text/plain; charset=utf-8")
            elif route == "/data":
                self.route_data(q)
            else:
                self._send(404, b"not found", "text/plain")
        except BrokenPipeError:
            pass
        except Exception as e:  # jamais laisser le serveur tomber
            try:
                self.send_json({"error": str(e)}, 500)
            except Exception:
                pass
            print(time.strftime("%H:%M:%S"), "/data ERREUR :", e)

    def route_data(self, q):
        view = q.get("view", "stats")
        w, params = build_where(q)
        t0 = time.time()
        if q.get("reg") or q.get("csv"):
            # trace des filtres actifs pour diagnostiquer (console + viewer.log)
            log(f"FILTRES view={view} reg={q.get('reg','')!r} csv={q.get('csv','')!r} -> WHERE {w} {params}")
        if view == "stats":
            out = db_json(
                "SELECT COUNT(*) n, MIN(timestamp) mn, MAX(timestamp) mx,"
                " SUM(CASE WHEN erreur IS NULL OR erreur = '' THEN 0 ELSE 1 END) nerr"
                " FROM mesures WHERE " + w, params)
        elif view == "mesures":
            try:
                limit = min(int(q.get("limit", 1000)), 5000)
                offset = max(int(q.get("offset", 0)), 0)
            except ValueError:
                limit, offset = 1000, 0
            tot = db_json("SELECT COUNT(*) n FROM mesures WHERE " + w, params)
            rows = db_json(
                "SELECT register, timestamp, csv_id, enum, reply, uch, uch_signed, bcd,"
                " uin_le, uin_le_div10, sin_le, sin_le_div10, uin_be, uin_be_div10,"
                " uin3_le, uin3_le_div10, erreur FROM mesures WHERE " + w +
                " ORDER BY timestamp DESC LIMIT ? OFFSET ?", params + [limit, offset])
            # valeur decodee + unite selon la definition CSV de chaque registre
            rws = json.loads(rows)
            extra_rows = []
            for r in rws:
                reg = r["register"]
                cfg = CFG_FMT.get(reg)
                r["val_dec"] = ""
                r["unit"] = ""
                if cfg:
                    raw = r.get(cfg["col"])
                    if raw not in (None, ""):
                        r["val_dec"] = fmt_display(cfg, raw)
                    r["unit"] = (cfg.get("unit") or "").strip()
                    r["fmt_used"] = fmt_label(cfg)
                    r["has_fmt"] = True                 # graphes : registre avec format CSV -> col dec
                # champ principal : decodage positionnel (gere les octets IGN devant)
                vp = val_from_reply(reg, r.get("reply"))
                if vp is not None:
                    r["val_dec"] = str(vp)
                # Decomposition : une ligne par champ intermediaire (registres multi-valeurs)
                fields = CFG_FIELDS.get(reg, [])
                named = [f for f in fields
                         if f.get("name") and not f["name"].startswith("_")
                         and f.get("typ") and not f["typ"].startswith("IGN")]
                if len(named) > 1 and r.get("reply"):
                    dec = decode_telegram(r["reply"], fields)
                    for f in dec:
                        if f.get("name") in [nf["name"] for nf in named]:
                            sub = dict(r)
                            sub["csv_id"] = (r.get("csv_id") or "") + " · " + f["name"]
                            v = f.get("value")
                            sub["val_dec"] = "" if v is None else str(v)
                            sub["unit"] = f.get("unit") or ""
                            sub["fmt_typ"] = f["typ"] + (
                                "/" + str(int(f["div"])) if f.get("div") and f["div"] != 1 else "") + (
                                " (" + enum_str(f.get("enum")) + ")" if f.get("enum") else "")
                            extra_rows.append(sub)
            # reinserer chaque sous-ligne juste apres sa ligne principale
            final = []
            for r in rws:
                final.append(r)
                for e in extra_rows:
                    if e["timestamp"] == r["timestamp"] and e["reply"] == r["reply"] and "·" in (e.get("csv_id") or ""):
                        # sous-ligne du meme telegram (meme timestamp + meme reply)
                        if e["csv_id"].split(" · ")[0] == (r.get("csv_id") or ""):
                            final.append(e)
            rows = json.dumps(final, ensure_ascii=False)
            out = '{"tot":' + str(json.loads(tot)[0]["n"]) + ',"rows":' + rows + "}"
        elif view == "registres":
            regrows = json.loads(db_json(
                "SELECT register, csv_id, COUNT(*) n, MAX(timestamp) last,"
                " COUNT(DISTINCT uch) d_uch, COUNT(DISTINCT bcd) d_bcd,"
                " COUNT(DISTINCT uin_le) d_uin_le, COUNT(DISTINCT uin_le_div10) d_uin_le_div10,"
                " COUNT(DISTINCT sin_le_div10) d_sin_le_div10,"
                " COUNT(DISTINCT uin_be_div10) d_uin_be_div10,"
                " COUNT(DISTINCT uin3_le_div10) d_uin3_le_div10"
                " FROM mesures WHERE " + w +
                " AND (erreur IS NULL OR erreur = '') GROUP BY register, csv_id", params))
            # Derniere valeur par registre : format du CSV de config si defini, sinon auto
            con = sqlite3.connect(DB, timeout=10)
            con.row_factory = sqlite3.Row
            cols = ["uch", "bcd", "uin_le", "uin_le_div10", "sin_le_div10",
                    "uin_be_div10", "uin3_le_div10"]
            dcols = ["d_" + c for c in cols]
            n_fmt = 0
            out_rows = []
            try:
                for r in regrows:
                    reg = r["register"]
                    cfg = CFG_FMT.get(reg)
                    r["has_fmt"] = bool(cfg)      # graphes : marquee les registres avec format CSV (col dec)
                    if cfg:
                        n_fmt += 1
                    last = con.execute(
                        "SELECT " + ",".join(cols) + ", reply FROM mesures"
                        " WHERE register = ? AND (erreur IS NULL OR erreur = '')"
                        " ORDER BY timestamp DESC LIMIT 1", (reg,)).fetchone()
                    if not last:
                        r["last_val"], r["fmt_used"] = "", fmt_label(cfg)
                        r["sub"] = False
                        out_rows.append(r)
                        continue
                    if cfg and cfg["col"] in cols:
                        use = cfg["col"]
                    else:
                        best = max(dcols, key=lambda c: (r.get(c) or 0))
                        use = best[2:]
                    val = last[use] if last[use] not in (None, "") else None
                    if val is None:   # repli sur la premiere colonne non vide
                        for c in cols:
                            if last[c] not in (None, ""):
                                val, use = last[c], c
                                break
                    r["last_raw"] = ("" if val is None else str(val))
                    r["last_val"] = fmt_display(cfg, val) if (val is not None and cfg) else ("" if val is None else str(val))
                    # decodage positionnel : le champ principal peut suivre des octets IGN
                    vp = val_from_reply(reg, last["reply"])
                    if vp is not None:
                        r["last_val"] = str(vp)
                    r["unit"] = (cfg or {}).get("unit", "") or ""
                    r["fmt_used"] = fmt_label(cfg) if cfg else use
                    out_rows.append(r)
                    # Decomposition : un registre multi-valeurs -> une ligne par champ intermediaire
                    # (les champs anonymes comptent aussi ; IGN = champs ignores, comptes)
                    fields = CFG_FIELDS.get(reg, [])
                    valfields = [f for f in fields
                                 if f.get("typ") and not f["typ"].startswith("IGN")
                                 and not (f.get("name") or "").startswith("_")]
                    nign = len([f for f in fields if (f.get("typ") or "").startswith("IGN")])
                    if len(valfields) > 1 and last["reply"]:
                        dec = decode_telegram(last["reply"], fields)
                        ndec = len([f for f in dec if f.get("value") is not None])
                        # ligne globale : nombre de champs decodes et de champs ignores
                        r["fmt_used"] = (r.get("fmt_used") or "") + \
                            f" | {ndec} décodés, {nign} ignorés"
                        for i, f in enumerate(dec):
                            if ((f.get("typ") or "").startswith("IGN")
                                    or (f.get("name") or "").startswith("_")):
                                continue
                            sub = dict(r)
                            sub["n"] = 1
                            sub["sub"] = True
                            sub["parent"] = reg
                            sub["csv_id"] = (r.get("csv_id") or "") + " · " + \
                                (f["name"] or f"(Anonyme {i})")
                            sub["last_raw"] = ""
                            v = f.get("value")
                            sub["last_val"] = "" if v is None else str(v)
                            sub["unit"] = f.get("unit") or ""
                            sub["fmt_used"] = f["typ"] + (
                                "/" + str(int(f["div"])) if f.get("div") and f["div"] != 1 else "") + (
                                " (" + enum_str(f.get("enum")) + ")" if f.get("enum") else "")
                            out_rows.append(sub)
            finally:
                con.close()
            log(f"REGISTRES : {len(regrows)} registres, {n_fmt} avec format du CSV de config")
            out = json.dumps(out_rows, ensure_ascii=False)
        elif view == "circuits":
            # categories du CSV (2e colonne : boiler, dhw, broadcast...)
            cs = sorted({n.split(".")[0] for n in CFG_NAME.values() if n and "." in n})
            out = json.dumps([{"circuit": c} for c in cs])
        elif view == "csvids":
            out = db_json("SELECT DISTINCT csv_id FROM mesures"
                          " WHERE csv_id IS NOT NULL AND csv_id <> '' ORDER BY csv_id")
        elif view == "read":
            # Lecture immediate d'un registre sur le bus ebusd, avec decodage des champs
            reg = q.get("reg", "")
            if re.match(r"^[0-9a-f]{4}$", reg):
                resp = read_reg(reg)
                if resp.startswith("ERR"):
                    out = json.dumps({"resp": resp, "fields": []})
                else:
                    flds = decode_telegram(resp, CFG_FIELDS.get(reg, []))
                    # Ajout dans l'historique (meme decodage que le dump)
                    inserted = insert_measure(reg, resp)
                    out = json.dumps({"resp": resp, "inserted": inserted,
                                      "fields": [{"name": f["name"], "typ": f["typ"],
                                                  "div": f["div"], "unit": f["unit"],
                                                  "value": f["value"]} for f in flds]},
                                     ensure_ascii=False)
                log(f"LECTURE {reg} -> {resp}" + (" (+ historique)" if not resp.startswith("ERR") and out and '"inserted": true' in out else ""))
            else:
                out = json.dumps({"resp": "ERR registre invalide", "fields": []})
        elif view == "detail":
            reg = q.get("reg", "")
            if re.match(r"^[0-9a-f]{4}$", reg):
                n = db_json("SELECT COUNT(*) n FROM mesures WHERE register = ?", (reg,))
                rows = db_json("SELECT * FROM mesures WHERE register = ?"
                               " ORDER BY timestamp DESC LIMIT 20", (reg,))
                # valeur decodee + unite pour chaque ligne d'historique (definition CSV)
                rws = json.loads(rows)
                fields = CFG_FIELDS.get(reg, [])
                multi = len([f for f in fields
                             if f.get("name") and not f["name"].startswith("_")
                             and f.get("typ") and not f["typ"].startswith("IGN")]) > 1
                for r in rws:
                    cfg = CFG_FMT.get(reg)
                    r["val_dec"] = ""
                    r["unit"] = ""
                    if cfg:
                        raw = r.get(cfg["col"])
                        if raw not in (None, ""):
                            r["val_dec"] = fmt_display(cfg, raw)
                        r["unit"] = (cfg.get("unit") or "").strip()
                    # champ principal : decodage positionnel (gere les octets IGN devant)
                    vp = val_from_reply(reg, r.get("reply"))
                    if vp is not None:
                        r["val_dec"] = str(vp)
                    # sous-elements : une ligne par champ intermediaire du telegramme
                    r["_subs"] = []
                    if multi and r.get("reply"):
                        for f in decode_telegram(r["reply"], fields):
                            if (f.get("name") and not f["name"].startswith("_")
                                    and not f["typ"].startswith("IGN")):
                                r["_subs"].append({"name": f["name"], "typ": f["typ"],
                                                   "unit": f.get("unit") or "",
                                                   "value": "" if f.get("value") is None else f.get("value")})
                rows = json.dumps(rws, ensure_ascii=False)
                # definitions de tous les champs du CSV, avec decodage multi-valeurs du dernier telegram
                lastreply = None
                rr = json.loads(rows)
                if rr:
                    lastreply = rr[0].get("reply")
                decoded = decode_telegram(lastreply, CFG_FIELDS.get(reg, []))
                flds = [{"name": f["name"], "part": f["part"], "typ": f["typ"],
                         "div": (f["div"] if f["div"] != int(f["div"]) else int(f["div"])),
                         "unit": f["unit"], "col": f["col"], "value": f["value"],
                         "vals": enum_str(f.get("enum"))}
                        for f in decoded]
                out = ('{"n":' + str(json.loads(n)[0]["n"])
                       + ',"fields":' + json.dumps(flds, ensure_ascii=False)
                       + ',"rows":' + rows + "}")
            else:
                out = '{"n":0,"fields":[],"rows":[]}'
        elif view == "serie":
            reg, col = q.get("reg", ""), q.get("col", "")
            if re.match(r"^[0-9a-f]{4}$", reg) and col in FMT_OK:
                out = db_json("SELECT timestamp ts, " + col + " y FROM mesures"
                              " WHERE register = ? AND " + w + " ORDER BY timestamp",
                              [reg] + params)
                npts = len(json.loads(out))
                log(f"TRACE registre {reg} colonne {col} : {npts} points [{params[0]} .. {params[1]}]")
            elif re.match(r"^[0-9a-f]{4}$", reg) and col == "dec":
                # valeur decodee positionnelle (gere les octets IGN devant le champ,
                # ex. c300 pump_current_modulation absent des colonnes brutes)
                con = sqlite3.connect(DB, timeout=10)
                con.row_factory = sqlite3.Row
                try:
                    rr = con.execute("SELECT timestamp ts, reply FROM mesures"
                                     " WHERE register = ? AND " + w + " ORDER BY timestamp",
                                     [reg] + params).fetchall()
                finally:
                    con.close()
                pts = []
                for r in rr:
                    v = num_from_reply(reg, r["reply"])
                    if v is not None:
                        pts.append({"ts": r["ts"], "y": v})
                out = json.dumps(pts, ensure_ascii=False)
                log(f"TRACE registre {reg} colonne dec : {len(pts)} points [{params[0]} .. {params[1]}]")
            else:
                out = "[]"
        else:
            out = "[]"
        print(time.strftime("%H:%M:%S"), f"/data view={view} ->",
              len(out), "octets", f"({time.time()-t0:.2f}s)")
        self._send(200, out.encode("utf-8"), "application/json; charset=utf-8")

def main():
    load_templates()
    load_cfg_formats()
    if not os.path.exists(DB):
        print("Base introuvable :", DB)
        sys.exit(1)
    server = None
    for p in range(VIEWER_PORT, VIEWER_PORT + 5):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", p), Handler)
            print(f"Visionneuse : http://localhost:{p}/  (Ctrl+C pour arreter)")
            break
        except OSError:
            continue
    if not server:
        print("Impossible d'ouvrir un port local (%d-%d occupes). Fermez les anciens viewer."
              % (VIEWER_PORT, VIEWER_PORT + 4))
        sys.exit(1)
    threading.Timer(0.5, lambda: webbrowser.open(f"http://localhost:{server.server_address[1]}/")).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Arret.")
        server.shutdown()


if __name__ == "__main__":
    main()
