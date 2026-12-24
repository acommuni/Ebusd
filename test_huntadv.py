"""Synthetic tests for advanced-hunt candidate identification.

Always uses a temporary SQLite database. No ebusd connection, subprocess, real
measurement database or CSV file is used.
"""

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime
from unittest import mock

from ebusd_lib import csvconfig, dumpsessions, huntadv
from ebusd_lib.decoding import decode_dump, decode_telegram


class CandidateIdentificationTests(unittest.TestCase):

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.db_path = os.path.join(self.tempdir.name, "hunt_test.sqlite")
        patcher = mock.patch.object(huntadv, "DB", self.db_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("CFG_FMT", "CFG_FIELDS", "CFG_NAME", "CFG_TPL", "CFG_LINES", "CFG_KINDS"):
            patcher = mock.patch.object(csvconfig, name, {})
            patcher.start()
            self.addCleanup(patcher.stop)

    def candidate(self, **changes):
        item = {
            "register": "abcd", "col": "uin_le_div10", "csv_id": "",
            "field": "", "unit": "", "status": "candidate", "score": 80,
            "evidence": [], "observations": [], "nn_values": [3],
            "sample_reply": "03002c01",
        }
        item.update(changes)
        return huntadv._enrich_candidate(item)

    def connect(self):
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        return con

    def test_observation_backed_measurement_and_uin_draft(self):
        result = self.candidate(
            observations=[{"label": "DHW temperature", "unit": "°C"}],
            evidence=[{"kind": "tap_open", "delta": "20"}],
        )
        identification = result["identification"]
        self.assertEqual(identification["register"], "abcd")
        self.assertEqual(identification["measurement"]["label"], "DHW temperature")
        self.assertEqual(identification["measurement"]["unit"], "°C")
        self.assertIn("rise", identification["measurement"]["behavior"])
        self.assertEqual(identification["measurement"]["confidence"],
                         "Observation-backed hypothesis")
        config = identification["configuration"]
        self.assertEqual(config["status"], "draft")
        cells = config["csv_line"].split(",")
        self.assertEqual(cells[2], "dhw_temperature")
        self.assertEqual(cells[7], "abcd")
        self.assertEqual(cells[10], "IGN:1")
        uin_index = cells.index("UIN")
        self.assertEqual(cells[uin_index + 1:uin_index + 3], ["10", "°C"])
        self.assertEqual(config["sample_reply"], "03002c01")
        decoded = decode_telegram("03002c01", [{"typ": "IGN:1"},
                                                {"typ": "UIN", "div": 10.0}])
        self.assertEqual(decoded[1]["value"], 30)
        self.assertEqual(decode_dump("03002c01")["uin_le_div10"], "30")

    def test_supported_draft_mappings_match_raw_decoding(self):
        cases = [
            ("uch", "0126", [{"typ": "UCH"}], "uch", 38),
            ("uch_signed", "01a6", [{"typ": "SCH"}], "uch_signed", -90),
            ("sin_le_div10", "0300a6ff", [{"typ": "IGN:1"},
                                           {"typ": "SIN", "div": 10.0}],
             "sin_le_div10", -9),
            ("uin3_le_div10", "04002c0100", [{"typ": "IGN:1"},
                                              {"typ": "U3N", "div": 10.0}],
             "uin3_le_div10", 30),
        ]
        for col, reply, fields, raw_col, expected in cases:
            with self.subTest(col=col):
                result = self.candidate(col=col, nn_values=[int(reply[:2], 16)],
                                        sample_reply=reply)
                config = result["identification"]["configuration"]
                self.assertEqual(config["status"], "draft")
                self.assertEqual(float(decode_dump(reply)[raw_col]), expected)
                self.assertEqual(decode_telegram(reply, fields)[-1]["value"], expected)

    def test_event_only_hypothesis_is_explicit(self):
        result = self.candidate(evidence=[{"kind": "heating_on", "delta": "-5"}])
        measurement = result["identification"]["measurement"]
        self.assertEqual(measurement["label"], "Central heating demand response")
        self.assertEqual(measurement["confidence"], "Event-only hypothesis")
        self.assertIn("fall", measurement["behavior"])

    def test_historical_raw_bcd_is_never_mapped_automatically(self):
        for nn in (1, 2, 3):
            with self.subTest(nn=nn):
                result = self.candidate(col="bcd", nn_values=[nn])
                config = result["identification"]["configuration"]
                self.assertEqual(config["status"], "manual")
                self.assertEqual(config["csv_line"], "")
        # Document why automatic BCD/PIN mapping would be unsafe. This test
        # describes existing decoder behavior; it does not change that history.
        self.assertEqual(decode_dump("0126")["bcd"], "38")
        self.assertEqual(decode_telegram("0126", [{"typ": "BCD"}])[0]["value"], 26)
        self.assertEqual(decode_dump("021234")["bcd"], "1852")
        self.assertEqual(decode_telegram("021234", [{"typ": "PIN"}])[0]["value"], 1234)

    def test_existing_field_keeps_exact_source_row_and_field_block(self):
        csvconfig.CFG_NAME["abcd"] = "boiler.flow"
        csvconfig.CFG_LINES["abcd"] = "r,boiler,flow,Existing row,,3c,2000,abcd,,s,IGN:1,,,,,s,UIN,10,l/min,"
        csvconfig.CFG_FIELDS["abcd"] = [
            {"name": "", "part": "s", "typ": "IGN:1", "div": 1.0,
             "unit": "", "enum": None},
            {"name": "flow", "part": "s", "typ": "UIN", "div": 10.0,
             "unit": "l/min", "enum": None},
        ]
        result = self.candidate(col="field:1", field="flow", csv_id="boiler.flow")
        config = result["identification"]["configuration"]
        self.assertEqual(config["status"], "existing")
        self.assertEqual(config["csv_field"], "flow,s,UIN,10,l/min,")
        self.assertEqual(config["csv_line"], csvconfig.CFG_LINES["abcd"])
        self.assertIn("preceding fields", config["warning"])

    def test_ambiguous_or_unsupported_formats_stay_manual(self):
        cases = [
            {"col": "uin_be_div10", "nn_values": [3]},
            {"col": "bcd", "nn_values": [1, 2]},
            {"col": "uin_le_div10", "nn_values": []},
            {"col": "uin3_le", "nn_values": [3]},
        ]
        for changes in cases:
            with self.subTest(changes=changes):
                config = self.candidate(**changes)["identification"]["configuration"]
                self.assertEqual(config["status"], "manual")
                self.assertEqual(config["csv_line"], "")
                self.assertTrue(config["warning"])

    def test_csv_source_lines_keep_the_first_active_definition(self):
        path = os.path.join(self.tempdir.name, "config.csv")
        first = "r,boiler,first,,,3c,2000,abcd,,s,UIN,,,,"
        second = "r,boiler,second,,,3c,2000,abcd,,s,UCH,,,,"
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(first + "\n" + second + "\n#r,boiler,comment,,,3c,2000,abcd\n")
        formats, fields, names, lines = {}, {}, {}, {}
        with mock.patch.object(csvconfig.config, "CFG_CSV", path), \
                mock.patch.object(csvconfig, "log"):
            csvconfig.load_cfg_formats({}, formats, fields, names, lines)
        self.assertEqual(lines["abcd"], first)
        self.assertEqual(names["abcd"], "boiler.first")

    def test_analysis_enriches_and_persists_without_changing_mesures(self):
        con = self.connect()
        columns = ["register TEXT", "timestamp TEXT", "reply TEXT",
                   "csv_id TEXT", "erreur TEXT"]
        columns += [f'"{col}" TEXT' for col in huntadv.VALUE_COLS]
        con.execute("CREATE TABLE mesures (" + ",".join(columns) + ")")
        rows = [
            ("abcd", "2026-01-01 11:58:30", "03002c01", "", ""),
            ("abcd", "2026-01-01 11:59:30", "03002c01", "", ""),
            ("abcd", "2026-01-01 12:00:30", "0300f401", "", ""),
            ("abcd", "2026-01-01 12:01:30", "0300f401", "", ""),
        ]
        con.executemany(
            "INSERT INTO mesures (register,timestamp,reply,csv_id,erreur) "
            "VALUES (?,?,?,?,?)", rows)
        con.commit()
        con.close()
        huntadv.ensure_schema()
        con = self.connect()
        cur = con.execute(
            "INSERT INTO hunt_sessions (name,notes,started,created) VALUES (?,?,?,?)",
            ("synthetic", "", "2026-01-01 11:00:00", "2026-01-01 11:00:00"))
        session_id = cur.lastrowid
        con.execute(
            "INSERT INTO hunt_events (session_id,timestamp,kind,description,created) "
            "VALUES (?,?,?,?,?)",
            (session_id, "2026-01-01 12:00:00", "tap_open", "synthetic",
             "2026-01-01 11:00:00"))
        con.execute(
            """INSERT INTO hunt_observations
               (session_id,timestamp,label,value,unit,tolerance,source,notes,created)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (session_id, "2026-01-01 12:00:30", "DHW temperature", "50", "",
             0.1, "synthetic", "", "2026-01-01 11:00:00"))
        con.commit()
        before = [tuple(r) for r in con.execute("SELECT * FROM mesures ORDER BY rowid")]
        con.close()

        result = huntadv.analyze({
            "session_id": session_id, "before": 60, "after": 120,
            "obs_window": 120, "scope": "all", "limit": 50, "min_score": 0,
        })
        self.assertTrue(result.get("ok"), result)
        self.assertEqual(result["row_count"], 4)
        self.assertTrue(result["candidates"])
        candidate = next(c for c in result["candidates"] if c["register"] == "abcd")
        self.assertEqual(candidate["nn_values"], [3])
        self.assertEqual(candidate["sample_reply"], "03002c01")
        self.assertEqual(candidate["identification"]["measurement"]["label"],
                         "DHW temperature")
        self.assertEqual(candidate["identification"]["configuration"]["status"], "draft")
        self.assertIn("IGN:1", candidate["identification"]["configuration"]["csv_line"])

        saved = huntadv.get_session({"session_id": session_id})
        self.assertTrue(saved["candidates"][0]["identification"]["configuration"])
        con = self.connect()
        after = [tuple(r) for r in con.execute("SELECT * FROM mesures ORDER BY rowid")]
        con.close()
        self.assertEqual(after, before)

    def test_script_dump_receives_tracking_arguments(self):
        created = huntadv.new_session({"name": "synthetic"})
        session_id = created["session_id"]
        con = self.connect()
        con.execute("INSERT INTO hunt (register,added) VALUES ('00','2026-01-01')")
        con.commit()
        con.close()
        proc = mock.Mock()
        proc.pid = 4321
        proc.poll.return_value = None
        with mock.patch.object(huntadv, "BASE", self.tempdir.name), \
                mock.patch.object(huntadv, "LOGDIR",
                                  os.path.join(self.tempdir.name, "logs")), \
                mock.patch.object(huntadv, "log"), \
                mock.patch.object(huntadv.subprocess, "Popen", return_value=proc) as popen, \
                mock.patch.dict(huntadv._PROCESSES, {}, clear=True):
            result = huntadv.start_dump({
                "confirm": "1", "session_id": session_id,
                "scope": "hunt", "minutes": 30,
            })
            cmd = popen.call_args.args[0]
            self.assertEqual(cmd[cmd.index("--tracking-source") + 1], "advanced-hunt")
            self.assertEqual(cmd[cmd.index("--hunt-run-id") + 1], str(result["run_id"]))
            self.assertIn("--hunt", cmd)
            run = huntadv.dump_status({"session_id": session_id})["runs"][0]
            self.assertEqual(run["date_source"], "script")
            self.assertEqual(run["dump_date"], run["started"])
            self.assertEqual(run["status"], "running")
            self.assertTrue(run["controllable"])

    def test_stop_dump_also_stops_linked_session_and_cycle(self):
        created = huntadv.new_session({"name": "synthetic"})
        proc = mock.Mock()
        proc.pid = 4322
        proc.poll.side_effect = [None, 0]
        proc.wait.return_value = 0
        with mock.patch.object(huntadv, "BASE", self.tempdir.name), \
                mock.patch.object(huntadv, "LOGDIR",
                                  os.path.join(self.tempdir.name, "logs")), \
                mock.patch.object(huntadv, "log"), \
                mock.patch.object(huntadv.os, "killpg"), \
                mock.patch.object(huntadv.subprocess, "Popen", return_value=proc), \
                mock.patch.dict(huntadv._PROCESSES, {}, clear=True):
            started = huntadv.start_dump({
                "confirm": "1", "session_id": created["session_id"],
                "scope": "live", "minutes": 30,
            })
            run_id = started["run_id"]
            sid = "20260102-030405-000006"
            con = self.connect()
            try:
                dumpsessions.start_session(
                    con, "alive", datetime(2026, 1, 2, 3, 4, 5), 1,
                    source="advanced-hunt", hunt_run_id=run_id, session_id=sid)
                cycle = dumpsessions.start_cycle(
                    con, sid, 1, datetime(2026, 1, 2, 3, 4, 5), 1)
            finally:
                con.close()

            result = huntadv.stop_dump({"confirm": "1", "run_id": run_id})

            self.assertTrue(result["ok"])
            con = self.connect()
            try:
                self.assertEqual(con.execute(
                    "SELECT status FROM hunt_runs WHERE id=?", (run_id,)).fetchone()[0],
                    "stopped")
                self.assertEqual(con.execute(
                    "SELECT status FROM dump_sessions WHERE id=?", (sid,)).fetchone()[0],
                    "stopped")
                self.assertEqual(con.execute(
                    "SELECT status FROM dump_cycles WHERE id=?", (cycle,)).fetchone()[0],
                    "stopped")
            finally:
                con.close()

    def test_exited_dump_process_closes_linked_session_and_cycle(self):
        created = huntadv.new_session({"name": "synthetic"})
        proc = mock.Mock()
        proc.pid = 4323
        proc.poll.return_value = 1
        with mock.patch.object(huntadv, "BASE", self.tempdir.name), \
                mock.patch.object(huntadv, "LOGDIR",
                                  os.path.join(self.tempdir.name, "logs")), \
                mock.patch.object(huntadv, "log"), \
                mock.patch.object(huntadv.subprocess, "Popen", return_value=proc), \
                mock.patch.dict(huntadv._PROCESSES, {}, clear=True):
            started = huntadv.start_dump({
                "confirm": "1", "session_id": created["session_id"],
                "scope": "live", "minutes": 30,
            })
            run_id = started["run_id"]
            sid = "20260102-030405-000007"
            con = self.connect()
            try:
                dumpsessions.start_session(
                    con, "alive", datetime(2026, 1, 2, 3, 4, 5), 1,
                    source="advanced-hunt", hunt_run_id=run_id, session_id=sid)
                cycle = dumpsessions.start_cycle(
                    con, sid, 1, datetime(2026, 1, 2, 3, 4, 5), 1)
            finally:
                con.close()

            with mock.patch.object(dumpsessions.config, "SESSION_TIMEOUT_HOURS", 0):
                runs = huntadv.dump_status({
                    "session_id": created["session_id"]})["runs"]

            self.assertEqual(runs[0]["status"], "error")
            self.assertFalse(runs[0]["controllable"])
            con = self.connect()
            try:
                self.assertEqual(con.execute(
                    "SELECT status FROM dump_sessions WHERE id=?", (sid,)).fetchone()[0],
                    "stopped")
                self.assertEqual(con.execute(
                    "SELECT status FROM dump_cycles WHERE id=?", (cycle,)).fetchone()[0],
                    "stopped")
            finally:
                con.close()

    def test_dump_status_expires_orphaned_run_after_viewer_restart(self):
        created = huntadv.new_session({"name": "synthetic"})
        con = self.connect()
        try:
            con.execute("""CREATE TABLE mesures (
                register TEXT,timestamp TEXT,reply TEXT,erreur TEXT,dump_session_id TEXT)""")
            cur = con.execute(
                """INSERT INTO hunt_runs
                   (session_id,owner,scope,minutes,status,started)
                   VALUES (?,?,'live',30,'running','2026-01-02 03:04:05')""",
                (created["session_id"], huntadv._OWNER))
            run_id = cur.lastrowid
            sid = "20260102-030405-000008"
            dumpsessions.start_session(
                con, "alive", datetime(2026, 1, 2, 3, 4, 5), 1,
                source="advanced-hunt", hunt_run_id=run_id, session_id=sid)
            cycle = dumpsessions.start_cycle(
                con, sid, 1, datetime(2026, 1, 2, 3, 4, 5), 1)
        finally:
            con.close()

        with mock.patch.object(dumpsessions.config, "SESSION_TIMEOUT_HOURS", 3), \
                mock.patch.object(dumpsessions, "_now",
                                  return_value=datetime(2026, 1, 2, 6, 4, 5)), \
                mock.patch.dict(huntadv._PROCESSES, {}, clear=True):
            runs = huntadv.dump_status({
                "session_id": created["session_id"]})["runs"]

        self.assertEqual(runs[0]["status"], "stopped")
        self.assertFalse(runs[0]["controllable"])
        con = self.connect()
        try:
            self.assertEqual(tuple(con.execute(
                "SELECT status,ended FROM dump_sessions WHERE id=?", (sid,)).fetchone()),
                ("stopped", "2026-01-02 06:04:05"))
            self.assertEqual(con.execute(
                "SELECT status FROM dump_cycles WHERE id=?", (cycle,)).fetchone()[0],
                "stopped")
        finally:
            con.close()

    def test_manual_dump_date_is_listed_with_its_source(self):
        created = huntadv.new_session({"name": "synthetic"})
        session_id = created["session_id"]
        added = huntadv.add_manual_dump_date({
            "session_id": session_id, "dump_date": "2026-01-02T03:04:05"})
        self.assertTrue(added["ok"])
        self.assertEqual(added["dump_date"], "2026-01-02 03:04:05")
        runs = huntadv.dump_status({"session_id": session_id})["runs"]
        self.assertEqual(len(runs), 1)
        run = runs[0]
        self.assertEqual(run["scope"], "manual")
        self.assertEqual(run["status"], "manual")
        self.assertEqual(run["dump_date"], "2026-01-02 03:04:05")
        self.assertEqual(run["date_source"], "manual")
        self.assertFalse(run["controllable"])
        # Migration remains safe when the advanced-hunt screen is reopened.
        huntadv.ensure_schema()


if __name__ == "__main__":
    unittest.main()
