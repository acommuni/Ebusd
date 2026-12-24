# -*- coding: utf-8 -*-
"""Synthetic tests for dump session/cycle tracking; never uses the real DB/bus."""
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

from ebusd_lib import csvconfig, dbstore, decodeprefs, dumpsessions, unitreads, views
from dump_registres import dump_kind, dump_options, insert_measure_batch


class DumpSessionTests(unittest.TestCase):

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.db_path = os.path.join(self.tempdir.name, "dump_sessions_test.sqlite")
        patcher = mock.patch.object(dumpsessions, "DB", self.db_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        con = sqlite3.connect(self.db_path)
        con.execute("CREATE TABLE mesures (register TEXT,timestamp TEXT,reply TEXT,erreur TEXT)")
        con.execute("INSERT INTO mesures VALUES ('00','2025-01-01 00:00:00','0100','')")
        con.execute("""CREATE TABLE hunt_runs (
                       id INTEGER PRIMARY KEY,dump_session_id TEXT,
                       dump_date TEXT,date_source TEXT)""")
        con.execute("INSERT INTO hunt_runs (id) VALUES (7)")
        con.commit()
        con.close()

    def connect(self):
        return sqlite3.connect(self.db_path)

    def test_migration_is_idempotent_and_preserves_legacy_measures(self):
        dumpsessions.ensure_schema()
        dumpsessions.ensure_schema()
        con = self.connect()
        try:
            columns = {row[1] for row in con.execute("PRAGMA table_info(mesures)")}
            self.assertIn("dump_session_id", columns)
            self.assertIn("dump_cycle_id", columns)
            legacy = con.execute(
                "SELECT dump_session_id,dump_cycle_id FROM mesures").fetchone()
            self.assertEqual(legacy, (None, None))
            self.assertIsNotNone(con.execute(
                "SELECT 1 FROM sqlite_master WHERE name='dump_sessions'").fetchone())
            self.assertIsNotNone(con.execute(
                "SELECT 1 FROM sqlite_master WHERE name='dump_cycles'").fetchone())
        finally:
            con.close()

    def test_session_cycles_measure_links_totals_and_hunt_date(self):
        started = datetime(2026, 1, 2, 3, 4, 5)
        con = self.connect()
        try:
            sid = dumpsessions.start_session(
                con, "hunt", started, 2, source="advanced-hunt",
                options="hunt,minutes-30", hunt_run_id=7,
                session_id="20260102-030405-000001")
            self.assertEqual(sid, "20260102-030405-000001")
            first = dumpsessions.start_cycle(con, sid, 1, started, 2)
            con.execute("INSERT INTO mesures VALUES (?,?,?,?,?,?)",
                        ("00", "2026-01-02 03:04:06", "0100", "", sid, first))
            dumpsessions.finish_cycle(
                con, first, datetime(2026, 1, 2, 3, 5, 5), "done", 1, 0)
            second = dumpsessions.start_cycle(
                con, sid, 2, datetime(2026, 1, 2, 3, 6, 5), 2)
            con.execute("INSERT INTO mesures VALUES (?,?,?,?,?,?)",
                        ("01", "2026-01-02 03:06:06", "ERR", "bus", sid, second))
            dumpsessions.finish_cycle(
                con, second, datetime(2026, 1, 2, 3, 7, 5), "done", 0, 1)
            dumpsessions.finish_session(
                con, sid, datetime(2026, 1, 2, 3, 8, 5), "done")
            linked = con.execute(
                "SELECT dump_session_id,dump_date,date_source FROM hunt_runs WHERE id=7").fetchone()
            self.assertEqual(linked, (sid, "2026-01-02 03:04:05", "script"))
        finally:
            con.close()

        listed = dumpsessions.list_sessions()["sessions"]
        self.assertEqual(len(listed), 1)
        session = listed[0]
        self.assertEqual(session["dump_type"], "hunt")
        self.assertEqual(session["source"], "advanced-hunt")
        self.assertEqual(session["n_cycles"], 2)
        self.assertEqual(session["n_measures"], 2)
        self.assertEqual(session["registers_read"], 1)
        self.assertEqual(session["errors"], 1)
        self.assertEqual(session["status"], "done")
        self.assertEqual(session["ended"], "2026-01-02 03:08:05")

        detail = dumpsessions.get_session(sid)
        self.assertEqual([c["cycle_number"] for c in detail["cycles"]], [1, 2])
        self.assertEqual([c["n_measures"] for c in detail["cycles"]], [1, 1])
        self.assertEqual(detail["cycles"][0]["started"], "2026-01-02 03:04:05")
        self.assertEqual(detail["cycles"][0]["ended"], "2026-01-02 03:05:05")
        self.assertEqual(detail["cycles"][1]["errors"], 1)

    def test_inactivity_timeout_closes_only_stale_sessions_and_preserves_measures(self):
        con = self.connect()
        try:
            con.execute("ALTER TABLE hunt_runs ADD COLUMN status TEXT NOT NULL DEFAULT 'running'")
            con.execute("ALTER TABLE hunt_runs ADD COLUMN ended TEXT")
            started = datetime(2026, 1, 2, 0, 0, 0)
            stale = dumpsessions.start_session(
                con, "full", started, 1, hunt_run_id=7,
                session_id="20260102-000000-000001")
            stale_cycle = dumpsessions.start_cycle(con, stale, 1, started, 1)
            active = dumpsessions.start_session(
                con, "full", started, 1, session_id="20260102-000000-000002")
            active_cycle = dumpsessions.start_cycle(con, active, 1, started, 1)
            for sid, cycle, timestamp in (
                    (stale, stale_cycle, "2026-01-02 02:00:00"),
                    (active, active_cycle, "2026-01-02 02:00:01")):
                con.execute(
                    """INSERT INTO mesures
                       (register,timestamp,reply,erreur,dump_session_id,dump_cycle_id)
                       VALUES ('00',?, '0100','',?,?)""",
                    (timestamp, sid, cycle))
            before = con.execute("SELECT * FROM mesures ORDER BY rowid").fetchall()

            expired = dumpsessions.expire_stale_sessions(
                con, now=datetime(2026, 1, 2, 5, 0, 0), timeout_hours=3)

            self.assertEqual(expired, [stale])
            self.assertEqual(con.execute(
                "SELECT status,ended FROM dump_sessions WHERE id=?", (stale,)).fetchone(),
                ("stopped", "2026-01-02 05:00:00"))  # Exact 3 h boundary.
            self.assertEqual(con.execute(
                "SELECT status,ended FROM dump_cycles WHERE id=?", (stale_cycle,)).fetchone(),
                ("stopped", "2026-01-02 05:00:00"))
            self.assertEqual(con.execute(
                "SELECT status,ended FROM hunt_runs WHERE id=7").fetchone(),
                ("stopped", "2026-01-02 05:00:00"))
            self.assertEqual(con.execute(
                "SELECT status,ended FROM dump_sessions WHERE id=?", (active,)).fetchone(),
                ("running", None))  # One second of recent activity is enough.
            self.assertEqual(con.execute(
                "SELECT status,ended FROM dump_cycles WHERE id=?", (active_cycle,)).fetchone(),
                ("running", None))
            self.assertEqual(con.execute(
                "SELECT * FROM mesures ORDER BY rowid").fetchall(), before)
        finally:
            con.close()

    def test_zero_timeout_disables_inactivity_reconciliation(self):
        con = self.connect()
        try:
            sid = dumpsessions.start_session(
                con, "full", datetime(2026, 1, 2), 1,
                session_id="20260102-000000-000003")
            expired = dumpsessions.expire_stale_sessions(
                con, now=datetime(2026, 1, 3), timeout_hours=0)
            self.assertEqual(expired, [])
            self.assertEqual(con.execute(
                "SELECT status FROM dump_sessions WHERE id=?", (sid,)).fetchone()[0],
                "running")
        finally:
            con.close()

    def test_list_and_detail_reconcile_with_configured_timeout(self):
        con = self.connect()
        try:
            sid = dumpsessions.start_session(
                con, "full", datetime(2026, 1, 2), 1,
                session_id="20260102-000000-000004")
        finally:
            con.close()
        with mock.patch.object(dumpsessions.config, "SESSION_TIMEOUT_HOURS", 3), \
                mock.patch.object(dumpsessions, "_now",
                                  return_value=datetime(2026, 1, 2, 4)):
            listed = dumpsessions.list_sessions()["sessions"][0]
            detail = dumpsessions.get_session(sid)["session"]
        self.assertEqual(listed["status"], "stopped")
        self.assertEqual(listed["ended"], "2026-01-02 03:00:00")
        self.assertEqual(detail["status"], "stopped")

    def test_explicit_stop_closes_an_orphaned_running_cycle(self):
        con = self.connect()
        try:
            started = datetime(2026, 1, 2, 0, 0, 0)
            sid = dumpsessions.start_session(
                con, "full", started, 1, session_id="20260102-000000-000005")
            cycle = dumpsessions.start_cycle(con, sid, 1, started, 1)
            dumpsessions.finish_session(
                con, sid, datetime(2026, 1, 2, 1), "stopped")
            self.assertEqual(con.execute(
                "SELECT status,ended FROM dump_sessions WHERE id=?", (sid,)).fetchone(),
                ("stopped", "2026-01-02 01:00:00"))
            self.assertEqual(con.execute(
                "SELECT status,ended FROM dump_cycles WHERE id=?", (cycle,)).fetchone(),
                ("stopped", "2026-01-02 01:00:00"))
        finally:
            con.close()

    def test_script_batch_insert_links_successes_and_errors(self):
        path = os.path.join(self.tempdir.name, "batch_test.sqlite")
        con = sqlite3.connect(path)
        try:
            con.execute("""CREATE TABLE mesures (
                register TEXT,timestamp TEXT,reply TEXT,csv_id TEXT,enum TEXT,
                nn TEXT,ign TEXT,uch TEXT,uch_signed TEXT,uin_le TEXT,
                uin_le_div10 TEXT,sin_le TEXT,sin_le_div10 TEXT,uin_be TEXT,
                uin_be_div10 TEXT,bcd TEXT,uin3_le TEXT,uin3_le_div10 TEXT,
                erreur TEXT)""")
            sid = dumpsessions.start_session(
                con, "full", datetime(2026, 1, 2, 3, 4, 5), 2,
                session_id="20260102-030405-000002")
            cycle_id = dumpsessions.start_cycle(
                con, sid, 1, datetime(2026, 1, 2, 3, 4, 5), 2)
            success = ";".join([
                "00", "2026-01-02 03:04:06", "0100", "boiler.x", "", "1", "",
                "2", "2", "3", "0.3", "3", "0.3", "768", "76.8", "0", "3", "0.3",
            ])
            error = "01;2026-01-02 03:04:07;;bus"
            insert_measure_batch(con, [success], [error], sid, cycle_id)
            con.commit()
            rows = con.execute(
                """SELECT register,dump_session_id,dump_cycle_id,reply,erreur
                   FROM mesures ORDER BY rowid""").fetchall()
            self.assertEqual(rows, [
                ("00", sid, cycle_id, "0100", None),
                ("01", sid, cycle_id, None, "bus"),
            ])
        finally:
            con.close()

    def test_session_id_preserves_launch_microseconds(self):
        expected = "20260102-030405-123456"
        self.assertEqual(dumpsessions.new_session_id(
            datetime(2026, 1, 2, 3, 4, 5, 123456)), expected)
        self.assertEqual(dumpsessions.new_session_id(
            "2026-01-02T03:04:05.123456"), expected)

    def args(self, **changes):
        values = {name: False for name in (
            "hunt", "csv_only", "live_only", "exclude_dead", "errors_only",
            "list", "least_first", "exclude_errors")}
        values["minutes"] = 30.0
        values.update(changes)
        return SimpleNamespace(**values)

    def test_dump_types_and_options(self):
        cases = [
            ({}, "full"),
            ({"csv_only": True}, "csv"),
            ({"exclude_dead": True}, "alive"),
            ({"live_only": True}, "alive"),
            ({"hunt": True, "list": True}, "hunt"),
            ({"errors_only": True}, "errors"),
            ({"list": True}, "list"),
            ({"least_first": True}, "least"),
        ]
        for flags, expected in cases:
            with self.subTest(expected=expected, flags=flags):
                self.assertEqual(dump_kind(self.args(**flags)), expected)
        options = dump_options(self.args(csv_only=True, least_first=True))
        self.assertEqual(options, "csv-only,least-first,minutes-30")


class UnitReadTests(unittest.TestCase):
    """Viewer unit sessions, always on a full synthetic mesures schema."""

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.db_path = os.path.join(self.tempdir.name, "unit_reads_test.sqlite")
        for target in (unitreads, dbstore, decodeprefs, dumpsessions):
            patcher = mock.patch.object(target, "DB", self.db_path)
            patcher.start()
            self.addCleanup(patcher.stop)
        for name in ("CFG_FMT", "CFG_FIELDS", "CFG_NAME", "CFG_TPL", "CFG_LINES", "CFG_KINDS"):
            patcher = mock.patch.object(csvconfig, name, {})
            patcher.start()
            self.addCleanup(patcher.stop)
        for target in (dbstore, views):
            patcher = mock.patch.object(target, "log", lambda *_args: None)
            patcher.start()
            self.addCleanup(patcher.stop)
        decodeprefs.refresh()
        con = sqlite3.connect(self.db_path)
        try:
            con.execute("""CREATE TABLE mesures (
                register TEXT,timestamp TEXT,reply TEXT,csv_id TEXT,enum TEXT,
                nn TEXT,ign TEXT,uch TEXT,uch_signed TEXT,uin_le TEXT,
                uin_le_div10 TEXT,sin_le TEXT,sin_le_div10 TEXT,uin_be TEXT,
                uin_be_div10 TEXT,bcd TEXT,uin3_le TEXT,uin3_le_div10 TEXT,
                erreur TEXT)""")
            con.commit()
        finally:
            con.close()
        dumpsessions.ensure_schema()

    def connect(self):
        return sqlite3.connect(self.db_path)

    def test_direct_get_api_links_measure_and_closes_session(self):
        with mock.patch.object(unitreads.ebusd, "read_reg", return_value="0100") as read:
            result = json.loads(views.dispatch({"view": "read", "reg": "00"}))
        read.assert_called_once_with("00")
        self.assertTrue(result["inserted"])
        self.assertEqual(result["status"], "done")
        self.assertEqual(result["registers_read"], 1)
        self.assertEqual(result["errors"], 0)
        con = self.connect()
        try:
            measure = con.execute(
                "SELECT dump_session_id,dump_cycle_id FROM mesures").fetchone()
            self.assertEqual(measure, (result["dump_session_id"],
                                      result["dump_cycle_id"]))
            session = con.execute(
                """SELECT dump_type,source,status,registers_planned,
                          registers_read,errors,cycles FROM dump_sessions""").fetchone()
            self.assertEqual(session, ("get", "viewer", "done", 1, 1, 0, 1))
            cycle = con.execute(
                """SELECT cycle_number,status,registers_planned,registers_read,errors
                   FROM dump_cycles""").fetchone()
            self.assertEqual(cycle, (1, "done", 1, 1, 0))
        finally:
            con.close()
        rows = json.loads(views.dispatch({"view": "mesures"}))["rows"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["dump_session_id"], result["dump_session_id"])
        self.assertEqual(rows[0]["dump_cycle_id"], result["dump_cycle_id"])
        self.assertEqual(rows[0]["cycle_number"], 1)

    def test_hunt_round_api_counts_success_and_bus_error(self):
        unit = json.loads(views.dispatch({
            "view": "dump_unit_start", "planned": "2", "once": "1",
            "interval": "1000", "maximum": "5", "scope": "selected"}))
        with mock.patch.object(unitreads.ebusd, "read_reg",
                               side_effect=["0100", "ERR no signal"]):
            first = json.loads(views.dispatch({
                "view": "read", "reg": "00",
                "dump_session_id": unit["dump_session_id"],
                "dump_cycle_id": unit["dump_cycle_id"]}))
            second = json.loads(views.dispatch({
                "view": "read", "reg": "01",
                "dump_session_id": unit["dump_session_id"],
                "dump_cycle_id": unit["dump_cycle_id"]}))
        summary = json.loads(views.dispatch({
            "view": "dump_unit_finish",
            "dump_session_id": unit["dump_session_id"],
            "dump_cycle_id": unit["dump_cycle_id"]}))
        self.assertTrue(first["inserted"])
        self.assertFalse(second["inserted"])
        self.assertEqual(second["resp"], "ERR no signal")
        self.assertEqual(summary["status"], "done")
        self.assertEqual(summary["registers_read"], 1)
        self.assertEqual(summary["errors"], 1)
        con = self.connect()
        try:
            session = con.execute(
                """SELECT dump_type,source,options,status,registers_read,errors,cycles
                   FROM dump_sessions""").fetchone()
            self.assertEqual(session, (
                "hunt_once", "viewer", "interval-1000,max-5,scope-selected",
                "done", 1, 1, 1))
            self.assertEqual(con.execute(
                "SELECT COUNT(*) FROM mesures WHERE dump_cycle_id=?",
                (unit["dump_cycle_id"],)).fetchone()[0], 1)
        finally:
            con.close()

    def test_periodic_hunt_start_uses_hunt_poll_type(self):
        unit = json.loads(views.dispatch({
            "view": "dump_unit_start", "planned": "1", "once": "0",
            "interval": "5000", "maximum": "10", "scope": "all"}))
        summary = json.loads(views.dispatch({
            "view": "dump_unit_finish",
            "dump_session_id": unit["dump_session_id"],
            "dump_cycle_id": unit["dump_cycle_id"]}))
        self.assertEqual(summary["status"], "error")
        con = self.connect()
        try:
            session = con.execute(
                """SELECT dump_type,source,options,status,registers_read,errors
                   FROM dump_sessions WHERE id=?""",
                (unit["dump_session_id"],)).fetchone()
            self.assertEqual(session, (
                "hunt_poll", "viewer", "interval-5000,max-10,scope-all",
                "error", 0, 1))
        finally:
            con.close()

    def test_get_without_measure_closes_as_error(self):
        with mock.patch.object(unitreads.ebusd, "read_reg",
                               return_value="ERR no signal"):
            result = json.loads(views.dispatch({"view": "read", "reg": "01"}))
        self.assertFalse(result["inserted"])
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["registers_read"], 0)
        self.assertEqual(result["errors"], 1)
        con = self.connect()
        try:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM mesures").fetchone()[0], 0)
            self.assertEqual(con.execute(
                "SELECT status FROM dump_sessions").fetchone()[0], "error")
            self.assertEqual(con.execute(
                "SELECT status FROM dump_cycles").fetchone()[0], "error")
        finally:
            con.close()

    def test_finish_unit_retries_after_partial_close(self):
        unit = unitreads.start_unit("get", 1)
        real_finish = unitreads.dumpsessions.finish_session
        attempts = {"n": 0}

        def flaky_finish(con, session_id, ended, status):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise sqlite3.Error("synthetic lock")
            return real_finish(con, session_id, ended, status)

        with mock.patch.object(unitreads.dumpsessions, "finish_session",
                               side_effect=flaky_finish):
            with self.assertRaises(sqlite3.Error):
                unitreads.finish_unit(unit["dump_session_id"],
                                      unit["dump_cycle_id"])
            summary = unitreads.finish_unit(unit["dump_session_id"],
                                            unit["dump_cycle_id"])
        self.assertEqual(attempts["n"], 2)
        self.assertEqual(summary["status"], "error")
        con = self.connect()
        try:
            self.assertEqual(con.execute(
                "SELECT status FROM dump_sessions").fetchone()[0], "error")
            self.assertEqual(con.execute(
                "SELECT status FROM dump_cycles").fetchone()[0], "error")
        finally:
            con.close()

    def test_untracked_read_creates_no_session_or_measure(self):
        with mock.patch.object(unitreads.ebusd, "read_reg", return_value="0100"):
            result = unitreads.read_untracked("00")
        self.assertFalse(result["inserted"])
        con = self.connect()
        try:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM mesures").fetchone()[0], 0)
            self.assertEqual(con.execute(
                "SELECT COUNT(*) FROM dump_sessions").fetchone()[0], 0)
            self.assertEqual(con.execute(
                "SELECT COUNT(*) FROM dump_cycles").fetchone()[0], 0)
        finally:
            con.close()


if __name__ == "__main__":
    unittest.main()
