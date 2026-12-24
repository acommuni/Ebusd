"""Synthetic read-only tests for multi-dump comparison.

Always uses a temporary SQLite database. No ebusd connection, real measurement
database, CSV configuration file or hunt session is used.
"""

import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from ebusd_lib import csvconfig, decodeprefs, dumpcompare, dumpsessions, views


S1 = "20260101-000000-000000"
S2 = "20260102-000000-000000"
S3 = "20260103-000000-000000"
RUNNING = "20260104-000000-000000"


class DumpCompareTests(unittest.TestCase):

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.db_path = os.path.join(self.tempdir.name, "compare_test.sqlite")
        for target in (decodeprefs, dumpcompare, dumpsessions):
            patcher = mock.patch.object(target, "DB", self.db_path)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(dumpsessions.config, "SESSION_TIMEOUT_HOURS", 0)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("CFG_FMT", "CFG_FIELDS", "CFG_NAME", "CFG_TPL", "CFG_LINES", "CFG_KINDS"):
            patcher = mock.patch.object(csvconfig, name, {})
            patcher.start()
            self.addCleanup(patcher.stop)
        decodeprefs.refresh()
        con = self.connect()
        con.execute("""CREATE TABLE mesures (
           register TEXT,timestamp TEXT,reply TEXT,csv_id TEXT,erreur TEXT,
           dump_session_id TEXT)""")
        con.execute("""CREATE TABLE dump_sessions (
           id TEXT PRIMARY KEY,dump_type TEXT,source TEXT,started TEXT,
           ended TEXT,status TEXT)""")
        con.execute("CREATE TABLE hunt (register TEXT PRIMARY KEY,added TEXT)")
        sessions = [
            (S1, "full", "script", "2026-01-01 00:00:00", "2026-01-01 00:10:00", "done"),
            (S2, "csv", "script", "2026-01-02 00:00:00", "2026-01-02 00:10:00", "done"),
            (S3, "reimport", "script", "2026-01-03 00:00:00", "2026-01-03 00:10:00", "done"),
            (RUNNING, "full", "script", "2026-01-04 00:00:00", None, "running"),
        ]
        con.executemany("INSERT INTO dump_sessions VALUES (?,?,?,?,?,?)", sessions)
        rows = [
            (S1, "ab", "020100"), (S1, "cd", "020500"), (S1, "ef", "020700"),
            (S1, "56", "020100"), (S1, "78", "020100"), (S1, "9a", "020100"),
            (S2, "ab", "020100"), (S2, "cd", "020600"),
            (S2, "12", "020800"), (S2, "12", "020900"),
            (S2, "78", "020100"), (S2, "9a", "020200"),
            (S3, "ab", "020200"), (S3, "cd", "020600"), (S3, "12", "020900"),
            (S3, "56", "020100"), (S3, "78", "020100"),
            (RUNNING, "ab", "020900"),
        ]
        for index, (session_id, reg, reply) in enumerate(rows):
            day = int(session_id[6:8])
            con.execute(
                "INSERT INTO mesures (register,timestamp,reply,csv_id,erreur,dump_session_id) "
                "VALUES (?,?,?,'','',?)",
                (reg, f"2026-01-{day:02d} 00:00:{index % 50:02d}", reply, session_id))
        con.execute(
            "INSERT INTO mesures (register,timestamp,reply,csv_id,erreur,dump_session_id) "
            "VALUES ('ab','2026-01-01 00:09:00',NULL,'','communication',?)", (S1,))
        con.commit()
        con.close()

    def connect(self):
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        return con

    def compare(self, **changes):
        q = {"session_ids": ",".join((S1, S2, S3)), "format": "uch",
             "scope": "all", "limit": 500, "offset": 0}
        q.update(changes)
        result = dumpcompare.compare(q)
        self.assertTrue(result.get("ok"), result)
        return result

    def compare_relations(self, relations, **changes):
        q = {
            "mode": "relations", "cycle_ids": ",".join((S1 + ":1", S2 + ":1", S3 + ":1")),
            "relations": json.dumps(relations), "format": "uch",
            "scope": "all", "reg": "ab", "limit": 500, "offset": 0,
            "passed_only": "0",
        }
        q.update(changes)
        result = dumpcompare.compare(q)
        self.assertTrue(result.get("ok"), result)
        return result

    def test_lists_all_types_and_flags_running_cycles(self):
        result = dumpcompare.list_sessions({})
        self.assertEqual([s["id"] for s in result["sessions"]],
                         [RUNNING, S3, S2, S1])
        self.assertEqual(result["sessions"][-1]["n_measures"], 6)
        running = next(c for c in result["cycles"] if c["session_id"] == RUNNING)
        self.assertTrue(running["incomplete"])
        self.assertIn("running", running["issues"])
        self.assertIn("Running and incomplete cycles are flagged", result["warning"])

    def test_type_filter_is_applied_before_the_session_limit(self):
        result = dumpcompare.list_sessions({"dump_type": "full", "limit": 2})
        self.assertEqual([s["id"] for s in result["sessions"]], [RUNNING, S1])
        self.assertEqual({s["dump_type"] for s in result["sessions"]}, {"full"})
        self.assertIn("Type filter: full", result["warning"])
        with self.assertRaises(ValueError):
            dumpcompare.list_sessions({"dump_type": "not valid"})

    def test_list_reconciles_a_stale_running_session_before_comparison(self):
        with mock.patch.object(dumpsessions.config, "SESSION_TIMEOUT_HOURS", 3), \
                mock.patch.object(dumpsessions, "_now",
                                  return_value=datetime(2026, 1, 4, 4)):
            result = dumpcompare.list_sessions({})
        self.assertEqual([s["id"] for s in result["sessions"]],
                         [RUNNING, S3, S2, S1])
        self.assertEqual(result["sessions"][0]["status"], "stopped")

    def test_statuses_last_values_deltas_and_missing_cells(self):
        con = self.connect()
        before = [tuple(row) for row in con.execute("SELECT * FROM mesures ORDER BY rowid")]
        con.close()
        result = self.compare()
        self.assertEqual(result["measurement_count"], 17)
        rows = {row["register"]: row for row in result["rows"]}
        self.assertEqual(rows["ab"]["status"], "changed")
        self.assertEqual([c["value"] for c in rows["ab"]["cells"]], ["1", "1", "2"])
        self.assertEqual(rows["ab"]["delta"], "1")
        self.assertEqual(rows["cd"]["status"], "changed")
        self.assertEqual(rows["ef"]["status"], "single")
        self.assertFalse(rows["ef"]["comparable"])
        self.assertEqual(rows["12"]["status"], "variable")
        self.assertTrue(rows["12"]["intra_dump"])
        self.assertEqual(rows["12"]["cells"][1]["reads"], 2)
        self.assertEqual(rows["12"]["cells"][1]["distinct"], 2)
        self.assertEqual(rows["12"]["cells"][1]["values"], ["8", "9"])
        self.assertEqual(rows["56"]["status"], "partial")
        self.assertEqual(rows["56"]["missing"], 1)
        self.assertIsNone(rows["56"]["cells"][1])
        self.assertEqual(rows["78"]["status"], "stable")
        self.assertEqual(rows["9a"]["status"], "changed")
        self.assertEqual(rows["9a"]["missing"], 1)
        con = self.connect()
        after = [tuple(row) for row in con.execute("SELECT * FROM mesures ORDER BY rowid")]
        con.close()
        self.assertEqual(after, before)

    def test_value_groups_describe_two_matching_dumps_and_one_outlier(self):
        result = self.compare(reg="ab")
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertEqual(row["status"], "changed")
        self.assertEqual([cell["value"] for cell in row["cells"]], ["1", "1", "2"])
        self.assertEqual(row["value_groups"], [
            {"value": "1", "count": 2, "dumps": [0, 1]},
            {"value": "2", "count": 1, "dumps": [2]},
        ])

    def test_changes_only_keeps_between_and_within_dump_movement(self):
        result = self.compare(changes_only="1")
        rows = {row["register"]: row for row in result["rows"]}
        self.assertEqual(set(rows), {"ab", "cd", "12", "9a"})
        self.assertNotIn("56", rows)  # stable despite a missing dump
        self.assertNotIn("78", rows)
        self.assertNotIn("ef", rows)

    def test_auto_prefers_main_csv_value_and_raw_reply_is_available(self):
        csvconfig.CFG_NAME["ab"] = "test.ab"
        csvconfig.CFG_FIELDS["ab"] = [{
            "name": "main", "part": "s", "typ": "UCH", "div": 1.0,
            "unit": "°C", "enum": None,
        }]
        csvconfig.CFG_FMT["ab"] = {
            "col": "uch", "idx": 0, "unit": "°C", "name": "main",
        }
        auto = self.compare(format="auto", reg="ab")
        self.assertEqual(len(auto["rows"]), 1)
        self.assertEqual(auto["rows"][0]["col"], "dec")
        self.assertEqual(auto["rows"][0]["unit"], "°C")
        self.assertEqual(auto["rows"][0]["status"], "changed")
        raw = self.compare(format="reply", reg="ab")
        self.assertEqual(len(raw["rows"]), 1)
        self.assertEqual([c["value"] for c in raw["rows"][0]["cells"]],
                         ["020100", "020100", "020200"])
        self.assertEqual(raw["rows"][0]["delta"], "")
        self.assertIsNone(raw["rows"][0]["cells"][0]["numeric"])

    def test_textual_main_value_changes_without_numeric_delta(self):
        csvconfig.CFG_FIELDS["ab"] = [{
            "name": "hour", "part": "s", "typ": "HTM", "div": 1.0,
            "unit": "", "enum": None,
        }]
        csvconfig.CFG_FMT["ab"] = {
            "col": "dec", "idx": 0, "unit": "", "name": "hour",
        }
        con = self.connect()
        for session_id, reply in ((S1, "0302020c"), (S2, "0302020c"),
                                  (S3, "0302030c")):
            con.execute("UPDATE mesures SET reply=? WHERE dump_session_id=? AND register='ab'",
                        (reply, session_id))
        con.commit()
        con.close()
        result = self.compare(format="dec", reg="ab")
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertEqual(row["status"], "changed")
        self.assertEqual([cell["value"] for cell in row["cells"]],
                         ["02:02", "02:02", "02:03"])
        self.assertEqual(row["delta"], "")
        self.assertTrue(all(cell["numeric"] is None for cell in row["cells"]))

    def test_scope_register_filter_and_pagination(self):
        con = self.connect()
        con.execute("INSERT INTO hunt VALUES ('ab','2026-01-01')")
        con.commit()
        con.close()
        hunt = self.compare(scope="hunt")
        self.assertEqual({row["register"] for row in hunt["rows"]}, {"ab"})
        filtered = self.compare(reg="a*")
        self.assertEqual({row["register"] for row in filtered["rows"]}, {"ab"})
        page1 = self.compare(format="all", reg="ab", limit=1, offset=0)
        page2 = self.compare(format="all", reg="ab", limit=1, offset=1)
        self.assertGreater(page1["total"], 1)
        self.assertEqual(len(page1["rows"]), 1)
        self.assertEqual(len(page2["rows"]), 1)
        self.assertNotEqual(page1["rows"][0]["col"], page2["rows"][0]["col"])

    def test_validation_running_warning_and_read_only_connection(self):
        with self.assertRaises(ValueError):
            dumpcompare.compare({"session_ids": S1})
        running = self.compare(session_ids=S1 + "," + RUNNING)
        self.assertTrue(running["ok"])
        cycle = next(c for c in running["cycles"] if c["session_id"] == RUNNING)
        self.assertIn("running", cycle["issues"])
        self.assertTrue(any("Running cycles can change" in warning
                            for warning in running["warnings"]))
        with self.assertRaises(ValueError):
            dumpcompare.compare({"session_ids": S1 + ",20260105-000000-000000"})
        with self.assertRaises(ValueError):
            self.compare(reg="not-hex")
        con = dumpcompare._connect()
        try:
            with self.assertRaises(sqlite3.OperationalError):
                con.execute("INSERT INTO hunt VALUES ('ff','2026-01-01')")
        finally:
            con.close()

    def test_data_dispatch_uses_comparison_endpoints(self):
        listed = json.loads(views.dispatch({"view": "ha_compare_sessions"}))
        self.assertEqual(len(listed["sessions"]), 4)
        result = json.loads(views.dispatch({
            "view": "ha_compare", "session_ids": ",".join((S1, S2, S3)),
            "format": "uch", "reg": "ab", "changes_only": "1",
        }))
        self.assertTrue(result.get("ok"), result)
        self.assertEqual([row["register"] for row in result["rows"]], ["ab"])
        self.assertEqual(result["rows"][0]["status"], "changed")
        related = json.loads(views.dispatch({
            "view": "ha_compare", "mode": "relations",
            "cycle_ids": S1 + ":1," + S2 + ":1",
            "relations": json.dumps([
                {"left": S1 + ":1", "op": "=", "right": S2 + ":1"},
            ]), "format": "uch", "reg": "ab",
        }))
        self.assertTrue(related.get("ok"), related)
        self.assertIs(related["rows"][0]["checks"][0]["passed"], True)

    def test_cycle_ids_support_legacy_single_cycle_sessions(self):
        result = self.compare(cycle_ids=S1 + ":1," + S2 + ":1", reg="ab")
        self.assertTrue(result["cycle_mode"])
        self.assertEqual([c["key"] for c in result["cycles"]], [S1 + ":1", S2 + ":1"])
        self.assertEqual([c["value"] for c in result["rows"][0]["cells"]], ["1", "1"])

    def test_cycle_granularity_accepts_all_types_and_same_session(self):
        c1, c2, c3 = ("20260201-000000-000000", "20260202-000000-000000",
                      "20260203-000000-000000")
        con = self.connect()
        con.execute("ALTER TABLE mesures ADD COLUMN dump_cycle_id INTEGER")
        con.execute("""CREATE TABLE dump_cycles (
           id INTEGER PRIMARY KEY,session_id TEXT,cycle_number INTEGER,
           started TEXT,ended TEXT,status TEXT)""")
        con.executemany("INSERT INTO dump_sessions VALUES (?,?,?,?,?,?)", [
            (c1, "full", "script", "2026-02-01 00:00:00", "2026-02-01 00:20:00", "done"),
            (c2, "csv", "script", "2026-02-02 00:00:00", "2026-02-02 00:10:00", "done"),
            (c3, "reimport", "script", "2026-02-03 00:00:00", "2026-02-03 00:10:00", "done"),
        ])
        con.executemany("INSERT INTO dump_cycles VALUES (?,?,?,?,?,?)", [
            (101, c1, 1, "2026-02-01 00:00:00", "2026-02-01 00:10:00", "done"),
            (102, c1, 2, "2026-02-01 00:10:00", "2026-02-01 00:20:00", "done"),
            (201, c2, 1, "2026-02-02 00:00:00", "2026-02-02 00:10:00", "done"),
            (301, c3, 1, "2026-02-03 00:00:00", "2026-02-03 00:10:00", "done"),
        ])
        measures = [
            ("ab", "2026-02-01 00:01:00", "020100", c1, 101),
            ("cd", "2026-02-01 00:02:00", "020500", c1, 101),
            ("ab", "2026-02-01 00:11:00", "020100", c1, 102),
            ("cd", "2026-02-01 00:12:00", "020600", c1, 102),
            ("ab", "2026-02-02 00:01:00", "020200", c2, 201),
            ("cd", "2026-02-02 00:02:00", "020600", c2, 201),
            ("ab", "2026-02-03 00:01:00", "020200", c3, 301),
            ("cd", "2026-02-03 00:02:00", "020600", c3, 301),
            ("ef", "2026-02-01 00:03:00", "020700", c1, None),  # unassigned
            ("56", "2026-02-02 00:03:00", "020100", c2, None),  # sole-cycle fallback
        ]
        con.executemany(
            """INSERT INTO mesures
               (register,timestamp,reply,csv_id,erreur,dump_session_id,dump_cycle_id)
               VALUES (?,?,?,'','',?,?)""", measures)
        con.commit()
        con.close()

        listed = dumpcompare.list_sessions({})
        cycles = {c["key"]: c for c in listed["cycles"]}
        self.assertEqual(cycles[c1 + ":1"]["dump_type"], "full")
        self.assertEqual(cycles[c2 + ":1"]["dump_type"], "csv")
        self.assertEqual(cycles[c3 + ":1"]["dump_type"], "reimport")
        self.assertEqual(cycles[c2 + ":1"]["n_measures"], 3)
        self.assertIn("1 measurement(s) without an attributable cycle",
                      listed["warning"])
        parent = next(s for s in listed["sessions"] if s["id"] == c1)
        self.assertEqual(parent["n_cycles"], 2)

        keys = [c1 + ":1", c1 + ":2", c2 + ":1", c3 + ":1"]
        result = dumpcompare.compare({
            "cycle_ids": ",".join(keys), "format": "uch", "scope": "all",
            "limit": 500, "offset": 0,
        })
        self.assertTrue(result.get("ok"), result)
        self.assertEqual([c["key"] for c in result["cycles"]], keys)
        self.assertEqual(len(result["sessions"]), 3)
        self.assertEqual(result["measurement_count"], 9)
        rows = {row["register"]: row for row in result["rows"]}
        self.assertEqual([c["value"] for c in rows["ab"]["cells"]], ["1", "1", "2", "2"])
        self.assertEqual([c["value"] for c in rows["cd"]["cells"]], ["5", "6", "6", "6"])
        self.assertNotIn("ef", rows)
        self.assertEqual([cell is None for cell in rows["56"]["cells"]],
                         [True, True, False, True])
        self.assertEqual(rows["56"]["cells"][2]["value"], "1")

        # Legacy session selection expands to all of its cycles.
        legacy = dumpcompare.compare({
            "session_ids": c1 + "," + c2, "format": "uch", "reg": "ab",
        })
        self.assertEqual([c["key"] for c in legacy["cycles"]],
                         [c1 + ":1", c1 + ":2", c2 + ":1"])
        self.assertEqual([c["value"] for c in legacy["rows"][0]["cells"]], ["1", "1", "2"])
        with self.assertRaises(ValueError):
            dumpcompare.compare({"cycle_ids": c1 + ":1," + c1 + ":99"})

    def test_pairwise_relations_evaluate_equality_and_difference_per_register(self):
        relations = [
            {"left": S1 + ":1", "op": "=", "right": S2 + ":1"},
            {"left": S1 + ":1", "op": "<>", "right": S3 + ":1"},
            {"left": S1 + ":1", "op": "=", "right": S3 + ":1"},
        ]
        result = self.compare_relations(relations, format="uch")
        self.assertEqual(result["mode"], "relations")
        self.assertEqual(result["format"], "reply")
        self.assertEqual(len(result["rows"]), 1)
        row = result["rows"][0]
        self.assertEqual(row["register"], "ab")
        self.assertEqual(row["col"], "reply")
        self.assertEqual([check["passed"] for check in row["checks"]],
                         [True, True, False])
        self.assertEqual([check["actual"] for check in row["checks"]],
                         ["=", "<>", "<>"])
        self.assertEqual(row["relation_status"], "failed")
        self.assertEqual(result["counts"]["failed"], 1)
        self.assertEqual(result["relations"][0]["left_index"], 0)
        self.assertEqual(result["relations"][0]["right_index"], 1)

    def test_relations_show_only_all_true_rows_by_default(self):
        q = {
            "mode": "relations", "cycle_ids": S1 + ":1," + S2 + ":1",
            "relations": json.dumps([
                {"left": S1 + ":1", "op": "=", "right": S2 + ":1"},
            ]),
            "scope": "all", "limit": 1, "offset": 0,
        }
        first = dumpcompare.compare(q)
        self.assertTrue(first.get("ok"), first)
        self.assertTrue(first["passed_only"])
        self.assertEqual(first["total"], 2)
        self.assertEqual(first["total_all"], 7)
        self.assertEqual(len(first["rows"]), 1)
        self.assertEqual(first["counts"],
                         {"failed": 0, "unknown": 0, "passed": 2})
        self.assertEqual(first["counts_all"],
                         {"failed": 2, "unknown": 3, "passed": 2})
        self.assertTrue(any("5 row(s) are hidden" in warning
                            for warning in first["warnings"]))
        second_q = dict(q, offset=1)
        second = dumpcompare.compare(second_q)
        self.assertEqual(len(second["rows"]), 1)
        self.assertEqual({first["rows"][0]["register"], second["rows"][0]["register"]},
                         {"ab", "78"})

        unfiltered_q = dict(q, passed_only="0", limit=500)
        unfiltered = dumpcompare.compare(unfiltered_q)
        self.assertFalse(unfiltered["passed_only"])
        self.assertEqual(unfiltered["total"], 7)
        self.assertEqual(len(unfiltered["rows"]), 7)

    def test_pairwise_relations_distinguish_missing_values_from_false(self):
        missing = self.compare_relations([
            {"left": S1 + ":1", "op": "=", "right": S2 + ":1"},
        ], reg="56")
        check = missing["rows"][0]["checks"][0]
        self.assertIsNone(check["actual"])
        self.assertIsNone(check["passed"])
        self.assertEqual(missing["rows"][0]["relation_status"], "unknown")
        false = self.compare_relations([
            {"left": S1 + ":1", "op": "<>", "right": S3 + ":1"},
        ], reg="56")
        self.assertEqual(false["rows"][0]["checks"][0]["actual"], "=")
        self.assertIs(false["rows"][0]["checks"][0]["passed"], False)

    def test_pairwise_relation_validation(self):
        with self.assertRaises(ValueError):
            dumpcompare.compare({"mode": "relations", "cycle_ids": S1 + ":1," + S2 + ":1"})
        with self.assertRaises(ValueError):
            self.compare_relations([
                {"left": S1 + ":1", "op": "=", "right": S1 + ":1"},
            ])
        with self.assertRaises(ValueError):
            self.compare_relations([
                {"left": S1 + ":1", "op": "!=", "right": S2 + ":1"},
            ])
        with self.assertRaises(ValueError):
            self.compare_relations([
                {"left": S1 + ":1", "op": "=", "right": "20260106-000000-000000:1"},
            ])
        with self.assertRaises(ValueError):
            dumpcompare.compare({"mode": "invalid", "cycle_ids": S1 + ":1," + S2 + ":1"})

    def test_empty_cycle_is_listed_and_selectable_with_a_warning(self):
        empty = "20260105-000000-000000"
        con = self.connect()
        con.execute("INSERT INTO dump_sessions VALUES (?,?,?,?,?,?)",
                    (empty, "full", "script", "2026-01-05 00:00:00",
                     "2026-01-05 00:10:00", "done"))
        con.commit()
        con.close()
        listed = dumpcompare.list_sessions({"dump_type": "full"})
        cycle = next(c for c in listed["cycles"] if c["session_id"] == empty)
        self.assertTrue(cycle["incomplete"])
        self.assertIn("empty", cycle["issues"])
        result = dumpcompare.compare({
            "cycle_ids": S1 + ":1," + empty + ":1", "format": "uch",
            "scope": "all", "reg": "ab",
        })
        self.assertTrue(result["ok"], result)
        self.assertIsNone(result["rows"][0]["cells"][1])
        self.assertTrue(any("Incomplete selected cycles" in warning
                            for warning in result["warnings"]))

    def test_missing_planned_readings_are_flagged_as_partial(self):
        con = self.connect()
        con.execute("ALTER TABLE dump_sessions ADD COLUMN registers_planned INTEGER DEFAULT 0")
        con.execute("ALTER TABLE dump_sessions ADD COLUMN registers_read INTEGER DEFAULT 0")
        con.execute("UPDATE dump_sessions SET registers_planned=7,registers_read=6 WHERE id=?",
                    (S1,))
        con.commit()
        con.close()
        listed = dumpcompare.list_sessions({})
        cycle = next(c for c in listed["cycles"] if c["session_id"] == S1)
        self.assertTrue(cycle["incomplete"])
        self.assertIn("partial", cycle["issues"])

    def test_running_session_does_not_mark_completed_cycles_incomplete(self):
        session = "20260106-191100-000000"
        first_key = session + ":1"
        second_key = session + ":2"
        con = self.connect()
        con.execute("ALTER TABLE mesures ADD COLUMN dump_cycle_id INTEGER")
        con.execute("""CREATE TABLE dump_cycles (
           id INTEGER PRIMARY KEY,session_id TEXT,cycle_number INTEGER,
           started TEXT,ended TEXT,status TEXT,
           registers_planned INTEGER DEFAULT 0,registers_read INTEGER DEFAULT 0,
           errors INTEGER DEFAULT 0)""")
        con.execute("INSERT INTO dump_sessions VALUES (?,?,?,?,?,?)",
                    (session, "full", "script", "2026-01-06 19:11:00",
                     None, "running"))
        con.executemany("INSERT INTO dump_cycles VALUES (?,?,?,?,?,?,?,?,?)", [
            (101, session, 1, "2026-01-06 19:11:00", "2026-01-06 19:12:00",
             "done", 2, 2, 0),
            (102, session, 2, "2026-01-06 19:12:00", None,
             "running", 2, 1, 0),
        ])
        con.executemany(
            """INSERT INTO mesures
               (register,timestamp,reply,csv_id,erreur,dump_session_id,dump_cycle_id)
               VALUES (?,?,?,'','',?,?)""", [
            ("ab", "2026-01-06 19:11:01", "020100", session, 101),
            ("cd", "2026-01-06 19:11:02", "020500", session, 101),
            ("ab", "2026-01-06 19:12:01", "020100", session, 102),
        ])
        con.commit()
        con.close()

        listed = dumpcompare.list_sessions({})
        cycles = {cycle["key"]: cycle for cycle in listed["cycles"]}
        parent = next(s for s in listed["sessions"] if s["id"] == session)
        self.assertEqual(parent["status"], "running")
        self.assertTrue(parent["incomplete"])
        self.assertEqual(cycles[first_key]["status"], "done")
        self.assertFalse(cycles[first_key]["incomplete"])
        self.assertEqual(cycles[first_key]["issues"], [])
        self.assertTrue(cycles[second_key]["incomplete"])
        self.assertEqual(cycles[second_key]["issues"], ["running", "partial"])

        result = dumpcompare.compare({
            "cycle_ids": first_key + "," + second_key, "format": "reply",
            "scope": "all", "reg": "ab",
        })
        self.assertTrue(result.get("ok"), result)
        warnings = "\n".join(result["warnings"])
        self.assertIn(second_key, warnings)
        self.assertNotIn(first_key, warnings)

    def test_frontend_selects_and_displays_cycles(self):
        source = (Path(__file__).parent / "viewer" / "hunt_advanced.js").read_text(
            encoding="utf-8")
        self.assertIn("compareCycles", source)
        self.assertIn("compareCycleCache", source)
        self.assertIn('id="haCompareType"', source)
        self.assertIn("dump_type: type", source)
        self.assertIn("haDumpIncomplete", source)
        self.assertIn("compareRelations", source)
        self.assertIn('id="haRelationPassedOnly" checked', source)
        self.assertIn("passed_only: relationMode", source)
        self.assertIn("r.total_all", source)
        self.assertIn("compareTableFormat", source)
        self.assertIn("formatEl.value = relations ? 'reply'", source)
        self.assertIn('id="haCompareMode"', source)
        self.assertIn("function haRelationAdd()", source)
        self.assertIn("JSON.stringify(haState.compareRelations)", source)
        self.assertIn("function haRenderRelationResults(r)", source)
        self.assertIn("view: 'ha_compare', cycle_ids: ids.join(','), mode: haState.compareMode", source)
        self.assertIn("(r.cycles || []).map(c =>", source)
        self.assertIn("function haCompareCycleHeader", source)
        self.assertIn("function haRelationHeader", source)
        self.assertIn("cycle ${cycle.cycle_number} · ${cycle.session_id}", source)
        self.assertIn("className: 'haCompareCycleHead haRelationHead'", source)
        self.assertIn('class="${head.className}"', source)
        styles = (Path(__file__).parent / "viewer" / "index.html").read_text(
            encoding="utf-8")
        self.assertIn(".haCompareCycleHead { width: 210px;", styles)
        self.assertIn(".haRelationHead { width: 230px;", styles)
        self.assertNotIn("view: 'ha_compare', session_ids: ids.join(',')", source)

    def test_missing_tracking_schema_returns_explanation(self):
        con = self.connect()
        con.execute("DROP TABLE dump_sessions")
        con.commit()
        con.close()
        result = dumpcompare.list_sessions({})
        self.assertEqual(result["sessions"], [])
        self.assertIn("reimport_sessions.py", result["warning"])


if __name__ == "__main__":
    unittest.main()
