"""Official john30 vectors and read-only conversion endpoint tests.

Never uses the real measurement database, CSV configuration or ebusd bus.
"""
import json
import os
import tempfile
import unittest
from unittest import mock

from ebusd_lib import config, csvconfig, datatypes, views
from ebusd_lib.decoding import decode_telegram


def official(identifier, reply, convention="john30", offset=0):
    payload, _nn = datatypes.parse_hex_input(reply, "auto")
    return datatypes.decode_type(identifier, payload, offset=offset, convention=convention)


class OfficialVectorTests(unittest.TestCase):
    def assertDisplay(self, identifier, reply, expected):
        result = official(identifier, reply)
        self.assertEqual("", result["error"], (identifier, reply, result))
        self.assertEqual(expected, result["display"], (identifier, reply))

    def test_unsigned_and_signed_integers(self):
        cases = [
            ("UCH", "0126", "38"), ("UCH", "01fe", "254"),
            ("U1L", "01ff", "255"), ("SCH", "01a6", "-90"),
            ("SCH", "01ff", "-1"), ("S1L", "0180", "-128"),
            ("D1B", "0181", "-127"), ("UIN", "022600", "38"),
            ("UIN", "02feff", "65534"), ("UIR", "020026", "38"),
            ("UIR", "02fffe", "65534"), ("U2L", "02ffff", "65535"),
            ("SIN", "02a6ff", "-90"), ("SIN", "02ff7f", "32767"),
            ("SIR", "02ffa6", "-90"), ("S2L", "020080", "-32768"),
            ("S2B", "028000", "-32768"), ("U3N", "03260000", "38"),
            ("U3R", "03000026", "38"), ("S3N", "03a6ffff", "-90"),
            ("S3R", "03ffffa6", "-90"), ("ULG", "0426000000", "38"),
            ("ULR", "0400000026", "38"), ("SLG", "04a6ffffff", "-90"),
            ("SLR", "04ffffffa6", "-90"),
        ]
        for identifier, reply, expected in cases:
            with self.subTest(identifier=identifier, reply=reply):
                self.assertDisplay(identifier, reply, expected)

    def test_fixed_point_and_ieee754(self):
        cases = [
            ("D1C", "0127", "19.5"), ("D1C", "01c8", "100.0"),
            ("D2B", "020112", "18.004"), ("D2B", "02ffff", "-0.004"),
            ("D2C", "020112", "288.06"), ("D2C", "02ffff", "-0.06"),
            ("FLT", "02a6ff", "-0.090"), ("FLT", "02ffff", "-0.001"),
            ("FLR", "02ffa6", "-0.090"), ("FLR", "02ffff", "-0.001"),
            ("EXP", "04ec51b8bd", "-0.09"), ("EXP", "0400000000", "0.0"),
            ("EXP", "040000803e", "0.25"), ("EXR", "04bdb851ec", "-0.09"),
            ("EXR", "043f733333", "0.95"),
        ]
        for identifier, reply, expected in cases:
            with self.subTest(identifier=identifier, reply=reply):
                self.assertDisplay(identifier, reply, expected)

    def test_bcd_hcd_and_weekdays(self):
        cases = [
            ("PIN", "021234", "1234"), ("PIN", "020000", "0000"),
            ("PIN", "029999", "9999"), ("BCD", "0126", "26"),
            ("BCD:2", "022601", "126"), ("BCD:3", "03462301", "12346"),
            ("BCD:4", "0467452301", "1234567"), ("HCD", "04432d1701", "1234567"),
            ("HCD:1", "011a", "26"), ("HCD:2", "021a01", "126"),
            ("HCD:3", "032e1701", "12346"), ("BDY", "0100", "Mon"),
            ("BDY", "0106", "Sun"), ("HDY", "0101", "Mon"),
            ("HDY", "0107", "Sun"),
        ]
        for identifier, reply, expected in cases:
            with self.subTest(identifier=identifier, reply=reply):
                self.assertDisplay(identifier, reply, expected)

    def test_dates_and_times(self):
        cases = [
            ("BDA", "0426100714", "26.10.2014"),
            ("BDA", "0431120499", "31.12.2099"),
            ("BDA:3", "03261014", "26.10.2014"),
            ("BDZ", "0426100614", "26.10.2014"),
            ("HDA", "041a0a070e", "26.10.2014"),
            ("HDA", "041f0c0463", "31.12.2099"),
            ("HDA:3", "031a0a0e", "26.10.2014"),
            ("DAY", "02d0a3", "26.10.2014"),
            ("DAY", "02ac8e", "01.01.2000"),
            ("DTM", "0400000000", "01.01.2009 00:00"),
            ("DTM", "0473128000", "16.12.2024 16:51"),
            ("DTM", "041f4eda02", "31.12.2099 23:59"),
            ("BTI", "03580421", "21:04:58"), ("BTI", "03595923", "23:59:59"),
            ("HTI", "0315043a", "21:04:58"), ("VTI", "033a0415", "21:04:58"),
            ("BTM", "020421", "21:04"), ("BTM", "020024", "24:00"),
            ("HTM", "021504", "21:04"), ("VTM", "020415", "21:04"),
            ("MIN", "02f004", "21:04"), ("MIN", "02a005", "24:00"),
            ("TTM", "0188", "22:40"), ("TTH", "012d", "22:30"),
            ("TTH", "0130", "24:00"), ("TTQ", "015a", "22:30"),
            ("TTQ", "0160", "24:00"),
        ]
        for identifier, reply, expected in cases:
            with self.subTest(identifier=identifier, reply=reply):
                self.assertDisplay(identifier, reply, expected)

    def test_strings_hex_ignore_and_bits(self):
        cases = [
            ("STR:10", "0a48616c6c6f2c20447521", "Hallo, Du!"),
            ("STR:*", "056162636465", "abcde"),
            ("NTS:10", "0a48616c6c6f2c20447500", "Hallo, Du"),
            ("NTS:*", "06616263646500", "abcde"),
            ("HEX", "0120", "20"),
            ("HEX:10", "0a48616c6c6f2c20447521", "48 61 6c 6c 6f 2c 20 44 75 21"),
            ("HEX:*", "0548616c6c6f", "48 61 6c 6c 6f"),
            ("IGN:10", "0a00000000000000000000", ""),
            ("BI0", "0104", "0"), ("BI2", "0104", "1"),
            ("BI3", "0108", "1"), ("BI3:2", "0118", "3"),
            ("BI0:3", "0105", "5"), ("BI7", "0180", "1"),
        ]
        for identifier, reply, expected in cases:
            with self.subTest(identifier=identifier, reply=reply):
                self.assertDisplay(identifier, reply, expected)

    def test_replacements_and_invalid_values(self):
        missing = [
            ("UCH", "01ff", "-"), ("UIN", "02ffff", "-"),
            ("SCH", "0180", "-"), ("SIN", "020080", "-"),
            ("FLT", "020080", "-"), ("BCD", "01ff", "-"),
            ("BCD:2", "02ffff", "-"), ("EXP", "040000c07f", "-"),
            ("EXR", "047fc00000", "-"), ("BDA", "04ffff00ff", "-.-.-"),
            ("DAY", "02ffff", "-.-.-"), ("BTI", "03ffffff", "-:-:-"),
            ("MIN", "02ffff", "-:-"), ("TTM", "0190", "-:-"),
            ("TTH", "0100", "-:-"), ("TTQ", "0100", "-:-"),
        ]
        for identifier, reply, expected in missing:
            with self.subTest(identifier=identifier, reply=reply):
                self.assertDisplay(identifier, reply, expected)
        for identifier, reply in (("BCD", "019a"), ("HCD:1", "019a"),
                                  ("BDA", "0432100014"), ("BTI", "03605923"),
                                  ("MIN", "02a105"), ("DAY", "020000")):
            with self.subTest(identifier=identifier, reply=reply):
                self.assertTrue(official(identifier, reply)["error"])

    def test_truncated_time_masks_bits_after_replacement_check(self):
        self.assertDisplay("TTH", "0140", "00:00")
        self.assertDisplay("TTQ", "01df", "23:45")


