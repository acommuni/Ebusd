#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Rebuild historical dump sessions/cycles from existing CSV logs.

The measurements are already expected in SQLite: this script links existing
rows; it never inserts measurements and never contacts ebusd. Successful rows
are matched by timestamp, register and reply only; decoded columns and `erreur`
do not participate. Error rows use timestamp, register and error text because
their CSV has no reply.

A new cycle starts when the register number decreases AND that exact register
was already seen in the same success CSV. The second condition avoids treating
audit-range transitions as new cycles. Errors are attached by timestamp and
register membership; ambiguous errors block the session unless
``--allow-ambiguous`` is explicit.

Default mode is a read-only dry-run. ``--apply`` creates a SQLite backup,
migrates the tracking schema through ebusd_lib.dumpsessions, then imports each
ready session in one transaction. Re-running skips the same imported file.
Session IDs come from CSV filenames, the type is ``reimport`` because the
original dump options are not stored in CSV, and start/end timestamps come
from the reconstructed rows. ``done`` describes the reconstruction, not proof
that the original dump stopped cleanly.

Examples (from the project root):
    python reimport_sessions.py --only 20261222-162656
    python reimport_sessions.py --apply --only 20261222-162656
    python reimport_sessions.py --apply --report reimport-report.json

Stop active dumps before applying. Running tracked sessions are refused unless
``--allow-running`` is supplied; older untracked dumps cannot be detected.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sqlite3
import sys
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from ebusd_lib import dumpsessions

BASE = Path(__file__).resolve().parent
SUCCESS_RX = re.compile(r"^dump_registres_(\d{8}-\d{6})\.csv$")
ERROR_RX = re.compile(r"^dump_erreurs_(\d{8}-\d{6})\.csv$")
REG_RX = re.compile(r"^(?:[0-9a-f]{2}|[0-9a-f]{4})$")
TS_FORMAT = "%Y-%m-%d %H:%M:%S"
MAX_ISSUES = 50


@dataclass
class Event:
    kind: str
    reg: str
    timestamp: str
    line: int
    reply: str = ""
    erreur: str = ""
    cycle: int = -1
    rowid: Optional[int] = None

    @property
    def key(self) -> Tuple:
        if self.kind == "ok":
            return ("ok", self.reg, self.timestamp, self.reply)
        return ("err", self.reg, self.timestamp, self.erreur)


@dataclass
class Cycle:
    number: int
    events: List[Event] = field(default_factory=list)

    @property
    def started(self) -> str:
        return min(event.timestamp for event in self.events)

    @property
    def ended(self) -> str:
        return max(event.timestamp for event in self.events)

    @property
    def read(self) -> int:
        return sum(event.kind == "ok" for event in self.events)

    @property
    def errors(self) -> int:
        return sum(event.kind == "err" for event in self.events)

    @property
    def linked(self) -> int:
        return sum(event.rowid is not None for event in self.events)


@dataclass
class Plan:
    stamp: str
    session_id: str
    success_path: Optional[Path]
    error_path: Optional[Path]
    success: List[Event] = field(default_factory=list)
    errors: List[Event] = field(default_factory=list)
    cycles: List[Cycle] = field(default_factory=list)
    issues: List[str] = field(default_factory=list)
    issue_counts: Dict[str, int] = field(default_factory=lambda: defaultdict(int))
    ignored_decreases: int = 0
    status: str = "new"
    error: str = ""

    @property
    def marker(self) -> str:
        name = self.success_path.name if self.success_path else self.error_path.name
        return "reimport:" + name

    @property
    def matched(self) -> int:
        return sum(event.rowid is not None for event in self.success + self.errors)

    def add_issue(self, kind: str, message: str) -> None:
        self.issue_counts[kind] += 1
        if len(self.issues) < MAX_ISSUES:
            self.issues.append(kind + ": " + message)


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=BASE / "data" / "dump_registres.sqlite")
    parser.add_argument("--logs", type=Path, default=BASE / "logs")
    parser.add_argument("--backup-dir", type=Path, default=BASE / "data" / "backup")
    parser.add_argument("--only", help="Comma-separated CSV stamps to process")
    parser.add_argument("--apply", action="store_true", help="Write sessions and measurement links")
    parser.add_argument("--allow-missing", action="store_true",
                        help="Import a session even when some CSV rows have no SQLite match")
    parser.add_argument("--allow-ambiguous", action="store_true",
                        help="Leave ambiguous errors unlinked instead of blocking the session")
    parser.add_argument("--allow-running", action="store_true",
                        help="Override the refusal to apply while tracked sessions are running")
    parser.add_argument("--report", type=Path, help="Write the detailed JSON report to this path")
    return parser.parse_args(argv)


