# -*- coding: utf-8 -*-
"""Synthetic tests for reimport_sessions; never uses the real DB, logs or bus."""

import csv
import json
import sqlite3
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

try:
    from ebusd_lib import dumpsessions  # noqa: F401
except ImportError:
    # Server-side synthetic run: provide the same schema contract as the project.
    package = types.ModuleType("ebusd_lib")
    module = types.ModuleType("ebusd_lib.dumpsessions")

    def ensure_schema(con):
        con.execute("""CREATE TABLE IF NOT EXISTS dump_sessions (
           id TEXT PRIMARY KEY,dump_type TEXT NOT NULL,options TEXT NOT NULL DEFAULT '',
           source TEXT NOT NULL DEFAULT 'script',hunt_run_id INTEGER,started TEXT NOT NULL,
           ended TEXT,status TEXT NOT NULL DEFAULT 'running',
           registers_planned INTEGER NOT NULL DEFAULT 0,
           registers_read INTEGER NOT NULL DEFAULT 0,errors INTEGER NOT NULL DEFAULT 0,
           cycles INTEGER NOT NULL DEFAULT 0)""")
        con.execute("""CREATE TABLE IF NOT EXISTS dump_cycles (
           id INTEGER PRIMARY KEY AUTOINCREMENT,session_id TEXT NOT NULL,
           cycle_number INTEGER NOT NULL,started TEXT NOT NULL,ended TEXT,
           status TEXT NOT NULL DEFAULT 'running',
           registers_planned INTEGER NOT NULL DEFAULT 0,
           registers_read INTEGER NOT NULL DEFAULT 0,errors INTEGER NOT NULL DEFAULT 0,
           UNIQUE(session_id,cycle_number))""")
        columns = {row[1] for row in con.execute("PRAGMA table_info(mesures)")}
        if "dump_session_id" not in columns:
            con.execute("ALTER TABLE mesures ADD COLUMN dump_session_id TEXT")
        if "dump_cycle_id" not in columns:
            con.execute("ALTER TABLE mesures ADD COLUMN dump_cycle_id INTEGER")
        con.execute("CREATE INDEX IF NOT EXISTS idx_mes_dump_session ON mesures(dump_session_id)")
        con.execute("CREATE INDEX IF NOT EXISTS idx_mes_dump_cycle ON mesures(dump_cycle_id)")
        con.commit()

    module.ensure_schema = ensure_schema
    package.dumpsessions = module
    sys.modules["ebusd_lib"] = package
    sys.modules["ebusd_lib.dumpsessions"] = module

import reimport_sessions as reimport

SUCCESS_HEADER = [
    "register", "timestamp", "reply", "csv_id", "enum", "nn", "ign", "uch",
    "uch_signed", "uin_le", "uin_le_div10", "sin_le", "sin_le_div10", "uin_be",
    "uin_be_div10", "bcd", "uin3_le", "uin3_le_div10",
]
ERROR_HEADER = ["register", "timestamp", "csv_id", "erreur"]


class ReimportTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        root = Path(self.tempdir.name)
        self.logs = root / "logs"
        self.logs.mkdir()
        self.db = root / "test.sqlite"
        self.backup = root / "backup"
        self.report = root / "report.json"
        con = sqlite3.connect(self.db)
        con.execute("""CREATE TABLE mesures (
            register TEXT,timestamp TEXT,reply TEXT,csv_id TEXT,enum TEXT,
            nn TEXT,ign TEXT,uch TEXT,uch_signed TEXT,uin_le TEXT,
            uin_le_div10 TEXT,sin_le TEXT,sin_le_div10 TEXT,uin_be TEXT,
            uin_be_div10 TEXT,bcd TEXT,uin3_le TEXT,uin3_le_div10 TEXT,erreur TEXT)""")
        con.commit()
        con.close()

    def connect(self):
        return sqlite3.connect(self.db)

    def add_session(self, stamp, success, errors=(), insert_success=True, insert_errors=True):
        success_path = self.logs / f"dump_registres_{stamp}.csv"
        error_path = self.logs / f"dump_erreurs_{stamp}.csv"
        with success_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, delimiter=";")
            writer.writerow(SUCCESS_HEADER)
            for reg, timestamp, reply in success:
                writer.writerow([reg, timestamp, reply] + [""] * 15)
        with error_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, delimiter=";")
            writer.writerow(ERROR_HEADER)
            for reg, timestamp, erreur in errors:
                writer.writerow([reg, timestamp, "", erreur])
        con = self.connect()
        try:
            if insert_success:
                con.executemany(
                    "INSERT INTO mesures (register,timestamp,reply,erreur) VALUES (?,?,?,'')",
                    success)
            if insert_errors:
                con.executemany(
                    "INSERT INTO mesures (register,timestamp,reply,erreur) VALUES (?,?,NULL,?)",
                    errors)
            con.commit()
        finally:
            con.close()

    def run_script(self, *extra):
        output = StringIO()
        with redirect_stdout(output):
            code = reimport.main([
                "--db", str(self.db), "--logs", str(self.logs),
                "--backup-dir", str(self.backup), "--report", str(self.report),
                *extra,
            ])
        report = json.loads(self.report.read_text(encoding="utf-8"))
        return code, report, output.getvalue()

    def test_dry_run_apply_and_idempotence(self):
        stamp = "20260101-000000"
        success = [
            ("00", "2026-01-01 00:00:00", "0100"),
            ("01", "2026-01-01 00:00:01", "0101"),
            ("00a8", "2026-01-01 00:00:02", "0102"),
            ("02", "2026-01-01 00:00:03", "0103"),  # range transition, not a cycle
            ("d746", "2026-01-01 00:00:04", "0104"),
            ("00", "2026-01-01 00:00:05", "0200"),  # repeated decrease: cycle 2
            ("01", "2026-01-01 00:00:06", "0201"),
            ("02", "2026-01-01 00:00:07", "0202"),
        ]
        errors = [
            ("01", "2026-01-01 00:00:01", "invalid numeric argument"),
            ("02", "2026-01-01 00:00:07", "invalid numeric argument"),
        ]
        self.add_session(stamp, success, errors)

        code, report, _output = self.run_script()
        self.assertEqual(code, 0)
        item = report["sessions"][0]
        self.assertEqual(item["status"], "ready")
        self.assertEqual(len(item["cycles"]), 2)
        self.assertEqual(item["ignored_range_decreases"], 1)
        self.assertEqual(item["matched"], 10)
        con = self.connect()
        self.assertIsNone(con.execute(
            "SELECT 1 FROM sqlite_master WHERE name='dump_sessions'").fetchone())
        con.close()

        code, report, _output = self.run_script("--apply")
        self.assertEqual(code, 0)
        self.assertEqual(report["totals"]["imported"], 1)
        self.assertTrue(Path(report["backup"]).is_file())
        con = self.connect()
        try:
            session = con.execute(
                """SELECT dump_type,source,status,registers_planned,registers_read,errors,cycles
                   FROM dump_sessions""").fetchone()
            self.assertEqual(session, ("reimport", "script", "done", 10, 8, 2, 2))
            cycles = con.execute(
                """SELECT cycle_number,registers_planned,registers_read,errors
                   FROM dump_cycles ORDER BY cycle_number""").fetchall()
            self.assertEqual(cycles, [(1, 6, 5, 1), (2, 4, 3, 1)])
            self.assertEqual(con.execute(
                "SELECT COUNT(*) FROM mesures WHERE dump_session_id IS NOT NULL").fetchone()[0], 10)
        finally:
            con.close()

        code, report, _output = self.run_script("--apply")
        self.assertEqual(code, 0)
        self.assertEqual(report["totals"]["skipped"], 1)
        self.assertNotIn("backup", report)
        con = self.connect()
        self.assertEqual(con.execute("SELECT COUNT(*) FROM dump_sessions").fetchone()[0], 1)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM mesures").fetchone()[0], 10)
        con.close()

    def test_duplicate_measurements_are_linked_one_to_one(self):
        stamp = "20260101-000001"
        success = [
            ("00", "2026-01-01 00:00:00", "0100"),
            ("01", "2026-01-01 00:00:00", "0100"),
            ("00", "2026-01-01 00:00:00", "0100"),
        ]
        self.add_session(stamp, success)
        code, report, _output = self.run_script("--apply")
        self.assertEqual(code, 0)
        self.assertEqual(len(report["sessions"][0]["cycles"]), 2)
        con = self.connect()
        try:
            rows = con.execute(
                """SELECT rowid,dump_cycle_id FROM mesures ORDER BY rowid""").fetchall()
            cycle_ids = [row[0] for row in con.execute(
                "SELECT id FROM dump_cycles ORDER BY cycle_number")]
            self.assertEqual([row[1] for row in rows], [cycle_ids[0], cycle_ids[0], cycle_ids[1]])
        finally:
            con.close()

    def test_date_register_reply_key_completes_existing_row_without_duplicate(self):
        stamp = "20260101-000004"
        success = [("00", "2026-01-01 00:00:00", "0100")]
        self.add_session(stamp, success, insert_success=False)
        con = self.connect()
        con.execute(
            """INSERT INTO mesures
               (register,timestamp,reply,csv_id,enum,uch,erreur)
               VALUES (?,?,?,'existing.name','keep','999','legacy error')""",
            success[0])
        con.commit()
        before = con.execute(
            """SELECT register,timestamp,reply,csv_id,enum,uch,erreur
               FROM mesures""").fetchone()
        con.close()

        code, report, _output = self.run_script("--apply")
        self.assertEqual(code, 0)
        self.assertEqual(report["sessions"][0]["matched"], 1)
        con = self.connect()
        self.assertEqual(con.execute("SELECT COUNT(*) FROM mesures").fetchone()[0], 1)
        self.assertEqual(con.execute(
            """SELECT register,timestamp,reply,csv_id,enum,uch,erreur
               FROM mesures""").fetchone(), before)
        self.assertEqual(con.execute(
            """SELECT dump_session_id,dump_cycle_id IS NOT NULL FROM mesures""").fetchone(),
            ("20260101-000004-000000", 1))
        after_first_apply = con.execute("SELECT * FROM mesures").fetchall()
        con.close()

        code, report, _output = self.run_script("--apply")
        self.assertEqual(code, 0)
        self.assertEqual(report["totals"]["skipped"], 1)
        con = self.connect()
        self.assertEqual(con.execute("SELECT COUNT(*) FROM mesures").fetchone()[0], 1)
        self.assertEqual(con.execute("SELECT * FROM mesures").fetchall(), after_first_apply)
        con.close()

    def test_missing_row_blocks_then_explicit_partial_import(self):
        stamp = "20260101-000002"
        success = [
            ("00", "2026-01-01 00:00:00", "0100"),
            ("01", "2026-01-01 00:00:01", "0101"),
        ]
        self.add_session(stamp, success, insert_success=False)
        con = self.connect()
        con.execute("INSERT INTO mesures (register,timestamp,reply,erreur) VALUES (?,?,?,'')",
                    success[0])
        con.commit()
        con.close()

        code, report, _output = self.run_script("--apply")
        self.assertEqual(code, 1)
        self.assertIn("missing_row", report["sessions"][0]["blocking"])
        code, report, _output = self.run_script("--apply", "--allow-missing")
        self.assertEqual(code, 0)
        self.assertEqual(report["sessions"][0]["matched"], 1)
        con = self.connect()
        self.assertEqual(con.execute("SELECT COUNT(*) FROM dump_sessions").fetchone()[0], 1)
        self.assertEqual(con.execute(
            "SELECT COUNT(*) FROM mesures WHERE dump_session_id IS NOT NULL").fetchone()[0], 1)
        con.close()

    def test_ambiguous_error_blocks_unless_explicitly_left_unlinked(self):
        stamp = "20260101-000003"
        success = [
            ("00", "2026-01-01 00:00:00", "0100"),
            ("d746", "2026-01-01 00:00:02", "0101"),
            ("00", "2026-01-01 00:00:02", "0200"),
            ("01", "2026-01-01 00:00:03", "0201"),
        ]
        errors = [("00", "2026-01-01 00:00:02", "invalid numeric argument")]
        self.add_session(stamp, success, errors)
        code, report, _output = self.run_script("--apply")
        self.assertEqual(code, 1)
        self.assertIn("ambiguous_error", report["sessions"][0]["blocking"])

        code, report, _output = self.run_script("--apply", "--allow-ambiguous")
        self.assertEqual(code, 0)
        item = report["sessions"][0]
        self.assertEqual(item["matched"], 4)
        self.assertEqual(sum(cycle["errors"] for cycle in item["cycles"]), 0)
        con = self.connect()
        self.assertEqual(con.execute(
            "SELECT COUNT(*) FROM mesures WHERE dump_session_id IS NOT NULL").fetchone()[0], 4)
        con.close()


if __name__ == "__main__":
    unittest.main()
