# -*- coding: utf-8 -*-
"""Viewer HTTP server (localhost only): routes, port management, main().

BACKEND architecture: this server queries SQLite (stdlib module) and serves
JSON (/data). No database transfer nor sql.js/WASM in the browser.
"""
import json
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import config, csvconfig, dbstore, ebusd, views
from .logutil import log
from .paths import ASSETS, DB, HTML, HUNT_JS, clean_pycache


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass  # custom logging below

    # ---- response helpers ----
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
        # read with retries: the dump writes to the database continuously
        for _ in range(6):
            try:
                with open(path, "rb") as f:
                    self._send(200, f.read(), ctype)
                return
            except OSError:
                time.sleep(0.25)
        self._send(503, b"read failed (lock?)", "text/plain")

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
            elif route == "/hunt_advanced.js":
                self.send_file(HUNT_JS, "application/javascript; charset=utf-8")
            elif route == "/poll":
                resp = ebusd.read_reg(q.get("reg", ""))
                if not resp.startswith("ERR"):
                    log(f"LIVE {q.get('reg', '')} -> {resp}")
                self._send(200, resp.encode("utf-8"), "text/plain; charset=utf-8")
            elif route == "/data":
                self._send(200, views.dispatch(q).encode("utf-8"),
                           "application/json; charset=utf-8")
            else:
                self._send(404, b"not found", "text/plain")
        except BrokenPipeError:
            pass
        except Exception as e:  # never let the server crash
            try:
                self.send_json({"error": str(e)}, 500)
            except Exception:
                pass
            print(time.strftime("%H:%M:%S"), "/data ERROR:", e)


def port_busy(p):
    """True if a process already listens on this port (e.g. an old viewer)."""
    try:
        with socket.create_connection(("127.0.0.1", p), timeout=0.3):
            return True
    except OSError:
        return False


def _netstat_pids(p):
    """PIDs of the processes LISTENING on TCP port p, from netstat output.
    Works on bytes + replace decoding: netstat writes in the OEM code page
    (cp850/cp437), and text=True would raise UnicodeDecodeError (swallowed
    later => the old viewer was never found and never stopped)."""
    pids = set()
    try:
        raw = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True,
                             timeout=10).stdout or b""
        for line in raw.decode("utf-8", errors="replace").splitlines():
            f = line.split()
            # TCP  127.0.0.1:8787  0.0.0.0:0  LISTENING  1234
            if (len(f) >= 5 and f[0].upper() == "TCP"
                    and ":" in f[1] and f[1].rsplit(":", 1)[-1] == str(p)
                    and f[3].upper() == "LISTENING" and f[4].isdigit()):
                pids.add(f[4])
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    if not pids:
        # retry without the protocol filter (older/localized netstat variants)
        try:
            raw = subprocess.run(["netstat", "-ano"], capture_output=True,
                                 timeout=10).stdout or b""
            for line in raw.decode("utf-8", errors="replace").splitlines():
                f = line.split()
                if (len(f) >= 5 and f[0].upper() == "TCP"
                        and ":" in f[1] and f[1].rsplit(":", 1)[-1] == str(p)
                        and f[3].upper() == "LISTENING" and f[4].isdigit()):
                    pids.add(f[4])
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return pids


def kill_port_owner(p):
    """Finds and kills the process listening on TCP port p (an old viewer
    instance still serving outdated code). Best effort:
    Windows: netstat -ano + taskkill; Linux/macOS: fuser or lsof + kill.
    Returns the list of killed PIDs (empty if not found / not killed)."""
    pids = _netstat_pids(p)
    if not pids and os.name != "nt":
        for cmd in (["fuser", f"{p}/tcp"], ["lsof", "-t", "-i", f"tcp:{p}"]):
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
                pids = set((r.stdout or "").split())
                if pids:
                    break
            except (OSError, subprocess.SubprocessError):
                continue
    killed = []
    for pid in pids:
        try:
            if os.name == "nt":
                r = subprocess.run(["taskkill", "/PID", pid, "/F"],
                                   capture_output=True, timeout=10)
                if r.returncode == 0:
                    killed.append(pid)
            else:
                subprocess.run(["kill", "-9", pid],
                               capture_output=True, timeout=10)
                killed.append(pid)
        except (OSError, subprocess.SubprocessError):
            pass
    return killed


def main():
    n = clean_pycache()
    if n:
        log(f"Python cache cleaned ({n} __pycache__ directory)")
    csvconfig.load_all()
    # echo the loaded configuration (console + logs\viewer.log)
    log(f"Configuration: ebusd {config.EBUSD_IP}:{config.EBSD_PORT} ({config.CONF_SRC})")
    log(f"Configuration: viewer port {config.VIEWER_PORT}, CSV {os.path.relpath(config.CFG_CSV, config.BASE)},"
        f" templates {os.path.relpath(config.CFG_TPLF, config.BASE)}")
    dbstore.check_db()
    if not os.path.exists(DB):
        print("Database not found:", DB)
        sys.exit(1)
    server = None
    for p in range(config.VIEWER_PORT, config.VIEWER_PORT + 5):
        # startup check: another process listening on this port is an older
        # viewer still serving outdated code -> stop it, then take the port.
        if port_busy(p):
            print(f"Port {p} already in use: stopping the old viewer...")
            log(f"Port {p} already in use: killing the listener (old viewer?)")
            killed = kill_port_owner(p)
            if killed:
                print("  stopped PID(s):", ", ".join(killed))
                # wait until the OS releases the port (up to ~5 s)
                for _ in range(20):
                    if not port_busy(p):
                        break
                    time.sleep(0.25)
            if port_busy(p):
                print("=" * 72)
                print(f"WARNING: port {p} is still in use and could not be freed.")
                print("Close the other process manually; trying the next port.")
                print("=" * 72)
                continue
        try:
            server = ThreadingHTTPServer(("127.0.0.1", p), Handler)
            print(f"Viewer: http://localhost:{p}/  (Ctrl+C to stop)")
            break
        except OSError:
            continue
    if not server:
        print("Cannot open a local port (%d-%d in use). Close old viewers."
              % (config.VIEWER_PORT, config.VIEWER_PORT + 4))
        sys.exit(1)
    threading.Timer(0.5, lambda: webbrowser.open(f"http://localhost:{server.server_address[1]}/")).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")
        server.shutdown()