def canonical_timestamp(value: str, path: Path, line: int) -> str:
    text = (value or "").strip()
    try:
        return datetime.strptime(text, TS_FORMAT).strftime(TS_FORMAT)
    except ValueError:
        raise ValueError(f"{path.name}:{line}: invalid timestamp {text!r}")


def canonical_register(value: str, path: Path, line: int) -> str:
    text = (value or "").strip().lower()
    if not REG_RX.match(text):
        raise ValueError(f"{path.name}:{line}: invalid register {text!r}")
    return text


def read_events(path: Path, kind: str) -> List[Event]:
    required = {"register", "timestamp", "reply"} if kind == "ok" else {
        "register", "timestamp", "erreur"}
    events = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=";")
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path.name}: missing columns {sorted(missing)}")
        for line, row in enumerate(reader, start=2):
            if not any(isinstance(value, str) and value.strip() for value in row.values()):
                continue
            reg = canonical_register(row.get("register", ""), path, line)
            timestamp = canonical_timestamp(row.get("timestamp", ""), path, line)
            if kind == "ok":
                # Keep the reply verbatim: repeated spaces can be present in old logs.
                events.append(Event("ok", reg, timestamp, line,
                                    reply=row.get("reply") or ""))
            else:
                erreur = (row.get("erreur") or "").strip()
                if not erreur:
                    raise ValueError(f"{path.name}:{line}: empty error message")
                events.append(Event("err", reg, timestamp, line, erreur=erreur))
    return events


def detect_cycles(success: List[Event]) -> Tuple[List[Cycle], int]:
    if not success:
        return [], 0
    cycles = [Cycle(1)]
    seen = set()
    previous_number = None
    ignored_decreases = 0
    for event in success:
        number = int(event.reg, 16)
        if previous_number is not None and number < previous_number:
            if event.reg in seen:
                cycles.append(Cycle(len(cycles) + 1))
            else:
                ignored_decreases += 1
        event.cycle = len(cycles)
        cycles[-1].events.append(event)
        seen.add(event.reg)
        previous_number = number
    return cycles, ignored_decreases


def assign_errors(plan: Plan) -> None:
    if not plan.errors:
        return
    if not plan.cycles:
        for event in plan.errors:
            plan.add_issue("ambiguous_error",
                           f"line {event.line}: no success cycle for {event.reg} at {event.timestamp}")
        return

    bounds = []
    for cycle in plan.cycles:
        success_events = [event for event in cycle.events if event.kind == "ok"]
        bounds.append((min(event.timestamp for event in success_events),
                       max(event.timestamp for event in success_events),
                       {event.reg for event in success_events}))

    def choose(event: Event, candidates: List[int], gap: bool) -> Optional[int]:
        if not candidates:
            return None
        if len(candidates) == 1:
            index = candidates[0]
            # In a time gap, register membership is required; otherwise the
            # error could belong to either adjacent cycle.
            if gap and event.reg not in bounds[index][2]:
                return None
            return index
        matches = [index for index in candidates if event.reg in bounds[index][2]]
        return matches[0] if len(matches) == 1 else None

    for event in plan.errors:
        candidates = [index for index, (started, ended, _regs) in enumerate(bounds)
                      if started <= event.timestamp <= ended]
        gap = not candidates
        if gap:
            previous = [index for index, (_s, ended, _r) in enumerate(bounds)
                        if ended < event.timestamp]
            following = [index for index, (started, _e, _r) in enumerate(bounds)
                         if started > event.timestamp]
            candidates = (([previous[-1]] if previous else []) +
                          ([following[0]] if following else []))
        selected = choose(event, candidates, gap)
        if selected is None:
            numbers = [plan.cycles[index].number for index in candidates]
            plan.add_issue(
                "ambiguous_error",
                f"line {event.line}: {event.reg} at {event.timestamp}, candidate cycles {numbers}")
            continue
        event.cycle = plan.cycles[selected].number
        plan.cycles[selected].events.append(event)