class ConventionAndInputTests(unittest.TestCase):
    def test_john30_and_project_replacements_differ(self):
        cases = [("UCH", "01ff", "255"), ("UIN", "02ffff", "65535"),
                 ("SCH", "0180", "-128"), ("U3N", "03ffffff", "16777215")]
        for identifier, reply, project_expected in cases:
            with self.subTest(identifier=identifier):
                self.assertEqual("-", official(identifier, reply)["display"])
                project = official(identifier, reply, convention="project")
                self.assertEqual("", project["error"])
                self.assertEqual(project_expected, project["display"])
        strict_bcd = official("BCD", "01fa")
        project_bcd = official("BCD", "01fa", convention="project")
        self.assertTrue(strict_bcd["error"])
        self.assertEqual("160", project_bcd["display"])

    def test_uin_and_uir_use_opposite_byte_order(self):
        payload = bytes.fromhex("3403")
        self.assertEqual(820, datatypes.decode_type("UIN", payload)["value"])
        self.assertEqual(13315, datatypes.decode_type("UIR", payload)["value"])

    def test_nn_payload_offset_example(self):
        result = datatypes.convert_all("03013403", mode="auto", offset=1)
        self.assertEqual(3, result["nn"])
        self.assertEqual("01 34 03", result["payload"])
        values = {row["type"]: row for row in result["results"]}
        self.assertEqual("52", values["UCH"]["display"])
        self.assertEqual("820", values["UIN"]["display"])
        self.assertEqual("13315", values["UIR"]["display"])
        raw = datatypes.convert_all("013403", mode="payload", offset=1)
        self.assertIsNone(raw["nn"])
        raw_values = {row["type"]: row for row in raw["results"]}
        self.assertEqual("52", raw_values["UCH"]["display"])
        self.assertEqual("820", raw_values["UIN"]["display"])

    def test_ignore_first_payload_byte(self):
        for text, mode in (("03013403", "auto"), ("013403", "payload")):
            with self.subTest(text=text, mode=mode):
                result = datatypes.convert_all(text, mode=mode, ignore_first="1")
                self.assertEqual(1, result["offset"])
                self.assertTrue(result["ignore_first"])
                values = {row["type"]: row for row in result["results"]}
                self.assertEqual("52", values["UCH"]["display"])
                self.assertEqual("820", values["UIN"]["display"])
                self.assertEqual("13315", values["UIR"]["display"])
        short = datatypes.convert_all("020134", ignore_first=True)
        self.assertEqual(2, short["nn"])
        short_values = {row["type"]: row for row in short["results"]}
        self.assertEqual("52", short_values["UCH"]["display"])
        self.assertTrue(short_values["UIN"]["error"])
        combined = datatypes.convert_all("03013403", offset=1, ignore_first=True)
        self.assertEqual(2, combined["offset"])
        combined_values = {row["type"]: row for row in combined["results"]}
        self.assertEqual("3", combined_values["UCH"]["display"])
        disabled = datatypes.convert_all("03013403", ignore_first="0")
        self.assertEqual(0, disabled["offset"])
        self.assertFalse(disabled["ignore_first"])

    def test_global_variable_lengths_and_bcd_star(self):
        hex_example = "0a48616c6c6f2c20447521"
        fixed = datatypes.convert_all(hex_example, length=10)
        self.assertEqual("10", fixed["length"])
        fixed_hex = next(row for row in fixed["results"] if row["catalog_type"] == "HEX")
        self.assertEqual("HEX:10", fixed_hex["type"])
        self.assertEqual(10, fixed_hex["size"])
        self.assertEqual("48 61 6c 6c 6f 2c 20 44 75 21", fixed_hex["display"])
        remaining = datatypes.convert_all(hex_example, length="*", ignore_first=True)
        remaining_hex = next(row for row in remaining["results"] if row["catalog_type"] == "HEX")
        self.assertEqual("HEX:*", remaining_hex["type"])
        self.assertEqual(9, remaining_hex["size"])
        self.assertEqual("61 6c 6c 6f 2c 20 44 75 21", remaining_hex["display"])
        bcd = datatypes.convert_all("03263403", length="*")
        bcd_row = next(row for row in bcd["results"] if row["catalog_type"] == "BCD")
        self.assertEqual("BCD:*", bcd_row["type"])
        self.assertEqual(3, bcd_row["size"])
        self.assertEqual("33426", bcd_row["display"])
        shifted = datatypes.convert_all("03013403", length="*", ignore_first=True)
        shifted_bcd = next(row for row in shifted["results"] if row["catalog_type"] == "BCD")
        self.assertEqual(1, shifted["offset"])
        self.assertEqual(2, shifted_bcd["size"])
        self.assertEqual("334", shifted_bcd["display"])
        official = datatypes.convert_all("022601", length=2)
        official_bcd = next(row for row in official["results"] if row["catalog_type"] == "BCD")
        self.assertEqual("126", official_bcd["display"])

    def test_bad_hex_nn_lengths_offsets_and_types(self):
        bad_inputs = ["", "0", "zz", "04013403", "0201", "0200", "0x0"]
        for text in bad_inputs:
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    datatypes.parse_hex_input(text, "auto")
        self.assertEqual(bytes.fromhex("03013403"), datatypes.parse_hex_input("03 01 34 03", "payload")[0])
        with self.assertRaises(ValueError):
            datatypes.convert_all("03013403", offset=4)
        with self.assertRaises(ValueError):
            datatypes.convert_all("03013403", offset=-1)
        with self.assertRaises(ValueError):
            datatypes.convert_all("03013403", offset=-1, ignore_first=True)
        with self.assertRaises(ValueError):
            datatypes.convert_all("03013403", offset=3, ignore_first=True)
        with self.assertRaises(ValueError):
            datatypes.convert_all("03013403", ignore_first="invalid")
        for length in ("0", "32", "abc"):
            with self.subTest(length=length):
                with self.assertRaises(ValueError):
                    datatypes.convert_all("03013403", length=length)
        with self.assertRaises(ValueError):
            datatypes.decode_type("NO_SUCH_TYPE", b"\x00")
        with self.assertRaises(ValueError):
            datatypes.decode_type("BI0:8", b"\x00")
        short = official("UIN", "0134")
        self.assertTrue(short["error"])

    def test_every_catalog_example_is_present_and_decodes(self):
        rows = datatypes.catalog()
        self.assertGreaterEqual(len(rows), 80)
        self.assertEqual(len(rows), len({row["type"] for row in rows}))
        for row in rows:
            with self.subTest(identifier=row["type"]):
                example = row["example"]
                self.assertIsNotNone(example)
                self.assertEqual("", example["error"])
                converted = datatypes.convert_all(example["hex"])
                target = next(item for item in converted["results"] if item["type"] == row["type"])
                self.assertEqual("", target["error"])
                self.assertEqual(example["expected"], target["display"])


