# -*- coding: utf-8 -*-
"""JSON views of the /data endpoint (dispatch on the `view` parameter).

Each view returns a JSON string; the webserver only frames the HTTP part.
Kept verbatim from the former viewer.py route_data, including the traces
(logs/viewer.log) used to diagnose the running code."""
import json
import re
import sqlite3
import time

from . import csvconfig, config, dbstore, ebusd, huntadv, valuesearch
from .decoding import (decode_telegram, enum_str, fmt_display, fmt_label,
                      num_from_reply, raw_mismatch_value, reply_kind, val_from_reply)
from .filters import (DETAIL_FCOLS, FILT_OPS, FMT_OK, build_where, dflt_match)
from .logutil import log
from .paths import DB


def _read_values(reg, resp):
    """Main CSV value for live/read responses, without writing history."""
    cfg = csvconfig.CFG_FMT.get(reg)
    return {
        "value": val_from_reply(reg, resp),
        "num": num_from_reply(reg, resp),
        "configured": cfg is not None,
        "text": bool(cfg and cfg.get("col") == "dec"),
    }


def dispatch(q):
    """Handles /data: returns the JSON body for the requested view."""
    view = q.get("view", "stats")
    w, params = build_where(q)
    t0 = time.time()
    if q.get("reg") or q.get("csv"):
        # trace active filters for diagnosis (console + viewer.log)
        log(f"FILTERS view={view} reg={q.get('reg','')!r} csv={q.get('csv','')!r} -> WHERE {w} {params}")
    if view == "value_search":
        # Numeric candidate search over stored values only: read-only SQLite,
        # no ebusd access and no measurement/hunt writes.
        out = json.dumps(valuesearch.search(q), ensure_ascii=False)
    elif view == "stats":
        out = dbstore.db_json(
            "SELECT COUNT(*) n, MIN(timestamp) mn, MAX(timestamp) mx,"
            " SUM(CASE WHEN erreur IS NULL OR erreur = '' THEN 0 ELSE 1 END) nerr"
            " FROM mesures WHERE " + w, params)
    elif view == "stats_full":
        # Statistics for the Stats tab: register classes + measurement histogram
        con = sqlite3.connect(DB, timeout=10)
        con.row_factory = sqlite3.Row
        tot = con.execute(
            "SELECT COUNT(*) n, MIN(timestamp) mn, MAX(timestamp) mx,"
            " SUM(CASE WHEN erreur IS NULL OR erreur = '' THEN 0 ELSE 1 END) nerr,"
            # communication errors: ebusd answers starting with ERR
            # (e.g. 'ERR: no signal' = bus outage, adapter, wiring)
            " SUM(CASE WHEN coalesce(reply,'') LIKE 'ERR%' THEN 1 ELSE 0 END) ncomm,"
            # other errors: the erreur column only
            " SUM(CASE WHEN coalesce(erreur,'') <> '' AND coalesce(reply,'') NOT LIKE 'ERR%'"
            " THEN 1 ELSE 0 END) nother"
            " FROM mesures").fetchone()
        # register classes, computed like the registers view (whole history):
        # per register: real values vs 0100 replies (dead classification),
        # distinct values per format column (moving = any column > 1 value),
        # csv_id presence.
        regs = {}
        for row in con.execute(
                "SELECT register, csv_id, uch, bcd, uin_le, uin_le_div10,"
                " sin_le_div10, uin_be_div10, uin3_le_div10, reply, erreur"
                " FROM mesures"):
            r = regs.setdefault(row["register"], {"csv": 0, "cols": {},
                                                  "val": 0, "e0100": 0, "n": 0})
            r["n"] += 1
            if row["csv_id"]:
                r["csv"] += 1
            for c in ("uch", "bcd", "uin_le", "uin_le_div10", "sin_le_div10",
                      "uin_be_div10", "uin3_le_div10"):
                v = row[c]
                if v is not None and v != "":
                    (r["cols"].setdefault(c, set())).add(str(v))
            if (row["erreur"] is None or row["erreur"] == ""):
                k = reply_kind(row["reply"])
                if k == "val":
                    r["val"] += 1
                elif k == "0100":
                    r["e0100"] += 1
        n_regs = len(regs)
        n_csv = sum(1 for r in regs.values() if r["csv"])
        n_alive = sum(1 for r in regs.values() if r["val"])
        n_moving = sum(1 for r in regs.values()
                        if any(len(s) > 1 for s in r["cols"].values()))
        n_dead = sum(1 for r in regs.values()
                     if not r["val"] and r["e0100"] >= config.DEAD_N)
        n_pdead = sum(1 for r in regs.values()
                      if not r["val"] and 0 < r["e0100"] < config.DEAD_N)
        n_novalue = n_regs - n_alive - n_dead - n_pdead
        # registers documented in the CSV but never read on this boiler
        csv_all = set(csvconfig.CFG_FMT.keys()) | set(csvconfig.CFG_FIELDS.keys())
        csv_never_read = sorted(csv_all - set(regs.keys()))
        hunt = dbstore.hunt_list()
        # attempts histogram: number of registers per dump attempt count
        # (0 = registers defined in the CSV but never read on this boiler),
        # and distinct-value ("varies") histogram per register, split by csv_id
        att = {}
        varies = {}
        for r in regs.values():
            att[r["n"]] = att.get(r["n"], 0) + 1
            v = max((len(s) for s in r["cols"].values()), default=0)
            e = varies.setdefault(v, {"csv": 0, "nocsv": 0})
            e["csv" if r["csv"] else "nocsv"] += 1
        att_hist = [{"t": t, "n": att[t]} for t in sorted(att)]
        if csv_never_read:
            att_hist.insert(0, {"t": 0, "n": len(csv_never_read)})
        varies_hist = [{"v": v, "csv": varies[v]["csv"],
                        "nocsv": varies[v]["nocsv"]} for v in sorted(varies)]
        # measurements histogram over time: hourly if the span is < 3 days,
        # daily otherwise (whole history, filters ignored)
        bucket = "day"
        span_days = 0
        try:
            from datetime import datetime
            mn_d = datetime.strptime(tot["mn"][:19], "%Y-%m-%d %H:%M:%S")
            mx_d = datetime.strptime(tot["mx"][:19], "%Y-%m-%d %H:%M:%S")
            span_days = (mx_d - mn_d).total_seconds() / 86400
            bucket = "hour" if span_days < 3 else "day"
        except (TypeError, ValueError):
            pass
        if bucket == "hour":
            hist = [{"t": r["t"], "n": r["n"]} for r in con.execute(
                "SELECT substr(timestamp, 1, 13) || ':00' t, COUNT(*) n"
                " FROM mesures GROUP BY t ORDER BY t")]
        else:
            hist = [{"t": r["t"], "n": r["n"]} for r in con.execute(
                "SELECT substr(timestamp, 1, 10) t, COUNT(*) n"
                " FROM mesures GROUP BY t ORDER BY t")]
        con.close()
        out = json.dumps({"totals": dict(tot), "bucket": bucket,
                          "span_days": round(span_days, 1),
                          "regs": n_regs, "csv": n_csv, "no_csv": n_regs - n_csv,
                          "alive": n_alive, "moving": n_moving,
                          "invariant": n_alive - n_moving,
                          "dead": n_dead, "possibly_dead": n_pdead,
                          "no_value": n_novalue,
                          "csv_defined": len(csv_all),
                          "csv_never_read": csv_never_read,
                          "hunt": len(hunt), "hist": hist,
                          "err_comm": tot["ncomm"] or 0,
                          "err_other": tot["nother"] or 0,
                          "err_total": (tot["ncomm"] or 0) + (tot["nother"] or 0),
                          "att_hist": att_hist, "varies_hist": varies_hist},
             ensure_ascii=False)
    elif view == "mesures":
        try:
            limit = min(int(q.get("limit", 1000)), 5000)
            offset = max(int(q.get("offset", 0)), 0)
        except ValueError:
            limit, offset = 1000, 0
        tot = dbstore.db_json("SELECT COUNT(*) n FROM mesures WHERE " + w, params)
        rows = dbstore.db_json(
            "SELECT register, timestamp, csv_id, enum, reply, uch, uch_signed, bcd,"
            " uin_le, uin_le_div10, sin_le, sin_le_div10, uin_be, uin_be_div10,"
            " uin3_le, uin3_le_div10, erreur FROM mesures WHERE " + w +
            " ORDER BY timestamp DESC LIMIT ? OFFSET ?", params + [limit, offset])
        # decoded value + unit from each register's CSV definition
        rws = json.loads(rows)
        extra_rows = []
        for r in rws:
            reg = r["register"]
            cfg = csvconfig.CFG_FMT.get(reg)
            r["val_dec"] = ""
            r["unit"] = ""
            if cfg:
                raw = r.get(cfg["col"])
                if raw not in (None, ""):
                    r["val_dec"] = fmt_display(cfg, raw)
                r["unit"] = (cfg.get("unit") or "").strip()
                r["fmt_used"] = fmt_label(cfg)
                r["has_fmt"] = True                 # charts: register with CSV format -> col dec
            # main field: positional decoding (handles leading IGN bytes)
            vp = val_from_reply(reg, r.get("reply"))
            if vp is not None:
                r["val_dec"] = str(vp)
            # mismatch: compare only a raw SQL column that unambiguously represents
            # the same unscaled field. IGN/bit offsets and dividers can make the
            # historical raw columns incomparable, which is not a real mismatch.
            r["val_mismatch"] = ""
            if cfg:
                raw = r.get(cfg["col"])
                raw = "" if raw in (None, "") else str(raw).strip()
                vm = raw_mismatch_value(reg, r.get("reply"), raw)
                if vm is not None:
                    dec = str(int(vm)) if float(vm).is_integer() else f"{vm:g}"
                    lbl = r.get("val_dec") or ""
                    r["val_mismatch"] = dec + (f" ({lbl})" if lbl and lbl != dec else "") \
                        + f" \u2260 {cfg['col']} {raw}"
            # Breakdown: one row per intermediate field (multi-value registers)
            fields = csvconfig.CFG_FIELDS.get(reg, [])
            named = [f for f in fields
                     if f.get("name") and not f["name"].startswith("_")
                     and f.get("typ") and not f["typ"].startswith("IGN")]
            if len(named) > 1 and r.get("reply"):
                dec = decode_telegram(r["reply"], fields)
                for f in dec:
                    if f.get("name") in [nf["name"] for nf in named]:
                        sub = dict(r)
                        sub["sub"] = True
                        # The warning belongs to the main field only. Do not copy
                        # it onto unrelated fields decoded from the same telegram.
                        sub["val_mismatch"] = ""
                        sub["csv_id"] = (r.get("csv_id") or "") + " \u00b7 " + f["name"]
                        v = f.get("value")
                        sub["val_dec"] = "" if v is None else str(v)
                        sub["unit"] = f.get("unit") or ""
                        sub["fmt_typ"] = f["typ"] + (
                            "/" + str(int(f["div"])) if f.get("div") and f["div"] != 1 else "") + (
                            " (" + enum_str(f.get("enum")) + ")" if f.get("enum") else "")
                        extra_rows.append(sub)
        # re-insert each sub-row right after its main row
        final = []
        for r in rws:
            final.append(r)
            for e in extra_rows:
                if e["timestamp"] == r["timestamp"] and e["reply"] == r["reply"] and "\u00b7" in (e.get("csv_id") or ""):
                    # sub-row of the same telegram (same timestamp + same reply)
                    if e["csv_id"].split(" \u00b7 ")[0] == (r.get("csv_id") or ""):
                        final.append(e)
        rows = json.dumps(final, ensure_ascii=False)
        out = '{"tot":' + str(json.loads(tot)[0]["n"]) + ',"rows":' + rows + "}"
    elif view == "registres":
        # Moving reference date (blue banner "Moving since"): the register
        # LIST (n, last value, dead classification) always covers the whole
        # history; only the "moving" indicators (distinct values, gaps) are
        # restricted to the measurements taken AFTER this date, so "moving"
        # means "changed within the lapse" and the number of registers
        # never changes. Default 2020 -> whole history.
        mv = q.get("mvsince", "")
        if not re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$", mv or ""):
            mv = ""
        tcond = " AND timestamp >= ?" if mv else ""
        ts = [mv.replace("T", " ")] if mv else []
        regcols = ["uch", "bcd", "uin_le", "uin_le_div10", "sin_le_div10",
                   "uin_be_div10", "uin3_le_div10"]
        # distinct values: empty strings excluded (empty -> value is a
        # retrieval gap, not a real value change)
        dsql = ",".join(
            f" COUNT(DISTINCT {c}) FILTER (WHERE {c} IS NOT NULL AND {c} <> ''{tcond}) d_{c}"
            for c in regcols)
        # measurements without any value (no reply): empty -> value transition
        gapsql = (" COALESCE(SUM(CASE WHEN coalesce(uch,'') = '' AND coalesce(bcd,'') = ''"
                  " AND coalesce(uin_le,'') = '' AND coalesce(uin_le_div10,'') = ''"
                  " AND coalesce(sin_le_div10,'') = '' AND coalesce(uin_be_div10,'') = ''"
                  f" AND coalesce(uin3_le_div10,'') = '' THEN 1 ELSE 0 END) FILTER (WHERE 1=1{tcond}), 0) n_gap")
        regrows = json.loads(dbstore.db_json(
            # One row per register, even if its csv_id changed over time
            # (GROUP BY register, csv_id used to display duplicate registers).
            "SELECT register, MAX(csv_id) csv_id, COUNT(*) n, MAX(timestamp) last,"
            + dsql + "," + gapsql +
            " FROM mesures WHERE " + w +
            " AND (erreur IS NULL OR erreur = '') GROUP BY register",
            # placeholder order = text order: the FILTER (>= mv) placeholders
            # come first (inside the SELECT), the WHERE w params after
            ts * (len(regcols) + 1) + list(params)))
        # Last value per register: config CSV format if defined, else auto
        con = sqlite3.connect(DB, timeout=10)
        con.row_factory = sqlite3.Row
        cols = ["uch", "bcd", "uin_le", "uin_le_div10", "sin_le_div10",
                "uin_be_div10", "uin3_le_div10"]
        dcols = ["d_" + c for c in cols]
        n_fmt = 0
        # unimplemented registers: never a real value, only 0100/empty
        # answers (dead: n_0100 >= dead_count, possibly_dead otherwise).
        # Classified from the raw telegram (reply_kind): the decoded
        # columns may be empty in rows written by the old PowerShell dump.
        # Whole history: the moving-since date must not turn registers dead.
        kinds = {}
        try:
            for reg, reply in con.execute(
                    "SELECT register, reply FROM mesures WHERE " + w, params):
                k = reply_kind(reply)
                c = kinds.setdefault(reg, [0, 0])
                if k == "val":
                    c[0] += 1
                elif k == "0100":
                    c[1] += 1
        except sqlite3.Error:
            pass
        n_dead = 0
        out_rows = []
        try:
            for r in regrows:
                reg = r["register"]
                cfg = csvconfig.CFG_FMT.get(reg)
                r["has_fmt"] = bool(cfg)      # charts: mark registers with a CSV format (col dec)
                r["n_val"], r["n_0100"] = kinds.get(reg, (0, 0))
                r["dead"] = r["n_val"] == 0 and r["n_0100"] >= config.DEAD_N
                if r["dead"]:
                    n_dead += 1
                if cfg:
                    n_fmt += 1
                last = con.execute(
                    "SELECT " + ",".join(cols) + ", reply FROM mesures"
                    " WHERE register = ? AND (erreur IS NULL OR erreur = '')"
                    # last row WITH a value: non-empty decoded columns
                    # (normal case) OR a real telegram (old PowerShell
                    # dumps left the columns empty for some lengths,
                    # e.g. 0081 answering 020101 -> positional decoding).
                    # An empty/0100 reply is a gap, not a value.
                    " AND ((" + " OR ".join("coalesce(" + c + ",'') <> ''" for c in cols) + ")"
                    " OR (reply IS NOT NULL AND reply <> '' AND reply <> '0100'))"
                    " ORDER BY timestamp DESC LIMIT 1", (reg,)).fetchone()
                if not last:
                    r["last_val"], r["fmt_used"] = "", fmt_label(cfg)
                    r["prev_val"], r["prev_ts"] = "", ""
                    r["sub"] = False
                    out_rows.append(r)
                    continue
                if cfg and cfg["col"] in cols:
                    use = cfg["col"]
                else:
                    best = max(dcols, key=lambda c: (r.get(c) or 0))
                    use = best[2:]
                val = last[use] if last[use] not in (None, "") else None
                if val is None:   # fall back to the first non-empty column
                    for c in cols:
                        if last[c] not in (None, ""):
                            val, use = last[c], c
                            break
                r["last_raw"] = ("" if val is None else str(val))
                r["last_val"] = fmt_display(cfg, val) if (val is not None and cfg) else ("" if val is None else str(val))
                # positional decoding: the main field may follow IGN bytes
                vp = val_from_reply(reg, last["reply"])
                if vp is not None:
                    r["last_val"] = str(vp)
                r["unit"] = (cfg or {}).get("unit", "") or ""
                r["fmt_used"] = fmt_label(cfg) if cfg else use
                # Previous different value: the last value that differs
                # from the current one (shows that the register varies).
                # Positional decoding: scan the previous replies and decode
                # them the same way; otherwise a single SQL query on the
                # decoded column is enough.
                r["prev_val"], r["prev_ts"] = "", ""
                cur = r["last_val"]
                if cur != "":
                    if vp is not None:
                        scan = con.execute(
                            "SELECT timestamp, reply FROM mesures"
                            " WHERE register = ? AND (erreur IS NULL OR erreur = '')"
                            " AND reply IS NOT NULL AND reply <> ''"
                            " ORDER BY timestamp DESC LIMIT 200", (reg,)).fetchall()
                        for s in scan:
                            sv = val_from_reply(reg, s["reply"])
                            if sv is not None and str(sv) != cur:
                                r["prev_val"], r["prev_ts"] = str(sv), \
                                    (s["timestamp"] or "")[:19]
                                break
                    elif val is not None:
                        pv = con.execute(
                            "SELECT " + use + " v, timestamp FROM mesures"
                            " WHERE register = ? AND (erreur IS NULL OR erreur = '')"
                            " AND " + use + " IS NOT NULL AND " + use + " <> ''"
                            " AND " + use + " <> ?"
                            " ORDER BY timestamp DESC LIMIT 1",
                            (reg, str(val))).fetchone()
                        if pv and pv["v"] not in (None, ""):
                            r["prev_val"] = fmt_display(cfg, pv["v"]) if cfg else str(pv["v"])
                            r["prev_ts"] = (pv["timestamp"] or "")[:19]
                out_rows.append(r)
                # Breakdown: a multi-value register -> one row per intermediate field
                # (anonymous fields count too; IGN = ignored fields, counted)
                fields = csvconfig.CFG_FIELDS.get(reg, [])
                valfields = [f for f in fields
                             if f.get("typ") and not f["typ"].startswith("IGN")
                             and not (f.get("name") or "").startswith("_")]
                nign = len([f for f in fields if (f.get("typ") or "").startswith("IGN")])
                if len(valfields) > 1 and last["reply"]:
                    dec = decode_telegram(last["reply"], fields)
                    ndec = len([f for f in dec if f.get("value") is not None])
                    # global row: number of decoded fields and ignored fields
                    r["fmt_used"] = (r.get("fmt_used") or "") + \
                        f" | {ndec} decoded, {nign} ignored"
                    for i, f in enumerate(dec):
                        if ((f.get("typ") or "").startswith("IGN")
                                or (f.get("name") or "").startswith("_")):
                            continue
                        sub = dict(r)
                        sub["n"] = 1
                        sub["sub"] = True
                        sub["parent"] = reg
                        sub["csv_id"] = (r.get("csv_id") or "") + " \u00b7 " + \
                            (f["name"] or f"(Anonymous {i})")
                        sub["last_raw"] = ""
                        sub["prev_val"], sub["prev_ts"] = "", ""
                        v = f.get("value")
                        sub["last_val"] = "" if v is None else str(v)
                        sub["unit"] = f.get("unit") or ""
                        sub["fmt_used"] = f["typ"] + (
                            "/" + str(int(f["div"])) if f.get("div") and f["div"] != 1 else "") + (
                            " (" + enum_str(f.get("enum")) + ")" if f.get("enum") else "")
                        out_rows.append(sub)
        finally:
            con.close()
        log(f"REGISTERS: {len(regrows)} registers, {n_fmt} with a config CSV format, "
            f"{n_dead} dead (no value, {config.DEAD_N}x 0100)")
        out = json.dumps(out_rows, ensure_ascii=False)
    elif view == "circuits":
        # CSV categories (2nd column: boiler, dhw, broadcast...)
        cs = sorted({n.split(".")[0] for n in csvconfig.CFG_NAME.values() if n and "." in n})
        out = json.dumps([{"circuit": c} for c in cs])
    elif view == "csvids":
        out = dbstore.db_json("SELECT DISTINCT csv_id FROM mesures"
                              " WHERE csv_id IS NOT NULL AND csv_id <> '' ORDER BY csv_id")
    elif view.startswith("ha_"):
        # Advanced event-driven hunt: sessions, observations, managed dumps
        # and heuristic correlation. The module never updates mesures.
        out = json.dumps(huntadv.handle(view, q), ensure_ascii=False)
    elif view == "hunt_list":
        # registers currently hunted (source of truth: sqlite, shared with --hunt)
        out = json.dumps(dbstore.hunt_list())
    elif view == "hex":
        # Raw hex command (e.g. 3c2001026226): raw reply, no decoding, no history insert
        cmd = (q.get("cmd") or "").strip().replace(" ", "").lower()
        if re.match(r"^[0-9a-f]+$", cmd) and len(cmd) % 2 == 0 and cmd:
            resp = ebusd.send_hex(cmd)
            out = json.dumps({"resp": resp, "cmd": cmd})
            log(f"HEX {cmd} -> {resp}")
        else:
            out = json.dumps({"resp": "ERR invalid command", "cmd": cmd})
    elif view in ("hunt_add", "hunt_remove"):
        reg = (q.get("reg") or "").strip().lower()
        if config.RX_ID.match(reg):
            (dbstore.hunt_add if view == "hunt_add" else dbstore.hunt_remove)(reg)
        out = json.dumps(dbstore.hunt_list())
    elif view == "read":
        # Immediate register read on the ebusd bus, with field decoding.
        # record=0 is the live-poll variant: same decoding, no history write.
        reg = q.get("reg", "")
        if config.RX_ID.match(reg):
            resp = ebusd.read_reg(reg)
            values = _read_values(reg, resp)
            if resp.startswith("ERR"):
                out = json.dumps({"resp": resp, "fields": [], **values})
            else:
                flds = decode_telegram(resp, csvconfig.CFG_FIELDS.get(reg, []))
                inserted = (dbstore.insert_measure(reg, resp)
                            if q.get("record", "1") != "0" else False)
                out = json.dumps({"resp": resp, "inserted": inserted, **values,
                                  "fields": [{"name": f["name"], "typ": f["typ"],
                                              "div": f["div"], "unit": f["unit"],
                                              "value": f["value"]} for f in flds]},
                                 ensure_ascii=False)
            log(f"READ {reg} -> {resp}" + (" (+ history)" if not resp.startswith("ERR") and out and '"inserted": true' in out else ""))
        else:
            out = json.dumps({"resp": "ERR invalid register", "fields": []})
    elif view == "recalc_save":
        # Persistent counterpart of the detail view's display-only Recalculate.
        # Requires an explicit confirmation and reloads the current CSV first.
        reg = (q.get("reg") or "").strip().lower()
        if q.get("confirm") != "1":
            out = json.dumps({"error": "Confirmation required for database recalculation."})
        elif not config.RX_ID.match(reg):
            out = json.dumps({"error": "Invalid register."})
        elif not csvconfig.load_all():
            out = json.dumps({"error": "CSV reload failed; the database was not changed."})
        else:
            out = json.dumps(dbstore.recalculate_register(reg, confirm=True), ensure_ascii=False)
    elif view == "detail":
        if q.get("reload") == "1":
            # Re-read both CSV files, then decode the stored replies again with
            # the new definitions. No measurement is inserted or updated.
            if not csvconfig.load_all():
                out = json.dumps({"error": "CSV reload failed; the previous configuration was kept."})
            else:
                log(f"CSV RELOAD before detail {q.get('reg', '')}: values recalculated from stored replies")
                out = view_detail(q, w, params)
        else:
            out = view_detail(q, w, params)
    elif view == "serie":
        reg, col = q.get("reg", ""), q.get("col", "")
        if config.RX_ID.match(reg) and col in FMT_OK:
            out = dbstore.db_json("SELECT timestamp ts, " + col + " y FROM mesures"
                                  " WHERE register = ? AND " + w + " ORDER BY timestamp",
                                  [reg] + params)
            npts = len(json.loads(out))
            log(f"TRACE register {reg} column {col}: {npts} points [{params[0]} .. {params[1]}]")
        elif config.RX_ID.match(reg) and col == "dec":
            # positional decoded value (handles IGN bytes before the field,
            # e.g. c300 pump_current_modulation absent from raw columns)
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
            # enum map of the main field: lets the front display labels on the y axis
            cfg = csvconfig.CFG_FMT.get(reg)
            emap = None
            if cfg and cfg.get("enum"):
                emap = {str(k): v for k, v in cfg["enum"].items()}
            out = json.dumps({"pts": pts, "enum": emap,
                              "text": bool(cfg and cfg.get("col") == "dec")}, ensure_ascii=False)
            log(f"TRACE register {reg} column dec: {len(pts)} points [{params[0]} .. {params[1]}]")
        else:
            out = "[]"
    else:
        out = "[]"
    print(time.strftime("%H:%M:%S"), f"/data view={view} ->",
          len(out), "bytes", f"({time.time()-t0:.2f}s)")
    return out