def discover_plans(logs: Path, only: Optional[str]) -> List[Plan]:
    success = {}
    errors = {}
    for path in logs.glob("dump_registres_*.csv"):
        match = SUCCESS_RX.match(path.name)
        if match:
            success[match.group(1)] = path
    for path in logs.glob("dump_erreurs_*.csv"):
        match = ERROR_RX.match(path.name)
        if match:
            errors[match.group(1)] = path
    selected = None
    if only:
        selected = {item.strip() for item in only.split(",") if item.strip()}
        unknown = selected - set(success) - set(errors)
        if unknown:
            raise ValueError(f"Unknown CSV stamp(s): {sorted(unknown)}")
    plans = []
    for stamp in sorted(set(success) | set(errors)):
        if selected is not None and stamp not in selected:
            continue
        session_id = f"{stamp[:8]}-{stamp[9:]}-000000"
        plan = Plan(stamp, session_id, success.get(stamp), errors.get(stamp))
        try:
            if plan.success_path is None:
                plan.add_issue("missing_success_file", "error CSV has no matching success CSV")
            else:
                plan.success = read_events(plan.success_path, "ok")
            if plan.error_path is None:
                plan.add_issue("missing_error_file", "success CSV has no matching error CSV")
            else:
                plan.errors = read_events(plan.error_path, "err")
            if plan.success:
                plan.cycles, plan.ignored_decreases = detect_cycles(plan.success)
                assign_errors(plan)
            elif plan.errors:
                plan.add_issue("missing_success_rows", "cannot infer cycles without success rows")
        except (OSError, ValueError, csv.Error) as exc:
            plan.add_issue("csv_error", str(exc))
        plans.append(plan)
    return plans


def table_exists(con: sqlite3.Connection, name: str) -> bool:
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                       (name,)).fetchone() is not None


def has_measurement_links(con: sqlite3.Connection) -> bool:
    columns = {row[1] for row in con.execute("PRAGMA table_info(mesures)")}
    return {"dump_session_id", "dump_cycle_id"}.issubset(columns)


def db_event_keys(reg: str, timestamp: str, reply: str, erreur: str) -> Iterable[Tuple]:
    """Uses date/register/reply for successes, without requiring decoded columns."""
    reg = (reg or "").strip().lower()
    reply = reply or ""
    erreur = erreur or ""
    if reply or not erreur:
        yield ("ok", reg, timestamp, reply)
    elif erreur:
        yield ("err", reg, timestamp, erreur)


def check_existing(con: sqlite3.Connection, plan: Plan) -> None:
    if not table_exists(con, "dump_sessions"):
        return
    row = con.execute("SELECT options FROM dump_sessions WHERE id=?",
                      (plan.session_id,)).fetchone()
    if row is None:
        return
    if row[0] == plan.marker:
        plan.status = "skipped"
    else:
        plan.add_issue("session_conflict", f"session ID {plan.session_id} already exists")


def match_measurements(con: sqlite3.Connection, plan: Plan, linked_schema: bool) -> None:
    events = plan.success + plan.errors
    if not events or plan.status == "skipped":
        return
    timestamps = [event.timestamp for event in events]
    link_columns = ",dump_session_id,dump_cycle_id" if linked_schema else ""
    rows = con.execute(
        "SELECT rowid,register,timestamp,reply,erreur" + link_columns +
        " FROM mesures WHERE timestamp BETWEEN ? AND ? ORDER BY rowid",
        (min(timestamps), max(timestamps))).fetchall()
    available = defaultdict(deque)
    linked = defaultdict(list)
    for row in rows:
        rowid = row[0]
        keys = list(db_event_keys(row[1], row[2], row[3], row[4]))
        is_linked = linked_schema and (row[5] is not None or row[6] is not None)
        for key in keys:
            if is_linked:
                linked[key].append(rowid)
            else:
                available[key].append(rowid)

    for event in events:
        if event.cycle < 0:
            continue
        candidates = available.get(event.key)
        if candidates:
            event.rowid = candidates.popleft()
        elif linked.get(event.key):
            plan.add_issue("linked_conflict",
                           f"line {event.line}: {event.reg} at {event.timestamp} is already linked")
        else:
            plan.add_issue("missing_row",
                           f"line {event.line}: no SQLite match for {event.reg} at {event.timestamp}")


