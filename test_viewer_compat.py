# -*- coding: utf-8 -*-
"""Synthetic regression tests for short register IDs and textual CSV fields.

Only temporary CSV/SQLite files and mocked sockets are used. Never run these
tests against the real measurement database, CSV configuration or ebusd bus.
"""

import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from ebusd_lib import config, csvconfig, dbstore, decodeprefs, ebusd, valuesearch, views
from ebusd_lib.decoding import (decode_dump, decode_telegram, num_from_reply,
                                val_from_reply)


HEX_PROGRAM = "00 01 02 03 04 05 06 07 08 09 0a 0b"
SHORT_REPLY = "0d01000102030405060708090a0b"  # target + HEX:12
LONG_REPLY = "0c000102030405060708090a0b"     # HEX:12 only


def csv_row(reg, name, fields, kind="r"):
    """Builds one synthetic ebusd CSV row with six-column field blocks."""
    cells = [""] * (12 + 6 * len(fields))
    cells[0], cells[1], cells[2], cells[7] = kind, "boiler", name, reg
    for i, (field_name, typ, div, unit) in enumerate(fields):
        k = 8 + i * 6
        cells[k:k + 5] = [field_name, "s", typ, div, unit]
    return ",".join(cells)


class FakeSocket:
    def __init__(self, reply=b"0100\n"):
        self.reply = reply
        self.sent = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def sendall(self, data):
        self.sent.append(data)

    def settimeout(self, _timeout):
        pass

    def recv(self, _size):
        reply, self.reply = self.reply, b""
        return reply


