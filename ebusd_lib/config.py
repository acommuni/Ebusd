# -*- coding: utf-8 -*-
"""Configuration from ebusd.conf.yaml (minimal parser, no dependency).

Sections handled (same keys as the legacy PowerShell parser):
- ebusd: ip, port
- viewer: port
- csv: file, templates
- audit: ranges
- dump: registers, speed, dead_count
Loaded once at import; fallback values if the file is missing.
"""
import os
import re

from .paths import BASE

# Fallback values without conf; the real values live in ebusd.conf.yaml
EBUSD_IP = "127.0.0.1"
EBSD_PORT = 8888
VIEWER_PORT = 8787
DEAD_N = 10          # never a value + N x 0100 => dead/unimplemented (conf: dump.dead_count)
DUMP_SPEED = 4.2     # initial average reg/s (conf: dump.speed)
AUDIT_RANGES = None  # conf: audit.ranges -> ["0000-0fff", ...]
CFG_CSV = None
CFG_TPLF = None
DUMP_LIST = None     # explicit dump registers (conf: dump.registers)
RX_ID = re.compile(r"^[0-9a-f]{4}$")

_conf = os.path.join(BASE, "ebusd.conf.yaml")
CONF_SRC = "ebusd.conf.yaml" if os.path.exists(_conf) else "fallback values"
if os.path.exists(_conf):
    sec = ""
    rx_sec = re.compile(r"^([A-Za-z_]+):\s*$")
    rx_kv = re.compile(r"^\s*([A-Za-z_]+):\s*(.+?)\s*$")
    with open(_conf, encoding="utf-8") as f:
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
                        EBUSD_IP = v
                    elif k == "port":
                        EBSD_PORT = int(v)
                elif sec == "viewer" and k == "port":
                    VIEWER_PORT = int(v)
                elif sec == "csv" and k == "file":
                    CFG_CSV = os.path.join(BASE, v)
                elif sec == "csv" and k == "templates":
                    CFG_TPLF = os.path.join(BASE, v)
                elif sec == "audit" and k == "ranges":
                    AUDIT_RANGES = [x.strip() for x in v.split(",") if x.strip()]
                elif sec == "dump":
                    if k == "registers":
                        # explicit list: "6847, 7647, 0120" (comments tolerated)
                        DUMP_LIST = [x.strip().split()[0] for x in v.split(",")
                                     if x.strip() and RX_ID.match(x.strip().split()[0])]
                    elif k == "speed":
                        try:
                            DUMP_SPEED = float(v)
                        except ValueError:
                            pass
                    elif k == "dead_count":
                        try:
                            DEAD_N = max(1, int(v))
                        except ValueError:
                            pass
if not CFG_CSV or not os.path.exists(CFG_CSV):
    CFG_CSV = os.path.join(BASE, "mira_master_20260307", "mira_c_green_custom.csv")
if not CFG_TPLF:
    CFG_TPLF = os.path.join(BASE, "mira_master_20260307", "_templates.csv")