def blocking_issues(plan: Plan, args: argparse.Namespace) -> List[str]:
    blocked = []
    counts = plan.issue_counts
    for kind in ("csv_error", "missing_success_file", "missing_error_file",
                 "missing_success_rows", "session_conflict", "linked_conflict"):
        if counts.get(kind):
            blocked.append(kind)
    if counts.get("missing_row") and not args.allow_missing:
        blocked.append("missing_row")
    if counts.get("ambiguous_error") and not args.allow_ambiguous:
        blocked.append("ambiguous_error")
    if not plan.cycles:
        blocked.append("no_cycle")
    elif plan.matched == 0 and plan.status != "skipped":
        blocked.append("no_matched_row")
    return sorted(set(blocked))


def cycle_dict(cycle: Cycle) -> Dict:
    return {
        "cycle": cycle.number,
        "started": cycle.started,
        "ended": cycle.ended,
        "planned": len(cycle.events),
        "read": cycle.read,
        "errors": cycle.errors,
        "linked": cycle.linked,
    }


def plan_dict(plan: Plan, blocked: Sequence[str]) -> Dict:
    return {
        "stamp": plan.stamp,
        "session_id": plan.session_id,
        "file": plan.success_path.name if plan.success_path else None,
        "status": plan.status,
        "blocking": list(blocked),
        "success_rows": len(plan.success),
        "error_rows": len(plan.errors),
        "matched": plan.matched,
        "ignored_range_decreases": plan.ignored_decreases,
        "issue_counts": dict(plan.issue_counts),
        "issues": plan.issues,
        "cycles": [cycle_dict(cycle) for cycle in plan.cycles],
    }


def print_plan(item: Dict) -> None:
    cycles = item["cycles"]
    read = sum(cycle["read"] for cycle in cycles)
    errors = sum(cycle["errors"] for cycle in cycles)
    linked = sum(cycle["linked"] for cycle in cycles)
    suffix = (" blocked=" + ",".join(item["blocking"])) if item["blocking"] else ""
    print(f"{item['stamp']}: {item['status']}, cycles={len(cycles)}, "
          f"read={read}, errors={errors}, linked={linked}, "
          f"range_transitions={item['ignored_range_decreases']}{suffix}")
    for issue in item["issues"][:5]:
        print("  " + issue)
    if len(item["issues"]) > 5:
        print(f"  ... {len(item['issues'])} issue(s) shown in the JSON report")