class ViewerCompatibilityTests(unittest.TestCase):

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.db_path = os.path.join(self.tempdir.name, "viewer_test.sqlite")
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
                (decodeprefs, "DB", self.db_path),
                (valuesearch, "DB", self.db_path)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for target in (csvconfig, dbstore, valuesearch, views):
            patcher = mock.patch.object(target, "log", lambda *_args: None)
            patcher.start()
            self.addCleanup(patcher.stop)
        decodeprefs.refresh()

        with open(self.tpl_path, "w", encoding="utf-8") as f:
            f.write("timer_target,UCH,1=zone_1;7=dhw\n")
        rows = [
            csv_row("00", "timer_short", [
                ("target", "timer_target", "", ""),
                ("prog", "HEX:12", "", ""),
            ]),
            csv_row("0007", "timer_long", [
                ("day_part", "HEX:12", "", ""),
            ]),
            csv_row("0400", "error_slot", [
                ("error", "UCH", "", ""), ("zone", "BI0:7", "", ""),
                ("padding", "IGN:2", "", ""), ("year", "UCH", "", ""),
                ("month", "UCH", "", ""), ("day", "UCH", "", ""),
                ("time", "HTM", "", ""),
            ]),
            csv_row("000", "invalid_three", [("value", "UCH", "", "")]),
            csv_row("00000", "invalid_five", [("value", "UCH", "", "")]),
        ]
        with open(self.csv_path, "w", encoding="utf-8") as f:
            f.write("\n".join(rows) + "\n")
        self.assertTrue(csvconfig.load_all())
        self.create_database()

    def create_database(self):
        con = sqlite3.connect(self.db_path)
        try:
            con.execute("CREATE TABLE mesures (register TEXT,timestamp TEXT,reply TEXT,"
                        "csv_id TEXT,enum TEXT,nn TEXT,ign TEXT,uch TEXT,uch_signed TEXT,"
                        "uin_le TEXT,uin_le_div10 TEXT,sin_le TEXT,sin_le_div10 TEXT,"
                        "uin_be TEXT,uin_be_div10 TEXT,bcd TEXT,uin3_le TEXT,"
                        "uin3_le_div10 TEXT,erreur TEXT)")
            con.executemany(
                "INSERT INTO mesures (register,timestamp,reply,csv_id) VALUES (?,?,?,?)",
                [("00", "2026-01-01 00:00:00", SHORT_REPLY, "boiler.timer_short"),
                 ("0007", "2026-01-01 00:00:00", LONG_REPLY, "boiler.timer_long")])
            con.commit()
        finally:
            con.close()

    def insert_search_measure(self, reg, timestamp, reply, csv_id="boiler.test", erreur=""):
        """Inserts one fully decoded synthetic row in the temporary database."""
        decoded = decode_dump(reply)
        values = {c: decoded.get(c, "") for c in dbstore.RECALC_COLS}
        values["csv_id"], values["enum"] = csv_id, ""
        columns = (("register", "timestamp", "reply") + dbstore.RECALC_COLS
                   + ("erreur",))
        params = ([reg, timestamp, reply]
                  + [values[c] for c in dbstore.RECALC_COLS] + [erreur])
        con = sqlite3.connect(self.db_path)
        try:
            con.execute("INSERT INTO mesures (" + ",".join(columns) + ") VALUES ("
                        + ",".join("?" for _ in columns) + ")", params)
            con.commit()
        finally:
            con.close()

    def load_config_rows(self, *rows):
        """Replace only the temporary CSV and reload its synthetic definitions."""
        with open(self.csv_path, "w", encoding="utf-8") as f:
            f.write("\n".join(rows) + "\n")
        self.assertTrue(csvconfig.load_all())

    def test_loader_accepts_only_two_or_four_lowercase_hex_digits(self):
        self.assertEqual(set(csvconfig.CFG_NAME), {"00", "0007", "0400"})
        self.assertEqual(csvconfig.CFG_FMT["00"]["name"], "target")
        self.assertEqual(csvconfig.CFG_FMT["0007"]["col"], "dec")
        self.assertEqual(csvconfig.CFG_FMT["0007"]["typ"], "HEX:12")
        self.assertEqual(csvconfig.CFG_FIELDS["00"][1]["col"], "dec")
        self.assertEqual(csvconfig.CFG_FIELDS["0400"][-1]["col"], "dec")

    def test_exact_r_definition_overrides_earlier_definitions(self):
        self.load_config_rows(
            csv_row("1b19", "write_version", [("value", "UCH", "", "")], kind="w"),
            csv_row("1b19", "broadcast_version", [("value", "UIN", "10", "°C")], kind="b"),
            csv_row("1b19", "read_version", [
                ("_ignored", "IGN:1", "", ""),
                ("value", "BCD", "0=off;1=on", ""),
            ], kind="r"),
            csv_row("1b19", "later_write", [("value", "UIN", "", "")], kind="w"),
        )
        cfg = csvconfig.CFG_FMT["1b19"]
        self.assertEqual((cfg["name"], cfg["typ"], cfg["idx"]), ("value", "BCD", 1))
        self.assertEqual(cfg["enum"], {0: "off", 1: "on"})
        self.assertEqual([f["name"] for f in csvconfig.CFG_FIELDS["1b19"]],
                         ["_ignored", "value"])
        self.assertEqual(csvconfig.CFG_NAME["1b19"], "boiler.read_version")
        self.assertTrue(csvconfig.CFG_LINES["1b19"].startswith("r,boiler,read_version,"))
        self.assertEqual(csvconfig.CFG_KINDS["1b19"], {"w", "b", "r"})
        self.assertEqual(val_from_reply("1b19", "020100"), "off")
        detail = json.loads(views.dispatch({"view": "detail", "reg": "1b19"}))
        self.assertEqual(detail["csv_line"], csvconfig.CFG_LINES["1b19"])
        self.assertTrue(detail["csv_line"].startswith("r,boiler,read_version,"))

    def test_first_r_definition_wins_and_other_kinds_keep_file_order(self):
        self.load_config_rows(
            csv_row("1b19", "first_read", [("value", "UCH", "", "")], kind="r"),
            csv_row("1b19", "second_read", [("value", "BCD", "", "")], kind="r"),
            csv_row("1b19", "later_write", [("value", "UIN", "", "")], kind="w"),
        )
        self.assertEqual(csvconfig.CFG_FMT["1b19"]["typ"], "UCH")
        self.assertTrue(csvconfig.CFG_LINES["1b19"].startswith("r,boiler,first_read,"))

        self.load_config_rows(
            csv_row("1b19", "first_write", [("value", "UCH", "", "")], kind="w"),
            csv_row("1b19", "later_broadcast", [("value", "BCD", "", "")], kind="b"),
            csv_row("1b19", "numbered_read", [("value", "UIN", "", "")], kind="r1"),
        )
        self.assertEqual(csvconfig.CFG_FMT["1b19"]["typ"], "UCH")
        self.assertTrue(csvconfig.CFG_LINES["1b19"].startswith("w,boiler,first_write,"))

    def test_read_command_uses_the_id_length_byte(self):
        self.assertEqual(ebusd.read_command("00"), "3c20000100")
        self.assertEqual(ebusd.read_command("0007"), "3c2000020007")
        self.assertEqual(ebusd.read_command("000"), "")
        self.assertEqual(ebusd.read_command("00000"), "")
        for reg, expected in (("00", b"hex 3c20000100\r\n"),
                              ("0007", b"hex 3c2000020007\r\n")):
            with self.subTest(reg=reg):
                sock = FakeSocket()
                with mock.patch.object(ebusd.socket, "create_connection", return_value=sock):
                    self.assertEqual(ebusd.read_reg(reg), "0100")
                self.assertEqual(sock.sent, [expected])

    def test_timer_fields_decode_and_main_text_value_is_selectable(self):
        short = decode_telegram(SHORT_REPLY, csvconfig.CFG_FIELDS["00"])
        self.assertEqual(short[0]["value"], "zone_1")
        self.assertEqual(short[0]["raw_num"], 1)
        self.assertEqual(short[1]["value"], HEX_PROGRAM)
        self.assertIsNone(short[1]["raw_num"])
        self.assertEqual(val_from_reply("00", SHORT_REPLY), "zone_1")
        self.assertEqual(num_from_reply("00", SHORT_REPLY), 1)

        long = decode_telegram(LONG_REPLY, csvconfig.CFG_FIELDS["0007"])
        self.assertEqual(long[0]["value"], HEX_PROGRAM)
        self.assertEqual(val_from_reply("0007", LONG_REPLY), HEX_PROGRAM)
        self.assertIsNone(num_from_reply("0007", LONG_REPLY))

    def test_numeric_looking_text_is_still_not_a_chart_number(self):
        with mock.patch.object(csvconfig, "CFG_FMT", {"01": {"idx": 0, "col": "dec"}}), \
                mock.patch.object(csvconfig, "CFG_FIELDS", {"01": [{"typ": "HEX:1"}]}):
            self.assertEqual(val_from_reply("01", "0101"), "01")
            self.assertIsNone(num_from_reply("01", "0101"))

    def test_official_text_type_vectors(self):
        # Keep each reply as adjacent byte strings to make the vectors auditable.
        cases = [
            ("HTM", "02" "16" "39", "22:57"),
            ("VTM", "02" "39" "16", "22:57"),
            # HDA stores hexadecimal bytes: December is 0x0c, not BCD 0x12.
            ("HDA", "04" "08" "0c" "07" "1a", "08.12.2026"),
            ("HDA:3", "03" "08" "0c" "1a", "08.12.2026"),
            ("TTM", "01" "89", "22:50"),
        ]
        for typ, reply, expected in cases:
            with self.subTest(typ=typ):
                self.assertEqual(decode_telegram(reply, [{"typ": typ}])[0]["value"], expected)

    def test_bit_field_aligns_before_ign_and_time(self):
        fields = [{"typ": typ} for typ in
                  ("UCH", "BI0:7", "IGN:2", "UCH", "UCH", "UCH", "HTM")]
        reply = "09" "05" "80" "aa" "bb" "19" "0c" "17" "16" "39"
        values = [f["value"] for f in decode_telegram(reply, fields)]
        self.assertEqual(values, [5, 0, None, 25, 12, 23, "22:57"])

    def test_registers_measurements_and_detail_show_timers(self):
        regs = json.loads(views.dispatch({"view": "registres"}))
        short = next(r for r in regs if r["register"] == "00" and not r.get("sub"))
        self.assertEqual(short["last_val"], "zone_1")
        self.assertEqual(short["last_reply"], SHORT_REPLY)
        self.assertEqual(short["last_value_ts"], "2026-01-01 00:00:00")
        self.assertEqual(short["last_type"], "timer_target")
        prog = next(r for r in regs if r["register"] == "00" and r.get("sub")
                    and r["csv_id"].endswith("· prog"))
        self.assertEqual(prog["last_val"], HEX_PROGRAM)
        long = next(r for r in regs if r["register"] == "0007" and not r.get("sub"))
        self.assertEqual(long["last_val"], HEX_PROGRAM)
        self.assertEqual(long["fmt_used"], "HEX:12")
        self.assertEqual(long["last_reply"], LONG_REPLY)
        self.assertEqual(long["last_type"], "HEX:12")

        mesures = json.loads(views.dispatch({"view": "mesures"}))["rows"]
        self.assertEqual(next(r for r in mesures if r["register"] == "0007"
                              and not r.get("sub"))["val_dec"], HEX_PROGRAM)
        self.assertTrue(any(r["register"] == "00" and r.get("sub")
                            and r["val_dec"] == HEX_PROGRAM for r in mesures))
        self.assertTrue(all(r["dump_session_id"] is None
                            and r["dump_cycle_id"] is None
                            and r["cycle_number"] is None for r in mesures))

        detail = json.loads(views.dispatch({"view": "detail", "reg": "0007"}))
        self.assertEqual(detail["fields"][0]["value"], HEX_PROGRAM)
        self.assertEqual(detail["rows"][0]["val_dec"], HEX_PROGRAM)
        serie = json.loads(views.dispatch({"view": "serie", "reg": "0007", "col": "dec"}))
        self.assertTrue(serie["text"])
        self.assertEqual(serie["pts"], [])

    def test_detail_returns_the_exact_active_csv_source_line(self):
        known = json.loads(views.dispatch({"view": "detail", "reg": "0007"}))
        self.assertEqual(known["csv_line"], csvconfig.CFG_LINES["0007"])
        self.assertIn("HEX:12", known["csv_line"])
        unknown = json.loads(views.dispatch({"view": "detail", "reg": "abcd"}))
        self.assertEqual(unknown["csv_line"], "")
        self.assertEqual(unknown["rows"], [])

    def test_detail_reload_refreshes_template_type(self):
        with open(self.tpl_path, "a", encoding="utf-8") as f:
            f.write("status,BCD:2,1=old;2=two\n")
        with open(self.csv_path, "a", encoding="utf-8") as f:
            f.write(csv_row("c04b", "boiler_status", [
                ("_ignored", "IGN:1", "", ""),
                ("Boiler status", "status", "", ""),
            ]) + "\n")
        self.assertTrue(csvconfig.load_all())
        self.insert_search_measure(
            "c04b", "2026-01-02 00:00:01", "03010102", "boiler.boiler_status")
        first = json.loads(views.dispatch({"view": "detail", "reg": "c04b"}))
        self.assertEqual(first["fields"][-1]["typ"], "BCD:2")

        with open(self.tpl_path, "w", encoding="utf-8") as f:
            f.write("timer_target,UCH,1=zone_1;7=dhw\n")
            f.write("status,BCD:1,1=new;2=two\n")
        second = json.loads(views.dispatch(
            {"view": "detail", "reg": "c04b", "reload": "1"}))
        self.assertTrue(second["reloaded"])
        self.assertEqual(csvconfig.CFG_TPL["status"][2], "BCD:1")
        self.assertEqual(second["fields"][-1]["typ"], "BCD:1")

    def test_registers_fall_back_to_config_csv_id(self):
        csvconfig.CFG_NAME["0011"] = "dhw.dhw_withdrawal"
        con = sqlite3.connect(self.db_path)
        try:
            con.execute(
                "INSERT INTO mesures (register,timestamp,reply,csv_id,erreur)"
                " VALUES (?,?,?,?,?)",
                ("0011", "2026-01-01 00:00:00", "020100", "", ""))
            con.commit()
        finally:
            con.close()
        regs = json.loads(views.dispatch({"view": "registres", "reg": "0011"}))
        row = next(r for r in regs if r["register"] == "0011" and not r.get("sub"))
        self.assertEqual(row["csv_id"], "dhw.dhw_withdrawal")

    def test_register_export_metadata_uses_last_valid_measurement(self):
        # A later empty reply or communication error must not replace the last
        # real value in the live-register export metadata.
        con = sqlite3.connect(self.db_path)
        try:
            con.executemany(
                "INSERT INTO mesures (register,timestamp,reply,csv_id,erreur)"
                " VALUES (?,?,?,?,?)",
                [("00", "2026-01-02 00:00:00", "0100", "boiler.timer_short", ""),
                 ("00", "2026-01-03 00:00:00", SHORT_REPLY, "boiler.timer_short", "bus"),
                 ("0008", "2026-01-02 00:00:00", "0100", "boiler.error_only", ""),
                 ("0008", "2026-01-03 00:00:00", SHORT_REPLY, "boiler.error_only", "bus")])
            con.commit()
        finally:
            con.close()

        regs = json.loads(views.dispatch({"view": "registres"}))
        short = next(r for r in regs if r["register"] == "00" and not r.get("sub"))
        self.assertEqual(short["last_value_ts"], "2026-01-01 00:00:00")
        self.assertEqual(short["last_reply"], SHORT_REPLY)
        self.assertEqual(short["last_val"], "zone_1")
        self.assertEqual(short["last_type"], "timer_target")
        error_only = next(r for r in regs if r["register"] == "0008")
        self.assertEqual(error_only["n_val"], 0)
        self.assertEqual(error_only["last_reply"], "")

    def test_detail_completes_generic_conversions_from_reply(self):
        # Simulate an old row whose generic columns were never populated.
        con = sqlite3.connect(self.db_path)
        try:
            con.execute("INSERT INTO mesures (register,timestamp,reply) VALUES (?,?,?)",
                        ("4060", "2026-01-01 00:00:00", "0300a6ff"))
            con.commit()
        finally:
            con.close()

        detail = json.loads(views.dispatch({"view": "detail", "reg": "4060"}))
        row = detail["rows"][0]
        expected = {
            "uch": "0", "uch_signed": "0", "uin_le": "65446",
            "uin_le_div10": "6544.6", "sin_le": "-90", "sin_le_div10": "-9",
            "uin_be": "42751", "uin_be_div10": "4275.1",
            "sin_be": "-22785", "sin_be_div10": "-2278.5",
        }
        for col, value in expected.items():
            with self.subTest(col=col):
                self.assertEqual(row[col], value)

        filtered = json.loads(views.dispatch({
            "view": "detail", "reg": "4060",
            "dfl": json.dumps([{"c": "sin_be", "o": "eq", "v": "-22785"}]),
        }))
        self.assertEqual(filtered["n"], 1)

        # The analysis view must not persist its derived conversions.
        con = sqlite3.connect(self.db_path)
        try:
            stored = con.execute("SELECT uin_le FROM mesures WHERE register = ?",
                                 ("4060",)).fetchone()[0]
        finally:
            con.close()
        self.assertIsNone(stored)

    def test_temporary_test_divisor_updates_detail_and_series_only(self):
        # Unknown register, like 6013: generic numeric columns must be testable
        # without a CSV definition. NN=3, payload 00 58 02 -> UIN LE 600.
        self.insert_search_measure("6013", "2026-01-01 00:00:00", "03005802")
        plain = json.loads(views.dispatch({"view": "detail", "reg": "6013"}))
        tested = json.loads(views.dispatch({
            "view": "detail", "reg": "6013", "test_div": "60"}))
        self.assertEqual(plain["rows"][0]["uin_le"], "600")
        row = tested["rows"][0]
        self.assertEqual(row["uin_le"], 10)
        self.assertEqual(row["uin_le_div10"], 1)
        self.assertEqual(row["reply"], "03005802")
        self.assertEqual(row["timestamp"], "2026-01-01 00:00:00")
        self.assertEqual(row["nn"], "3")
        self.assertEqual(row["ign"], "0")

        filtered = json.loads(views.dispatch({
            "view": "detail", "reg": "6013", "test_div": "60",
            "dfl": json.dumps([{"c": "uin_le", "o": "eq", "v": "10"}]),
        }))
        self.assertEqual(filtered["n"], 1)
        for _ in range(2):   # repeated requests must never divide cumulatively
            series = json.loads(views.dispatch({
                "view": "serie", "reg": "6013", "col": "uin_le", "test_div": "60"}))
            self.assertEqual(series[0]["y"], 10)

        # Known enum labels and textual fields are not numeric test candidates.
        text = json.loads(views.dispatch({
            "view": "detail", "reg": "00", "test_div": "60"}))
        self.assertEqual(text["rows"][0]["val_dec"], "zone_1")
        self.assertEqual(text["fields"][0]["value"], "zone_1")

        # The request-scoped display transformation never rewrites SQLite.
        con = sqlite3.connect(self.db_path)
        try:
            stored = con.execute("SELECT uin_le FROM mesures WHERE register = ?",
                                 ("6013",)).fetchone()[0]
        finally:
            con.close()
        self.assertEqual(stored, "600")

    def test_temporary_test_divisor_applies_to_every_csv_field(self):
        self.load_config_rows(csv_row("6014", "multi", [
            ("first", "UIN", "", ""), ("second", "UIN", "", ""),
        ]))
        self.insert_search_measure("6014", "2026-01-01 00:00:00", "0458023400")
        tested = json.loads(views.dispatch({
            "view": "detail", "reg": "6014", "test_div": "60"}))
        self.assertEqual(tested["rows"][0]["val_dec"], 10)
        subs = tested["rows"][0]["_subs"]
        self.assertEqual([s["name"] for s in subs], ["first", "second"])
        self.assertEqual(subs[0]["value"], 10)
        self.assertAlmostEqual(subs[1]["value"], 52 / 60)
        self.assertEqual(tested["fields"][0]["value"], 10)
        self.assertAlmostEqual(tested["fields"][1]["value"], 52 / 60)
        series = json.loads(views.dispatch({
            "view": "serie", "reg": "6014", "col": "dec", "test_div": "60"}))
        self.assertEqual(series["pts"][0]["y"], 10)

    def test_temporary_test_divisor_preserves_numeric_enum_labels(self):
        self.load_config_rows(csv_row("6015", "numeric_enum", [
            ("state", "UCH", "0=zero;1=60", ""), ("value", "UCH", "", ""),
        ]))
        self.insert_search_measure("6015", "2026-01-01 00:00:00", "020102")
        tested = json.loads(views.dispatch({
            "view": "detail", "reg": "6015", "test_div": "60"}))
        self.assertEqual(tested["rows"][0]["val_dec"], "60")
        self.assertEqual(tested["rows"][0]["_subs"][0]["value"], "60")
        self.assertAlmostEqual(tested["rows"][0]["_subs"][1]["value"], 2 / 60)
        self.assertEqual(tested["fields"][0]["value"], "60")
        self.assertAlmostEqual(tested["fields"][1]["value"], 2 / 60)
        series = json.loads(views.dispatch({
            "view": "serie", "reg": "6015", "col": "dec", "test_div": "60"}))
        self.assertIsNone(series["enum"])
        self.assertAlmostEqual(series["pts"][0]["y"], 1 / 60)

    def test_temporary_test_divisor_preserves_numeric_looking_text(self):
        self.load_config_rows(csv_row("6016", "text_and_number", [
            ("raw", "HEX:1", "", ""), ("value", "UCH", "", ""),
        ]))
        self.insert_search_measure("6016", "2026-01-01 00:00:00", "026003")
        tested = json.loads(views.dispatch({
            "view": "detail", "reg": "6016", "test_div": "60"}))
        self.assertEqual(tested["rows"][0]["val_dec"], "60")
        self.assertEqual(tested["rows"][0]["_subs"][0]["value"], "60")
        self.assertAlmostEqual(tested["rows"][0]["_subs"][1]["value"], 3 / 60)
        self.assertEqual(tested["fields"][0]["value"], "60")
        self.assertAlmostEqual(tested["fields"][1]["value"], 3 / 60)

    def test_registers_raw_value_follows_positional_ign(self):
        with open(self.tpl_path, "a", encoding="utf-8") as f:
            f.write("boiler_status,BCD,1=standby;2=heating\n")
        with open(self.csv_path, "a", encoding="utf-8") as f:
            f.write(csv_row("c04b", "boiler_status", [
                ("_ignored", "IGN:1", "", ""),
                ("Boiler status", "boiler_status", "", ""),
            ]) + "\n")
        self.assertTrue(csvconfig.load_all())
        self.insert_search_measure(
            "c04b", "2026-12-24 00:47:39", "020101", "boiler.boiler_status")

        registers = json.loads(views.dispatch({"view": "registres", "reg": "c04b"}))
        self.assertEqual(registers[0]["last_raw"], "1")
        self.assertEqual(registers[0]["last_val"], "standby")
        con = sqlite3.connect(self.db_path)
        try:
            stored = con.execute(
                "SELECT bcd FROM mesures WHERE register='c04b'").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(stored, "101")  # generic stored column is not rewritten

    def test_z3_heat_request_raw_value_follows_active_direct_read_ign(self):
        # Keep the active r row first and the legacy w row second, as in the
        # real configuration. Both main fields intentionally have no name.
        self.load_config_rows(
            csv_row("1b19", "z3_heat_request", [
                ("", "IGN:1", "", ""),
                ("", "BCD", "0=off;1=on", ""),
            ], kind="r"),
            csv_row("1b19", "z3_heat_request", [
                ("", "BCD", "0=off;1=on", ""),
                ("Zone number", "IGN", "", ""),
            ], kind="w"),
        )
        cfg = csvconfig.CFG_FMT["1b19"]
        self.assertEqual((cfg["idx"], cfg["col"]), (1, "bcd"))
        self.assertEqual(cfg["enum"], {0: "off", 1: "on"})
        self.insert_search_measure(
            "1b19", "2026-12-24 00:14:09", "020100",
            "easy_control_bus.z3_heat_request")

        registers = json.loads(views.dispatch({"view": "registres", "reg": "1b19"}))
        self.assertEqual(registers[0]["last_raw"], "0")
        self.assertEqual(registers[0]["last_val"], "off")
        detail = json.loads(views.dispatch({"view": "detail", "reg": "1b19"}))
        self.assertEqual(detail["rows"][0]["val_dec"], "off")
        con = sqlite3.connect(self.db_path)
        try:
            stored = con.execute(
                "SELECT bcd FROM mesures WHERE register='1b19'").fetchone()[0]
        finally:
            con.close()
        self.assertEqual(stored, "100")  # generic stored column is not rewritten

    def test_dhw_real_temp_ignores_status_byte_and_uses_uin_little_endian(self):
        with open(self.csv_path, "a", encoding="utf-8") as f:
            f.write(csv_row("6147", "dhw_real_temp", [
                ("", "IGN:1", "", ""), ("", "UIN", "10", "°C"),
            ]) + "\n")
        self.assertTrue(csvconfig.load_all())
        cfg = csvconfig.CFG_FMT["6147"]
        self.assertEqual((cfg["idx"], cfg["col"], cfg["div"]),
                         (1, "uin_le", 10.0))
        self.insert_search_measure(
            "6147", "2026-01-02 00:00:01", "03016400", "dhw.dhw_real_temp")

        decoded = decode_dump("03016400")
        self.assertEqual(decoded["uin_le"], "100")
        self.assertEqual(decoded["uin_be"], "25600")
        self.assertEqual(val_from_reply("6147", "03016400"), 10.0)
        self.assertEqual(num_from_reply("6147", "03016400"), 10.0)
        detail = json.loads(views.dispatch({"view": "detail", "reg": "6147"}))
        self.assertEqual(float(detail["rows"][0]["val_dec"]), 10.0)
        self.assertEqual(detail["rows"][0]["uin_le"], "100")
        self.assertEqual(detail["rows"][0]["uin_be"], "25600")
        measures = json.loads(views.dispatch({"view": "mesures", "reg": "6147"}))["rows"]
        self.assertEqual(float(measures[0]["val_dec"]), 10.0)
        self.assertEqual(measures[0]["fmt_used"], "uin_le/10")
        registers = json.loads(views.dispatch({"view": "registres", "reg": "6147"}))
        self.assertEqual(registers[0]["last_raw"], "100")
        self.assertEqual(float(registers[0]["last_val"]), 10.0)

    def test_broadcast_only_main_field_uses_right_aligned_fallback(self):
        self.load_config_rows(
            csv_row("6075", "flow_temp", [("temp", "UIN", "10", "°C")], kind="b"),
            csv_row("6a76", "scaled", [("value", "UIN", "100", "")], kind="b"),
        )
        fields = csvconfig.CFG_FIELDS["6075"]
        left = decode_telegram("03013403", fields)
        right = decode_telegram("03013403", fields, reg="6075")
        self.assertEqual(left[0]["value"], 1331.3)
        self.assertNotIn("right_aligned", left[0])
        self.assertEqual(right[0]["value"], 82.0)
        self.assertTrue(right[0]["right_aligned"])
        self.assertEqual(val_from_reply("6075", "03013403"), 82.0)
        self.assertEqual(num_from_reply("6075", "03013403"), 82.0)
        self.assertEqual(val_from_reply("6a76", "03019600"), 1.5)

    def test_broadcast_only_fallback_handles_signed_values(self):
        self.load_config_rows(csv_row(
            "7118", "signed", [("value", "SIN", "10", "")], kind="b"))
        decoded = decode_telegram(
            "0301ffff", csvconfig.CFG_FIELDS["7118"], reg="7118")
        self.assertEqual(decoded[0]["value"], -0.1)
        self.assertEqual(decoded[0]["base_num"], -1)
        self.assertTrue(decoded[0]["right_aligned"])

    def test_broadcast_only_fallback_requires_no_read_definition(self):
        row = csv_row("6075", "flow_temp", [("temp", "UIN", "10", "°C")])
        self.load_config_rows(
            csv_row("6075", "flow_temp", [("temp", "UIN", "10", "°C")], kind="b"),
            row,
        )
        self.assertEqual(csvconfig.CFG_KINDS["6075"], {"b", "r"})
        decoded = decode_telegram(
            "03013403", csvconfig.CFG_FIELDS["6075"], reg="6075")
        self.assertEqual(decoded[0]["value"], 1331.3)
        self.assertNotIn("right_aligned", decoded[0])

    def test_broadcast_only_fallback_rejects_offset_and_bad_lengths(self):
        self.load_config_rows(csv_row("6075", "offset", [
            ("status", "IGN:1", "", ""), ("temp", "UIN", "10", "°C"),
        ], kind="b"))
        offset = decode_telegram(
            "03013403", csvconfig.CFG_FIELDS["6075"], reg="6075")
        self.assertEqual(offset[1]["offset"], 1)
        self.assertNotIn("right_aligned", offset[1])

        self.load_config_rows(csv_row(
            "6075", "length", [("temp", "UIN", "10", "°C")], kind="b"))
        for reply in ("04013403", "04013403ff"):
            with self.subTest(reply=reply):
                decoded = decode_telegram(
                    reply, csvconfig.CFG_FIELDS["6075"], reg="6075")
                self.assertEqual(decoded[0]["value"], 1331.3)
                self.assertNotIn("right_aligned", decoded[0])

    def test_broadcast_only_fallback_leaves_multi_value_telegrams_unchanged(self):
        self.load_config_rows(csv_row("6075", "multi", [
            ("temp", "UIN", "10", "°C"), ("mode", "UCH", "", ""),
        ], kind="b"))
        fields = csvconfig.CFG_FIELDS["6075"]
        plain = decode_telegram("040134032a", fields)
        decoded = decode_telegram("040134032a", fields, reg="6075")
        self.assertEqual([f["value"] for f in decoded],
                         [f["value"] for f in plain])
        self.assertEqual([f["value"] for f in decoded], [1331.3, 3])
        self.assertTrue(all("right_aligned" not in f for f in decoded))

    def test_broadcast_only_fallback_updates_views_without_changing_raw_columns(self):
        self.load_config_rows(csv_row(
            "6075", "flow_temp", [("temp", "UIN", "10", "°C")], kind="b"))
        self.insert_search_measure(
            "6075", "2026-01-02 00:00:01", "03013403", "boiler.flow_temp")
        measures = json.loads(views.dispatch({"view": "mesures", "reg": "6075"}))["rows"]
        self.assertEqual(float(measures[0]["val_dec"]), 82.0)
        self.assertEqual(measures[0]["uin_le"], "820")
        self.assertEqual(measures[0]["uin_be"], "13315")
        self.assertEqual(measures[0]["val_mismatch"], "")

        registers = json.loads(views.dispatch({"view": "registres", "reg": "6075"}))
        self.assertEqual(float(registers[0]["last_val"]), 82.0)
        detail = json.loads(views.dispatch({"view": "detail", "reg": "6075"}))
        self.assertEqual(float(detail["rows"][0]["val_dec"]), 82.0)
        self.assertEqual(float(detail["fields"][0]["value"]), 82.0)
        self.assertEqual(detail["rows"][0]["uin_le"], "820")
        self.assertEqual(detail["rows"][0]["uin_be"], "13315")

        con = sqlite3.connect(self.db_path)
        try:
            stored = con.execute(
                "SELECT uin_le, uin_be FROM mesures WHERE register = ?",
                ("6075",)).fetchone()
        finally:
            con.close()
        self.assertEqual(stored, ("820", "13315"))

    def test_mismatch_only_compares_aligned_unscaled_values(self):
        enum = {0: "off", 1: "on"}
        formats = {
            "0c19": {"idx": 1, "col": "uch", "div": 1.0, "enum": enum},
            "6147": {"idx": 1, "col": "uin_le", "div": 10.0},
            "7118": {"idx": 1, "col": "sin_le", "div": 10.0},
            "d746": {"idx": 0, "col": "bcd", "div": 1.0,
                     "enum": {0: "off", 1: "delayed_on", 2: "always_on"}},
            "0001": {"idx": 0, "col": "uch", "div": 1.0, "enum": enum},
            "0002": {"idx": 0, "col": "uch", "div": 1.0, "enum": enum},
        }
        fields = {
            "0c19": [{"typ": "IGN:1"}, {"typ": "UCH", "div": 1.0, "enum": enum}],
            "6147": [{"typ": "IGN:1"}, {"typ": "UIN", "div": 10.0}],
            "7118": [{"typ": "IGN:1"}, {"typ": "SIN", "div": 10.0}],
            "d746": [{"typ": "BCD:2", "div": 1.0,
                      "enum": {0: "off", 1: "delayed_on", 2: "always_on"}}],
            "0001": [{"typ": "UCH", "div": 1.0, "enum": enum}],
            "0002": [{"name": "main", "typ": "UCH", "div": 1.0, "enum": enum},
                     {"name": "other", "typ": "UCH", "div": 1.0, "enum": enum}],
        }
        con = sqlite3.connect(self.db_path)
        try:
            con.executemany(
                "INSERT INTO mesures (register,timestamp,reply,csv_id,nn,ign,uch,"
                "uin_le,sin_le,bcd) VALUES (?,?,?,?,?,?,?,?,?,?)",
                [("0c19", "2026-01-02 00:00:00", "020100", "boiler.heating_flame",
                  "2", "1", "1", "", "", ""),
                 ("6147", "2026-01-02 00:00:01", "03016400", "boiler.temp",
                  "3", "1", "1", "100", "", ""),
                 ("7118", "2026-01-02 00:00:02", "0301b800", "boiler.z1_room_temp",
                  "3", "1", "1", "", "184", ""),
                 ("d746", "2026-01-02 00:00:03", "020100", "dhw.comfort_state",
                  "2", "1", "1", "", "", "100"),
                 ("0001", "2026-01-02 00:00:04", "0100", "boiler.aligned",
                  "1", "0", "1", "", "", ""),
                 ("0002", "2026-01-02 00:00:05", "020001", "boiler.parent",
                  "2", "0", "1", "", "", "")])
            con.commit()
        finally:
            con.close()

        with mock.patch.object(csvconfig, "CFG_FMT", formats), \
                mock.patch.object(csvconfig, "CFG_FIELDS", fields):
            rows = json.loads(views.dispatch({"view": "mesures"}))["rows"]
        by_reg = {r["register"]: r for r in rows if not r.get("sub")}

        # IGN:1 + onoff: 020100 means off; raw uch=1 is the ignored byte.
        self.assertEqual(by_reg["0c19"]["val_dec"], "off")
        self.assertEqual(by_reg["0c19"]["val_mismatch"], "")
        # The positional values are 100/10=10 and 184/10=18.4; the aligned raw
        # columns are equal before scaling, so the old warnings must disappear.
        self.assertEqual(by_reg["6147"]["val_dec"], "10")
        self.assertEqual(by_reg["6147"]["val_mismatch"], "")
        self.assertEqual(by_reg["7118"]["val_dec"], "18.4")
        self.assertEqual(by_reg["7118"]["val_mismatch"], "")
        # Multi-byte BCD uses a different byte order in the dump raw column.
        self.assertEqual(by_reg["d746"]["val_dec"], "delayed_on")
        self.assertEqual(by_reg["d746"]["val_mismatch"], "")
        # Real disagreements on aligned, unscaled UCH fields remain visible.
        self.assertEqual(by_reg["0001"]["val_mismatch"], "0 (off) ≠ uch 1")
        self.assertEqual(by_reg["0002"]["val_mismatch"], "0 (off) ≠ uch 1")
        # A parent warning must not be copied onto its named sub-rows.
        subrows = [r for r in rows if r["register"] == "0002" and r.get("sub")]
        self.assertEqual(len(subrows), 2)
        self.assertTrue(all(r["val_mismatch"] == "" for r in subrows))

    def test_value_search_all_encodings_period_scope_and_latest(self):
        rows = [
            ("1001", "2026-01-01 00:00:00", "020600", ""),      # uch = 6
            ("1002", "2026-01-01 00:00:01", "03013c00", ""),    # 60 /10 = 6
            ("1003", "2026-01-01 00:00:02", "03015802", ""),    # CSV 600 /100 = 6
            ("1004", "2026-01-01 00:00:03", "0301003c", ""),    # BE 60 /10 = 6
            ("1005", "2026-01-01 00:00:04", "04013c0000", ""),  # U3N 60 /10 = 6
            ("1006", "2026-01-01 00:00:05", "020006", ""),      # BCD = 6
            ("1007", "2026-01-01 00:00:06", "03014000", ""),    # 64 /10 = 6.4
            ("1008", "2026-01-01 00:00:07", "02ff00", ""),      # signed UCH = -1
            ("1010", "2026-01-01 00:00:08", "020600", ""),      # older match
            ("1010", "2026-01-03 00:00:00", "020700", ""),      # latest non-match
            ("1011", "2026-01-01 00:00:09", "020600", "bus"),  # excluded error
        ]
        for reg, timestamp, reply, erreur in rows:
            self.insert_search_measure(reg, timestamp, reply, erreur=erreur)
        # Legacy rows may have a valid reply but empty generic decoded columns.
        self.insert_search_measure("1012", "2026-01-01 00:00:10", "020600")
        con = sqlite3.connect(self.db_path)
        try:
            con.execute("UPDATE mesures SET uch='', uch_signed='', bcd=''"
                        " WHERE register='1012'")
            con.commit()
        finally:
            con.close()
        fields = {
            "1003": [
                {"name": "padding", "typ": "IGN:1", "div": 1.0},
                {"name": "duration", "typ": "UIN", "div": 100.0,
                 "unit": "min", "enum": None},
            ],
        }
        formats = {"1003": {**fields["1003"][1], "idx": 1, "col": "uin_le"}}

        def search(**q):
            return json.loads(views.dispatch({"view": "value_search", **q}))

        with mock.patch.object(csvconfig, "CFG_FIELDS", fields), \
                mock.patch.object(csvconfig, "CFG_FMT", formats):
            result = search(value="6", mode="latest", scope="all")
            self.assertNotIn("error", result)
            matches = result["results"]
            by_reg = {}
            for match in matches:
                by_reg.setdefault(match["register"], []).append(match)

            self.assertIn("uch", {m["format"] for m in by_reg["1001"]})
            scaled = next(m for m in by_reg["1002"]
                          if m["format"] == "uin_le_div10")
            self.assertEqual((str(scaled["raw"]), scaled["value"]), ("60", 6))
            positional = next(m for m in by_reg["1003"]
                              if m["format"] == "UIN/100")
            self.assertEqual((positional["field"], str(positional["raw"]),
                              positional["value"], positional["unit"]),
                             ("duration", "600", 6, "min"))
            self.assertIn("uin_be_div10", {m["format"] for m in by_reg["1004"]})
            self.assertIn("uin3_le_div10", {m["format"] for m in by_reg["1005"]})
            self.assertIn("bcd", {m["format"] for m in by_reg["1006"]})
            self.assertIn("uch", {m["format"] for m in by_reg["1012"]})
            self.assertNotIn("1007", by_reg)       # outside zero tolerance
            self.assertNotIn("1010", by_reg)       # latest row does not match
            self.assertNotIn("1011", by_reg)       # error row excluded

            tolerant = search(value="6", tol="0.5", mode="latest", scope="list",
                              regs="1007")
            self.assertTrue(any(m["value"] == 6.4 for m in tolerant["results"]))
            signed = search(value="-1", mode="latest", scope="list", regs="1008")
            self.assertIn("uch_signed", {m["format"] for m in signed["results"]})
            raw600 = search(value="600", mode="latest", scope="list", regs="1003")
            self.assertIn("UIN raw", {m["format"] for m in raw600["results"]})
            raw60 = search(value="60", mode="latest", scope="list",
                           regs="1002,1004")
            self.assertIn("uin_le", {m["format"] for m in raw60["results"]
                                     if m["register"] == "1002"})
            self.assertIn("uin_be", {m["format"] for m in raw60["results"]
                                     if m["register"] == "1004"})

            subset = search(value="6", mode="latest", scope="list",
                            regs="1002 1004")
            self.assertEqual({m["register"] for m in subset["results"]},
                             {"1002", "1004"})
            period = {"from": "2026-01-01T00:00", "to": "2026-01-02T00:00",
                      "scope": "list", "regs": "1010", "value": "6"}
            latest_period = search(mode="latest", **period)
            history_period = search(mode="history", **period)
            self.assertTrue(latest_period["results"])
            self.assertTrue(history_period["results"])
            for match in latest_period["results"] + history_period["results"]:
                self.assertEqual(match["timestamp"], "2026-01-01 00:00:08")
            history_all = search(value="6", mode="history", scope="list", regs="1010")
            self.assertEqual({m["timestamp"] for m in history_all["results"]},
                             {"2026-01-01 00:00:08"})
            invalid = search(value="6", scope="list", regs="814")
            self.assertIn("error", invalid)

            # Scope=hunt uses the existing table only; the search itself never
            # creates it or writes to mesures.
            con = sqlite3.connect(self.db_path)
            try:
                before = con.execute("SELECT COUNT(*) FROM mesures").fetchone()[0]
                self.assertIsNone(con.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='hunt'"
                ).fetchone())
                con.execute("CREATE TABLE hunt (register TEXT PRIMARY KEY, added TEXT)")
                con.execute("INSERT INTO hunt VALUES ('1002', '2026-01-01')")
                con.commit()
            finally:
                con.close()
            hunted = search(value="6", mode="latest", scope="hunt")
            self.assertEqual({m["register"] for m in hunted["results"]}, {"1002"})
            con = sqlite3.connect(self.db_path)
            try:
                self.assertEqual(con.execute("SELECT COUNT(*) FROM mesures").fetchone()[0],
                                 before)
            finally:
                con.close()

    def test_value_search_history_pages_without_gaps_or_duplicates(self):
        for i, reg in enumerate(("2001", "2002", "2003")):
            self.insert_search_measure(reg, f"2026-02-01 00:00:0{i}", "020600")
        query = {"view": "value_search", "value": "6", "mode": "history",
                 "scope": "list", "regs": "2001,2002,2003"}
        with mock.patch.object(valuesearch, "SCAN_BATCH", 2), \
                mock.patch.object(valuesearch, "MAX_RESULTS", 1000):
            first = json.loads(views.dispatch(query))
            self.assertEqual(first["scanned"], 2)
            self.assertFalse(first["done"])
            self.assertIsNotNone(first["next_cursor"])
            second = json.loads(views.dispatch({**query,
                                                "cursor": str(first["next_cursor"])}))
            self.assertEqual(second["scanned"], 1)
            self.assertTrue(second["done"])
            self.assertIsNone(second["next_cursor"])
        matches = first["results"] + second["results"]
        self.assertEqual({m["register"] for m in matches}, {"2001", "2002", "2003"})
        keys = [(m["register"], m["timestamp"], m["format"], m["field"])
                for m in matches]
        self.assertEqual(len(keys), len(set(keys)))

    def test_live_read_uses_csv_value_without_writing_history(self):
        for reg, reply, expected, num, text in (
                ("00", SHORT_REPLY, "zone_1", 1, False),
                ("0007", LONG_REPLY, HEX_PROGRAM, None, True)):
            with self.subTest(reg=reg):
                with mock.patch.object(views.ebusd, "read_reg", return_value=reply) as read, \
                        mock.patch.object(views.dbstore, "insert_measure") as insert:
                    result = json.loads(views.dispatch(
                        {"view": "read", "reg": reg, "record": "0"}))
                read.assert_called_once_with(reg)
                insert.assert_not_called()
                self.assertFalse(result["inserted"])
                self.assertTrue(result["configured"])
                self.assertEqual(result["value"], expected)
                self.assertEqual(result["num"], num)
                self.assertEqual(result["text"], text)


