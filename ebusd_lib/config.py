# -*- coding: utf-8 -*-
"""Configuration from ebusd.conf.yaml (minimal parser, no dependency).

Sections handled (same keys as the legacy PowerShell parser):
- ebusd: ip, port
- viewer: port
- csv: file, templates
- audit: ranges
- dump: registers, speed, dead_count, session_timeout_hours
Loaded once at import; fallback values if the file is missing.
"""
import math
import os
import re

from .paths import BASE

# Fallback values without conf; the real values live in ebusd.conf.yaml
EBUSD_IP = "127.0.0.1"
EBSD_PORT = 8888
VIEWER_PORT = 8787
DEAD_N = 10          # never a value + N x 0100 => dead/unimplemented (conf: dump.dead_count)
DUMP_SPEED = 4.2     # initial average reg/s (conf: dump.speed)
SESSION_TIMEOUT_HOURS = 3.0  # inactivity before a running dump is stopped; 0 disables
AUDIT_RANGES = None  # conf: audit.ranges -> ["0000-0fff", ...]
CFG_CSV = None
CFG_TPLF = None
DUMP_LIST = None     # explicit dump registers (conf: dump.registers)
RX_ID = re.compile(r"^(?:[0-9a-f]{2}|[0-9a-f]{4})$")

_conf = os.path.join(BASE, "ebusd.conf.yaml")
CONF_SRC = "ebusd.conf.yaml" if os.path.exists(_conf) else "fallback values"


class _NoStdin(Exception):
    """Raised by _ask when no interactive stdin is available."""


def _ask(prompt):
    """input() wrapper; raises _NoStdin when stdin is unusable
    (GUI launch, service...) so the wizard aborts instead of looping."""
    try:
        return input(prompt).strip()
    except (EOFError, OSError):
        raise _NoStdin


def _create_conf_interactive():
    """No ebusd.conf.yaml: offer to create one from the example template.

    Asks for the ebusd IP (mandatory) and port (default 8888), then writes
    ebusd.conf.yaml from ebusd.conf.example.yaml with the two values in.
    Refusing or a missing stdin keeps the fallback values."""
    tpl = os.path.join(BASE, "ebusd.conf.example.yaml")
    if not os.path.isfile(tpl):
        return
    try:
        ans = _ask("ebusd.conf.yaml not found. "
                   "Create it from ebusd.conf.example.yaml? [Y/n] ")
        if ans.lower() in ("n", "no"):
            return
        rx_ip = re.compile(r"^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$")
        rx_host = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]*$")   # or hostname

        def _ip_err(s):
            m = rx_ip.match(s)
            if m:
                if all(0 <= int(g) <= 255 for g in m.groups()):
                    return None
                return "each IPv4 octet must be 0-255"
            if re.match(r"^[\d.]+$", s):
                return "incomplete or invalid IPv4 (4 octets 0-255)"
            return None if rx_host.match(s) else "not an IPv4 or a hostname"

        ip = ""
        while not ip:
            ip = _ask("ebusd IP address (required, e.g. 192.168.1.50): ")
            if ip:
                err = _ip_err(ip)
                if err:
                    print(f"  {ip!r}: {err}, try again.")
                    ip = ""
        port = ""
        while not port:
            p = _ask("ebusd port [8888]: ")
            if not p:
                port = "8888"
            else:
                try:
                    n = int(p)
                    if not 1 <= n <= 65535:
                        raise ValueError
                    port = str(n)
                except ValueError:
                    print(f"  {p!r} is not a valid port (1-65535), try again.")
        with open(tpl, encoding="utf-8") as f:
            txt = f.read()
        txt = txt.replace("ip: 192.168.x.x", "ip: " + ip, 1)
        txt = txt.replace("port: 8888", "port: " + port, 1)
        with open(_conf, "w", encoding="utf-8", newline="") as f:
            f.write(txt)
        print(f"Configuration written: {_conf}")
    except _NoStdin:
        print("No interactive console available: using fallback values. "
              "Copy ebusd.conf.example.yaml to ebusd.conf.yaml to configure.")
    except OSError as e:
        print(f"WARNING: could not write {_conf}: {e} (using fallback values)")


if not os.path.exists(_conf):
    _create_conf_interactive()
    if os.path.exists(_conf):
        CONF_SRC = "ebusd.conf.yaml"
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
                    elif k == "session_timeout_hours":
                        try:
                            value = float(v)
                            if math.isfinite(value) and value >= 0:
                                SESSION_TIMEOUT_HOURS = value
                        except ValueError:
                            pass
if not CFG_CSV or not os.path.exists(CFG_CSV):
    CFG_CSV = os.path.join(BASE, "mira_master_20260307", "mira_c_green_custom.csv")
if not CFG_TPLF:
    CFG_TPLF = os.path.join(BASE, "mira_master_20260307", "_templates.csv")