def view_detail(q, w, params):
    """History of one register: pagination + Excel-like filters + field defs."""
    reg = q.get("reg", "")
    # history pagination: page of 20 rows (front), 200 max
    try:
        dlimit = min(max(int(q.get("limit", 20)), 1), 200)
        doffset = max(int(q.get("offset", 0)), 0)
    except ValueError:
        dlimit, doffset = 20, 0
    # Excel-like value filters on the displayed columns (front: "dfl")
    dflts = []
    try:
        items = json.loads(q.get("dfl", "") or "[]")
        if isinstance(items, list):
            dflts = [it for it in items if isinstance(it, dict)
                     and it.get("c") in DETAIL_FCOLS
                     and it.get("o") in FILT_OPS]
    except (ValueError, TypeError):
        dflts = []
    if not config.RX_ID.match(reg):
        return '{"n":0,"fields":[],"rows":[]}'
    nall = json.loads(dbstore.db_json("SELECT COUNT(*) n FROM mesures"
                                      " WHERE register = ?", (reg,)))[0]["n"]
    if dflts:
        # filtered history: val_dec is computed per row, so fetch all,
        # enrich, filter in Python, then paginate the result
        con = sqlite3.connect(DB, timeout=10)
        con.row_factory = sqlite3.Row
        try:
            rr = con.execute("SELECT * FROM mesures WHERE register = ?"
                             " ORDER BY timestamp DESC", (reg,)).fetchall()
        finally:
            con.close()
        rws = [dict(r) for r in rr]
    else:
        rows = dbstore.db_json("SELECT * FROM mesures WHERE register = ?"
                               " ORDER BY timestamp DESC LIMIT ? OFFSET ?",
                               (reg, dlimit, doffset))
        # decoded value + unit for each history row (CSV definition)
        rws = json.loads(rows)
    fields = csvconfig.CFG_FIELDS.get(reg, [])
    multi = len([f for f in fields
                 if f.get("name") and not f["name"].startswith("_")
                 and f.get("typ") and not f["typ"].startswith("IGN")]) > 1
    for r in rws:
        cfg = csvconfig.CFG_FMT.get(reg)
        r["val_dec"] = ""
        r["unit"] = ""
        if cfg:
            raw = r.get(cfg["col"])
            if raw not in (None, ""):
                r["val_dec"] = fmt_display(cfg, raw)
            r["unit"] = (cfg.get("unit") or "").strip()
        # main field: positional decoding (handles leading IGN bytes)
        vp = val_from_reply(reg, r.get("reply"))
        if vp is not None:
            r["val_dec"] = str(vp)
        # sub-elements: one row per intermediate field of the telegram
        r["_subs"] = []
        if multi and r.get("reply"):
            for f in decode_telegram(r["reply"], fields):
                if (f.get("name") and not f["name"].startswith("_")
                        and not f["typ"].startswith("IGN")):
                    r["_subs"].append({"name": f["name"], "typ": f["typ"],
                                       "unit": f.get("unit") or "",
                                       "value": "" if f.get("value") is None else f.get("value")})
    n = nall
    if dflts:
        # Excel-like filters: keep the matching rows, then paginate
        rws = [r for r in rws
               if all(dflt_match(r, f["c"], f["o"], str(f.get("v", "")))
                      for f in dflts)]
        n = len(rws)
        rws = rws[doffset:doffset + dlimit]
        log(f"TRACE detail {reg}: filters {dflts} -> {n}/{nall} rows")
    rows = json.dumps(rws, ensure_ascii=False)
    # definitions of all CSV fields, with multi-value decoding of the last telegram
    lastreply = None
    rr = json.loads(rows)
    if rr:
        lastreply = rr[0].get("reply")
    decoded = decode_telegram(lastreply, csvconfig.CFG_FIELDS.get(reg, []))
    flds = [{"name": f["name"], "part": f["part"], "typ": f["typ"],
             "div": (f["div"] if f["div"] != int(f["div"]) else int(f["div"])),
             "unit": f["unit"], "col": f["col"], "value": f["value"],
             "vals": enum_str(f.get("enum"))}
            for f in decoded]
    return ('{"n":' + str(n)
            + ',"nall":' + str(nall)
            + ',"reloaded":' + ('true' if q.get("reload") == "1" else 'false')
            + ',"fields":' + json.dumps(flds, ensure_ascii=False)
            + ',"rows":' + rows + "}")
