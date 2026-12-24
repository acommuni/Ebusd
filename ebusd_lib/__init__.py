# -*- coding: utf-8 -*-
"""Shared modules of the ebusd project (dump + viewer).

Split of the former monolithic scripts into coherent modules:
- paths:    project paths (data, logs, viewer assets)
- config:   ebusd.conf.yaml mini-parser -> settings (IP, ports, CSV, dump)
- logutil:  log() -> console + logs/viewer.log
- csvconfig: config CSV + templates -> CFG_FMT / CFG_FIELDS / CFG_NAME / CFG_TPL
- decoding: multi-format decoding (telegrams, raw columns, reply_kind)
- ebusd:    ebusd TCP client (live read + frame-safe reply read)
- dbstore:  SQLite access (db_json, insert_measure, dead registers, startup check)
- dumpsessions: dump launch/cycle tracking and measurement links
- unitreads: viewer get/Hunt-round sessions and linked measurement reads
- huntadv:  advanced event hunt, managed dumps and correlation
- filters:  WHERE construction + Excel-like filters (SQL and Python sides)
- reglist:  register list construction for the dump (sweep/CSV/audit/errors)
- views:    /data JSON views of the viewer
- webserver: HTTP handler, port management, main() of the viewer
"""