def backup_database(con: sqlite3.Connection, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = directory / f"dump_registres_before_reimport_{stamp}.sqlite"
    destination = sqlite3.connect(str(path))
    try:
        con.backup(destination)
    finally:
        destination.close()
    return path


def apply_plan(con: sqlite3.Connection, plan: Plan) -> str:
    existing = con.execute("SELECT options FROM dump_sessions WHERE id=?",
                           (plan.session_id,)).fetchone()
    if existing is not None:
        return "skipped" if existing[0] == plan.marker else "conflict"
    cycles = plan.cycles
    started = min(cycle.started for cycle in cycles)
    ended = max(cycle.ended for cycle in cycles)
    planned = sum(len(cycle.events) for cycle in cycles)
    read = sum(cycle.read for cycle in cycles)
    errors = sum(cycle.errors for cycle in cycles)
    try:
        con.execute("BEGIN")
        con.execute(
            """INSERT INTO dump_sessions
               (id,dump_type,options,source,started,ended,status,
                registers_planned,registers_read,errors,cycles)
               VALUES (?,?,?,?,?,?,'done',?,?,?,?)""",
            (plan.session_id, "reimport", plan.marker, "script", started, ended,
             planned, read, errors, len(cycles)))
        cycle_ids = {}
        for cycle in cycles:
            cursor = con.execute(
                """INSERT INTO dump_cycles
                   (session_id,cycle_number,started,ended,status,
                    registers_planned,registers_read,errors)
                   VALUES (?,?,?,?, 'done',?,?,?)""",
                (plan.session_id, cycle.number, cycle.started, cycle.ended,
                 len(cycle.events), cycle.read, cycle.errors))
            cycle_ids[cycle.number] = cursor.lastrowid
        # Complete existing measurement rows only; never INSERT INTO mesures.
        for event in plan.success + plan.errors:
            if event.rowid is None:
                continue
            cursor = con.execute(
                """UPDATE mesures SET dump_session_id=?,dump_cycle_id=?
                   WHERE rowid=? AND dump_session_id IS NULL AND dump_cycle_id IS NULL""",
                (plan.session_id, cycle_ids[event.cycle], event.rowid))
            if cursor.rowcount != 1:
                raise RuntimeError(f"measure rowid {event.rowid} changed during import")
        con.commit()
        return "imported"
    except Exception:
        con.rollback()
        raise


def connect_database(path: Path, readonly: bool) -> sqlite3.Connection:
    if not path.is_file():
        raise ValueError(f"SQLite database not found: {path}")
    if readonly:
        uri = path.resolve().as_uri() + "?mode=ro"
        con = sqlite3.connect(uri, uri=True, timeout=30)
    else:
        con = sqlite3.connect(str(path), timeout=30)
    con.execute("PRAGMA busy_timeout=30000")
    return con


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    con = None
    report = {"mode": "apply" if args.apply else "dry-run", "sessions": []}
    try:
        plans = discover_plans(args.logs, args.only)
        con = connect_database(args.db, readonly=not args.apply)
        linked_schema = has_measurement_links(con)
        running = (con.execute("SELECT COUNT(*) FROM dump_sessions WHERE status='running'").fetchone()[0]
                   if table_exists(con, "dump_sessions") else 0)
        report["running_sessions"] = running
        report["tracking_schema_present"] = linked_schema
        if args.apply and running and not args.allow_running:
            raise RuntimeError(
                f"{running} tracked session(s) are running; stop dumps or use --allow-running")

        blocked_by_plan = {}
        for plan in plans:
            check_existing(con, plan)
            if plan.status != "skipped":
                match_measurements(con, plan, linked_schema)
                blocked = blocking_issues(plan, args)
                plan.status = "blocked" if blocked else "ready"
                blocked_by_plan[plan.stamp] = blocked
            else:
                blocked_by_plan[plan.stamp] = []

        backup = None
        if args.apply:
            ready = [plan for plan in plans if plan.status == "ready"]
            if ready:
                backup = backup_database(con, args.backup_dir)
                report["backup"] = str(backup)
                dumpsessions.ensure_schema(con)
                for plan in ready:
                    try:
                        plan.status = apply_plan(con, plan)
                        if plan.status == "conflict":
                            plan.add_issue("session_conflict", "session appeared during import")
                    except Exception as exc:
                        plan.status = "error"
                        plan.error = str(exc)
                        plan.add_issue("apply_error", str(exc))

        for plan in plans:
            item = plan_dict(plan, blocked_by_plan.get(plan.stamp, []))
            if plan.error:
                item["error"] = plan.error
            report["sessions"].append(item)
            print_plan(item)
        report["totals"] = {
            "sessions": len(plans),
            "ready": sum(plan.status == "ready" for plan in plans),
            "imported": sum(plan.status == "imported" for plan in plans),
            "skipped": sum(plan.status == "skipped" for plan in plans),
            "blocked": sum(plan.status == "blocked" for plan in plans),
            "errors": sum(plan.status == "error" for plan in plans),
        }
        print(json.dumps(report["totals"], ensure_ascii=False))
        if backup:
            print("Backup: " + str(backup))
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
        return 1 if report["totals"]["blocked"] or report["totals"]["errors"] else 0
    except Exception as exc:
        print("ERROR: " + str(exc), file=sys.stderr)
        return 2
    finally:
        if con is not None:
            con.close()


if __name__ == "__main__":
    sys.exit(main())
