"""Persistent, display-only preferences for generic reply decoding.

The global option and per-register exceptions apply only to registers without
an active CSV definition. Measurements and their stored decoded columns are
never rewritten. The preferences table is created only by an explicit setter.
"""
import re
import sqlite3

from . import csvconfig
from .paths import DB

GLOBAL_KEY = "*"
RX_REG = re.compile(r"^(?:[0-9a-f]{2}|[0-9a-f]{4})$")
_cache = None


def has_csv_definition(reg):
    """Whether any active CSV metadata defines this register."""
    return any(reg in mapping for mapping in (
        csvconfig.CFG_FMT, csvconfig.CFG_FIELDS, csvconfig.CFG_NAME))


def _read():
    con = sqlite3.connect(DB, timeout=10)
    try:
        exists = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            ("decode_preferences",)).fetchone()
        if not exists:
            return False, {}
        rows = con.execute(
            "SELECT register, ignore_first FROM decode_preferences").fetchall()
    finally:
        con.close()
    global_enabled = False
    overrides = {}
    for reg, value in rows:
        if reg == GLOBAL_KEY:
            global_enabled = bool(value)
        elif RX_REG.fullmatch(reg or ""):
            overrides[reg] = bool(value)
    return global_enabled, overrides


def _public(state):
    global_enabled, overrides = state
    return {"global": global_enabled, "overrides": dict(overrides)}


def refresh():
    """Reload preferences once per API request, without creating any table."""
    global _cache
    try:
        _cache = _read()
    except sqlite3.Error:
        # A legacy/read-only database without accessible preferences keeps the
        # historical decoding instead of making every viewer view unavailable.
        _cache = (False, {})
    return _public(_cache)


def settings():
    if _cache is None:
        refresh()
    return _public(_cache)


def ignore_first_byte(reg):
    """Effective IGN:1 display option for one register."""
    if has_csv_definition(reg):
        return False
    state = settings()
    return bool(state["overrides"].get(reg, state["global"]))


def register_state(reg):
    state = settings()
    override = state["overrides"].get(reg)
    return {
        "register": reg,
        "configured": has_csv_definition(reg),
        "global": state["global"],
        "override": override,
        "ignore_first": ignore_first_byte(reg),
    }


def _write(reg, value):
    con = sqlite3.connect(DB, timeout=10)
    try:
        con.execute(
            "CREATE TABLE IF NOT EXISTS decode_preferences ("
            "register TEXT PRIMARY KEY, ignore_first INTEGER NOT NULL)")
        if value is None:
            con.execute("DELETE FROM decode_preferences WHERE register=?", (reg,))
        else:
            con.execute(
                "INSERT INTO decode_preferences (register,ignore_first) VALUES (?,?) "
                "ON CONFLICT(register) DO UPDATE SET ignore_first=excluded.ignore_first",
                (reg, int(bool(value))))
        con.commit()
    finally:
        con.close()
    refresh()


def set_global(enabled):
    _write(GLOBAL_KEY, bool(enabled))


def set_override(reg, enabled):
    """Set True/False, or None to follow the global option again."""
    reg = str(reg or "").strip().lower()
    if not RX_REG.fullmatch(reg):
        raise ValueError("Invalid register.")
    if has_csv_definition(reg):
        raise ValueError("Registers with a CSV definition always use that definition.")
    _write(reg, None if enabled is None else bool(enabled))
