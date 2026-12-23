# -*- coding: utf-8 -*-
"""ebusd TCP client: live register read (viewer) + frame-safe reply read (dump)."""
import re
import socket

from . import config


def connect(timeout=5):
    """Opens a connection to ebusd (caller sets the recv timeout)."""
    return socket.create_connection((config.EBUSD_IP, config.EBSD_PORT), timeout=timeout)


def read_command(reg):
    """Builds an ebusd read command for a 1-byte or 2-byte register ID.

    The NN byte is the ID length: 01 for ``00``, 02 for ``0007``. IDs are
    never zero-padded because padding would change the command semantics.
    """
    if not config.RX_ID.match(reg or ""):
        return ""
    return "3c2000" + f"{len(reg) // 2:02x}" + reg


def read_reg(reg):
    """Live read of a register via ebusd (hex 3c200001XX or 3c200002XXXX)."""
    cmd = read_command(reg)
    if not cmd:
        return "ERR invalid register"
    try:
        with socket.create_connection((config.EBUSD_IP, config.EBSD_PORT), timeout=2) as s:
            s.sendall(("hex " + cmd + "\r\n").encode("ascii"))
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


def send_hex(cmd):
    """Sends a raw hex command to ebusd (no spaces, no 'hex' prefix) and returns the raw reply.

    Generic building block for the viewer's probe: any telegram, e.g.
    3c20000263a2 (plain read) or 3c2001026226 (bounds).
    """
    if not re.match(r"^[0-9a-f]+$", cmd or "") or len(cmd) % 2:
        return "ERR invalid command"
    try:
        with socket.create_connection((config.EBUSD_IP, config.EBSD_PORT), timeout=2) as s:
            s.sendall(("hex " + cmd + "\r\n").encode("ascii"))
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


def recv_reply(s, reg):
    """Frame-safe read of exactly one ebusd reply for the command `hex ...reg`.

    Used by the dump loop:
    - a reply of the PREVIOUS command can still sit in the buffer
      (bus answer slower than the 2 s cap): drain it first;
    - read one complete reply (up to its "\\n"), never a timed window:
      a slow eBUS answer cannot be cut in two;
    - a stale reply can slip in between the drain and ours: give our own
      reply 0.1 s, then keep only the LAST line (the reply to THIS command;
      ebusd answers strictly in order).
    Returns the last non-empty line ("" if nothing readable).
    Propagates OSError on send (the caller reconnects).
    """
    cmd = read_command(reg)
    if not cmd:
        raise ValueError("Invalid register")
    s.sendall(f"hex {cmd}\r\n".encode("ascii"))
    s.settimeout(0)
    try:
        while s.recv(4096):
            pass
    except OSError:
        pass
    # read one complete reply (up to its "\n")
    s.settimeout(2.0)   # eBUS answer: normally < 0.5 s, 2 s hard limit
    resp = b""
    try:
        while b"\n" not in resp:
            chunk = s.recv(4096)
            if not chunk:
                break   # connection closed: reconnect on next send
            resp += chunk
    except socket.timeout:
        pass
    # short extra window for late bytes of our own reply
    s.settimeout(0.1)
    try:
        while True:
            chunk = s.recv(4096)
            if not chunk:
                break
            resp += chunk
    except socket.timeout:
        pass
    s.settimeout(0.5)
    lines = [l.strip() for l in resp.decode("ascii", "replace")
             .replace("\r", "").split("\n") if l.strip()]
    return lines[-1] if lines else ""