class ConversionTestDivisorTests(unittest.TestCase):
    """Pure synthetic conversion API tests; no database, CSV or bus access."""

    def convert(self, hex_value, **params):
        query = {"view": "convert", "hex": hex_value}
        query.update(params)
        with mock.patch.object(views.decodeprefs, "refresh",
                               side_effect=AssertionError("database access")):
            return json.loads(views.dispatch(query))

    def row(self, payload, type_id):
        return next(row for row in payload["results"] if row["type"] == type_id)

    def test_conversion_divisor_is_request_scoped_and_not_cumulative(self):
        plain = self.convert("03005802", offset=1)
        tested = self.convert("03005802", offset=1, test_div="60")
        repeated = self.convert("03005802", offset=1, test_div="60")
        restored = self.convert("03005802", offset=1, test_div="1")
        for payload in (plain, tested, repeated, restored):
            self.assertEqual(payload["nn"], 3)
            self.assertEqual(payload["payload"], "00 58 02")
            self.assertEqual(payload["offset"], 1)
        self.assertEqual(self.row(plain, "UIN")["value"], 600)
        self.assertEqual(self.row(plain, "UIN")["display"], "600")
        for payload in (tested, repeated):
            row = self.row(payload, "UIN")
            self.assertEqual(row["value"], 10)
            self.assertEqual(row["display"], "10")
            self.assertEqual(row["raw_value"], 600)
            self.assertEqual(row["example"], self.row(plain, "UIN")["example"])
        self.assertEqual(self.row(restored, "UIN")["value"], 600)
        self.assertEqual(self.row(restored, "UIN")["display"], "600")

    def test_conversion_divisor_preserves_text_dates_errors_and_raw_values(self):
        numeric_text = self.convert("0160", test_div=60)
        self.assertEqual(self.row(numeric_text, "UCH")["value"], 1.6)
        self.assertEqual(self.row(numeric_text, "HEX")["display"], "60")
        self.assertEqual(self.row(numeric_text, "HEX")["value"], "60")

        weekday = self.convert("0101", test_div=60)
        self.assertEqual(self.row(weekday, "HDY")["display"], "Mon")
        self.assertEqual(self.row(weekday, "HDY")["raw_value"], 1)

        dates = self.convert("021504", test_div=60)
        self.assertEqual(self.row(dates, "HTM")["display"], "21:04")
        self.assertEqual(self.row(dates, "MIN")["display"], "17:25")
        self.assertEqual(self.row(dates, "HEX")["display"], "15")

        bits = self.convert("0108", test_div=60)
        self.assertAlmostEqual(self.row(bits, "BI3")["value"], 1 / 60)
        self.assertEqual(self.row(bits, "BI3")["raw_value"], 1)
        self.assertEqual(bits["payload"], "08")

        replacement = self.convert("01ff", test_div=60)
        self.assertEqual(self.row(replacement, "UCH")["display"], "-")
        self.assertEqual(self.row(replacement, "UCH")["raw_value"], 255)
        project = self.convert("01ff", convention="project", test_div=60)
        self.assertEqual(self.row(project, "UCH")["value"], 4.25)
        self.assertEqual(self.row(project, "UCH")["raw_value"], 255)

        short_plain = self.convert("020134", ignore_first=1)
        short_tested = self.convert("020134", ignore_first=1, test_div=60)
        self.assertEqual(self.row(short_tested, "UIN")["error"],
                         self.row(short_plain, "UIN")["error"])
        self.assertIsNone(self.row(short_tested, "UIN")["value"])

    def test_conversion_divisor_invalid_values_restore_normal_decoding(self):
        for raw in ("", "0", "-2", "abc", "nan", "inf"):
            with self.subTest(test_div=raw):
                payload = self.convert("03005802", offset=1, test_div=raw)
                self.assertEqual(self.row(payload, "UIN")["value"], 600)
                self.assertEqual(self.row(payload, "UIN")["display"], "600")