class CsvRegistryTests(unittest.TestCase):
    def test_numeric_types_without_raw_columns_use_positional_decoding(self):
        content = (
            "r,circuit,name,,,,,2699,Value,,UIR,,,\n"
            "r,circuit,name,,,,,2700,Value,,SIR,,,\n"
        )
        with tempfile.TemporaryDirectory() as tempdir:
            path = os.path.join(tempdir, "config.csv")
            with open(path, "w", encoding="utf-8") as stream:
                stream.write(content)
            formats, fields = {}, {}
            with mock.patch.object(config, "CFG_CSV", path):
                self.assertTrue(csvconfig.load_cfg_formats(
                    templates={}, formats=formats, field_map=fields,
                    names={}, lines={}, kinds={}))
        self.assertEqual("dec", fields["2699"][0]["col"])
        self.assertEqual("dec", fields["2700"][0]["col"])
        self.assertEqual(13315, decode_telegram("023403", fields["2699"])[0]["value"])
        self.assertEqual(-90, decode_telegram("02ffa6", fields["2700"])[0]["value"])
        self.assertEqual("dec", formats["2699"]["col"])


class ConversionEndpointTests(unittest.TestCase):
    def test_endpoints_never_refresh_preferences_or_touch_database(self):
        with mock.patch.object(views.decodeprefs, "refresh", side_effect=AssertionError("database access")):
            catalog = json.loads(views.dispatch({"view": "datatypes"}))
            self.assertTrue(catalog["types"])
            converted = json.loads(views.dispatch({
                "view": "convert", "hex": "03013403", "mode": "auto", "offset": "1"}))
            self.assertEqual(3, converted["nn"])
            values = {row["type"]: row for row in converted["results"]}
            self.assertEqual("52", values["UCH"]["display"])
            self.assertEqual("820", values["UIN"]["display"])
            ignored = json.loads(views.dispatch({
                "view": "convert", "hex": "03013403", "offset": "0", "ignore_first": "1"}))
            self.assertEqual(1, ignored["offset"])
            self.assertTrue(ignored["ignore_first"])
            ignored_values = {row["type"]: row for row in ignored["results"]}
            self.assertEqual("52", ignored_values["UCH"]["display"])
            self.assertEqual("820", ignored_values["UIN"]["display"])
            disabled = json.loads(views.dispatch({
                "view": "convert", "hex": "03013403", "ignore_first": "0"}))
            self.assertEqual(0, disabled["offset"])
            self.assertFalse(disabled["ignore_first"])
            sized = json.loads(views.dispatch({
                "view": "convert", "hex": "03013403", "ignore_first": "1", "length": "*"}))
            self.assertEqual("*", sized["length"])
            sized_bcd = next(row for row in sized["results"] if row["catalog_type"] == "BCD")
            self.assertEqual("BCD:*", sized_bcd["type"])
            self.assertEqual("334", sized_bcd["display"])
            error = json.loads(views.dispatch({"view": "convert", "hex": "xyz"}))
            self.assertIn("error", error)


if __name__ == "__main__":
    unittest.main()
