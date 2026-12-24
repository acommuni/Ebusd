"""Synthetic tests for display-only IGN:1 generic decoding preferences.

Never uses the real measurement database, CSV configuration or ebusd bus.
"""
import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from ebusd_lib import config, csvconfig, dbstore, decodeprefs, unitreads, views
from ebusd_lib.decoding import decode_dump, decode_telegram


class IgnoreFirstDecodingTests(unittest.TestCase):
    def test_generic_columns_match_positional_ign_one(self):
        reply = "03013403"
        normal = decode_dump(reply)
        shifted = decode_dump(reply, ignore_first=True)
        self.assertEqual(normal["uch"], "1")
        self.assertEqual(normal["uin_le"], "820")
        self.assertEqual(shifted["nn"], "3")
        self.assertEqual(shifted["ign"], "1")
        self.assertEqual(shifted["uch"], "52")
        self.assertEqual(shifted["uch_signed"], "52")
        self.assertEqual(shifted["bcd"], "5203")
        self.assertEqual(shifted["uin_le"], "820")
        self.assertEqual(shifted["uin_le_div10"], "82")
        self.assertEqual(shifted["uin_be"], "13315")
        self.assertEqual(shifted["uin3_le"], "")
        positional_uch = decode_telegram(reply, [{"typ": "IGN:1"}, {"typ": "UCH"}])
        positional_uin = decode_telegram(reply, [{"typ": "IGN:1"}, {"typ": "UIN"}])
        self.assertEqual(positional_uch[1]["value"], 52)
        self.assertEqual(positional_uin[1]["value"], 820)
        self.assertEqual(int(shifted["uch"]), positional_uch[1]["value"])
        self.assertEqual(int(shifted["uin_le"]), positional_uin[1]["value"])

    def test_signed_and_short_replies(self):
        signed = decode_dump("0301ffff", ignore_first=True)
        self.assertEqual(signed["uch"], "255")
        self.assertEqual(signed["uch_signed"], "-1")
        self.assertEqual(signed["uin_le"], "65535")
        self.assertEqual(signed["sin_le"], "-1")
        short = decode_dump("020134", ignore_first=True)
        self.assertEqual(short["uch"], "52")
        self.assertEqual(short["uin_le"], "")
        empty = decode_dump("0101", ignore_first=True)
        self.assertEqual(empty["uch"], "")
        self.assertEqual(empty["ign"], "1")


class DecodePreferenceTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.db_path = os.path.join(self.tempdir.name, "prefs.sqlite")
        sqlite3.connect(self.db_path).close()
        patcher = mock.patch.object(decodeprefs, "DB", self.db_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("CFG_FMT", "CFG_FIELDS", "CFG_NAME", "CFG_TPL", "CFG_LINES", "CFG_KINDS"):
            patcher = mock.patch.object(csvconfig, name, {})
            patcher.start()
            self.addCleanup(patcher.stop)
        decodeprefs.refresh()

    def table_exists(self):
        con = sqlite3.connect(self.db_path)
        try:
            return bool(con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='decode_preferences'"
            ).fetchone())
        finally:
            con.close()

    def test_read_defaults_do_not_create_a_table(self):
        self.assertFalse(decodeprefs.ignore_first_byte("4557"))
        self.assertEqual(decodeprefs.settings(), {"global": False, "overrides": {}})
        self.assertFalse(self.table_exists())

    def test_global_overrides_and_auto_are_persistent(self):
        decodeprefs.set_global(True)
        self.assertTrue(decodeprefs.ignore_first_byte("4557"))
        decodeprefs.set_override("4557", False)
        decodeprefs.set_override("4847", True)
        self.assertFalse(decodeprefs.ignore_first_byte("4557"))
        self.assertTrue(decodeprefs.ignore_first_byte("4847"))
        decodeprefs.set_global(False)
        decodeprefs.refresh()
        self.assertFalse(decodeprefs.ignore_first_byte("4557"))
        self.assertTrue(decodeprefs.ignore_first_byte("4847"))
        self.assertFalse(decodeprefs.ignore_first_byte("6013"))
        decodeprefs.set_override("4847", None)
        self.assertFalse(decodeprefs.ignore_first_byte("4847"))
        self.assertNotIn("4847", decodeprefs.settings()["overrides"])

    def test_csv_definitions_always_win(self):
        decodeprefs.set_global(True)
        for mapping in (csvconfig.CFG_FMT, csvconfig.CFG_FIELDS, csvconfig.CFG_NAME):
            with self.subTest(mapping=mapping):
                mapping["4557"] = {} if mapping is not csvconfig.CFG_NAME else "boiler.test"
                self.assertFalse(decodeprefs.ignore_first_byte("4557"))
                with self.assertRaises(ValueError):
                    decodeprefs.set_override("4557", True)
                mapping.clear()


class DecodePreferenceViewTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.db_path = os.path.join(self.tempdir.name, "viewer.sqlite")
        self.csv_path = os.path.join(self.tempdir.name, "registers.csv")
        self.tpl_path = os.path.join(self.tempdir.name, "templates.csv")
        for name in ("CFG_FMT", "CFG_FIELDS", "CFG_NAME", "CFG_TPL", "CFG_LINES", "CFG_KINDS"):
            patcher = mock.patch.object(csvconfig, name, {})
            patcher.start()
            self.addCleanup(patcher.stop)
        for target, name, value in (
                (config, "CFG_CSV", self.csv_path),
                (config, "CFG_TPLF", self.tpl_path),
                (views, "DB", self.db_path),
                (dbstore, "DB", self.db_path),
                (decodeprefs, "DB", self.db_path)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for target in (csvconfig, dbstore, decodeprefs, views):
            if hasattr(target, "log"):
                patcher = mock.patch.object(target, "log", lambda *_args: None)
                patcher.start()
                self.addCleanup(patcher.stop)
        with open(self.tpl_path, "w", encoding="utf-8"):
            pass
        cells = [""] * 18
        cells[0], cells[1], cells[2], cells[7] = "r", "boiler", "defined", "6075"
        cells[8:13] = ["value", "s", "UIN", "10", "°C"]
        with open(self.csv_path, "w", encoding="utf-8") as f:
            f.write(",".join(cells) + "\n")
        self.assertTrue(csvconfig.load_all())
        self.create_database()
        decodeprefs.refresh()

    def create_database(self):
        con = sqlite3.connect(self.db_path)
        try:
            con.execute("CREATE TABLE mesures (register TEXT,timestamp TEXT,reply TEXT,"
                        "csv_id TEXT,enum TEXT,nn TEXT,ign TEXT,uch TEXT,uch_signed TEXT,"
                        "uin_le TEXT,uin_le_div10 TEXT,sin_le TEXT,sin_le_div10 TEXT,"
                        "uin_be TEXT,uin_be_div10 TEXT,bcd TEXT,uin3_le TEXT,"
                        "uin3_le_div10 TEXT,erreur TEXT)")
            con.commit()
        finally:
            con.close()

    def insert_measure(self, reg, reply="03013403"):
        decoded = decode_dump(reply)
        values = {c: decoded.get(c, "") for c in dbstore.RECALC_COLS}
        values["csv_id"] = csvconfig.CFG_NAME.get(reg, "")
        values["enum"] = ""
        columns = ("register", "timestamp", "reply") + dbstore.RECALC_COLS + ("erreur",)
        params = ([reg, "2026-01-01 00:00:00", reply]
                  + [values[c] for c in dbstore.RECALC_COLS] + [""])
        con = sqlite3.connect(self.db_path)
        try:
            con.execute("INSERT INTO mesures (" + ",".join(columns) + ") VALUES ("
                        + ",".join("?" for _ in columns) + ")", params)
            con.commit()
        finally:
            con.close()

    def stored_values(self, reg):
        con = sqlite3.connect(self.db_path)
        try:
            return con.execute(
                "SELECT uch, uin_le, bcd FROM mesures WHERE register=?", (reg,)).fetchone()
        finally:
            con.close()

    def test_global_applies_to_detail_charts_tables_and_live_without_writes(self):
        self.insert_measure("4557")
        before = self.stored_values("4557")
        payload = json.loads(views.dispatch({"view": "decode_prefs", "global": "1"}))
        self.assertTrue(payload["global"])

        detail = json.loads(views.dispatch({"view": "detail", "reg": "4557"}))
        self.assertTrue(detail["ignore_first"])
        self.assertFalse(detail["has_csv_definition"])
        self.assertIsNone(detail["ignore_override"])
        self.assertEqual(detail["rows"][0]["uch"], "52")
        self.assertEqual(detail["rows"][0]["uin_le"], "820")
        self.assertEqual(detail["rows"][0]["bcd"], "5203")

        uch = json.loads(views.dispatch({"view": "serie", "reg": "4557", "col": "uch"}))
        uin = json.loads(views.dispatch({"view": "serie", "reg": "4557", "col": "uin_le"}))
        self.assertEqual([p["y"] for p in uch], ["52"])
        self.assertEqual([p["y"] for p in uin], ["820"])
        measures = json.loads(views.dispatch({"view": "mesures", "reg": "4557"}))["rows"]
        self.assertEqual(measures[0]["uch"], "52")
        registers = json.loads(views.dispatch({"view": "registres", "reg": "4557"}))
        self.assertEqual(registers[0]["last_val"], "52")
        self.assertIn("IGN:1", registers[0]["fmt_used"])
        live = unitreads.read_values("4557", "03013403")
        self.assertTrue(live["ignore_first"])
        self.assertEqual(live["generic"]["uch"], "52")
        self.assertEqual(self.stored_values("4557"), before)

    def test_exceptions_auto_and_csv_definition_guard(self):
        self.insert_measure("4557")
        self.insert_measure("4847")
        self.insert_measure("6075")
        views.dispatch({"view": "decode_prefs", "global": "1"})
        forced_off = json.loads(views.dispatch(
            {"view": "decode_prefs", "reg": "4557", "ignore": "0"}))
        self.assertFalse(forced_off["ignore_first"])
        self.assertFalse(forced_off["override"])
        detail = json.loads(views.dispatch({"view": "detail", "reg": "4557"}))
        self.assertEqual(detail["rows"][0]["uch"], "1")

        views.dispatch({"view": "decode_prefs", "global": "0"})
        forced_on = json.loads(views.dispatch(
            {"view": "decode_prefs", "reg": "4847", "ignore": "1"}))
        self.assertTrue(forced_on["ignore_first"])
        detail = json.loads(views.dispatch({"view": "detail", "reg": "4847"}))
        self.assertEqual(detail["rows"][0]["uch"], "52")
        automatic = json.loads(views.dispatch(
            {"view": "decode_prefs", "reg": "4847", "ignore": "auto"}))
        self.assertFalse(automatic["ignore_first"])
        self.assertIsNone(automatic["override"])

        defined = json.loads(views.dispatch({"view": "detail", "reg": "6075"}))
        self.assertTrue(defined["has_csv_definition"])
        self.assertFalse(defined["ignore_first"])
        rejected = json.loads(views.dispatch(
            {"view": "decode_prefs", "reg": "6075", "ignore": "1"}))
        self.assertIn("error", rejected)


if __name__ == "__main__":
    unittest.main()