class ViewerDetailSourceTests(unittest.TestCase):

    def test_raw_csv_line_button_is_available_with_and_without_measurements(self):
        base = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(base, "viewer", "index.html"), encoding="utf-8") as f:
            html = f.read()
        for marker in (
                "function csvDetailControl(d)",
                "if (!d.csv_line) return ''",
                'onclick="csvLineToggle()"',
                "function csvLineToggle()",
                "${escHtml(d.csv_line)}"):
            with self.subTest(marker=marker):
                self.assertIn(marker, html)
        self.assertEqual(html.count("${csvDetailControl(d)}"), 2)

    def test_full_raw_reply_is_visible_outside_wide_history_table(self):
        base = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(base, "viewer", "index.html"), encoding="utf-8") as f:
            html = f.read()
        for marker in (
                "function rawReplyDetailControl(m)",
                "if (!m || !m.reply) return ''",
                "Reply brute complète (dernière mesure affichée)",
                'id="dRawReply"',
                "white-space:pre-wrap;overflow-wrap:anywhere;user-select:text",
                "${escHtml(m.reply)}",
                "${rawReplyDetailControl(last)}"):
            with self.subTest(marker=marker):
                self.assertIn(marker, html)

    def test_temporary_divisor_controls_are_wired_without_persistence(self):
        base = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(base, "viewer", "index.html"), encoding="utf-8") as f:
            html = f.read()
        for marker in (
                "const testDivisors = {};",
                "function testDivisorParam(reg)",
                "function testDivisorControl(reg, compact = false)",
                "async function testDivisorSet(reg, rawValue)",
                "y = divideTestValue(y, reg);",
                "if (testDivisor(reg) !== 1) return null;",
                "${testDivisorControl(reg)}",
                "testDivisorControl(reg, true)"):
            with self.subTest(marker=marker):
                self.assertIn(marker, html)
        self.assertEqual(html.count("test_div: testDivisorParam(reg)"), 5)
        self.assertNotIn("localStorage.setItem('testDivisors'", html)
        self.assertNotIn('localStorage.setItem("testDivisors"', html)

    def test_conversion_divisor_controls_are_wired_without_persistence(self):
        base = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(base, "viewer", "index.html"), encoding="utf-8") as f:
            html = f.read()
        for marker in (
                'id="toolTestDiv"',
                "let toolTestDivisor = 1;",
                "function toolTestDivisorParam()",
                "async function toolTestDivisorSet(rawValue)",
                "test_div: toolTestDivisorParam()",
                "' | test /' + toolTestDivisor",
                "Valeur brute (sans test)",
                'onclick="toolTestDivisorSet(1)"'):
            with self.subTest(marker=marker):
                self.assertIn(marker, html)
        self.assertEqual(html.count("test_div: toolTestDivisorParam()"), 1)
        self.assertNotIn("localStorage.setItem('toolTestDivisor'", html)
        self.assertNotIn('localStorage.setItem("toolTestDivisor"', html)


if __name__ == "__main__":
    unittest.main()
