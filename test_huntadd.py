# -*- coding: utf-8 -*-
"""Synthetic tests for adding one register to Hunt from every viewer view.

API tests always use a temporary SQLite database. They never contact ebusd or
open the real measurement database. Source tests inspect viewer files and use
fake charts for behavioral checks, without a browser or ebusd.
"""

import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from unittest import mock

from ebusd_lib import dbstore, views


BASE = os.path.dirname(os.path.abspath(__file__))


class HuntAddApiTests(unittest.TestCase):

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.db_path = os.path.join(self.tempdir.name, "hunt_add_test.sqlite")
        for target in (dbstore, views):
            patcher = mock.patch.object(target, "DB", self.db_path)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(views, "log", lambda *_args: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        con = sqlite3.connect(self.db_path)
        try:
            con.execute("CREATE TABLE mesures (register TEXT,timestamp TEXT,reply TEXT,erreur TEXT)")
            con.executemany(
                "INSERT INTO mesures VALUES (?,?,?,?)",
                [("ab", "2026-01-01 00:00:00", "020100", ""),
                 ("0007", "2026-01-01 00:00:01", "0100", "")])
            con.commit()
        finally:
            con.close()

    def dispatch(self, view, reg=None):
        query = {"view": view}
        if reg is not None:
            query["reg"] = reg
        return json.loads(views.dispatch(query))

    def measurement_rows(self):
        con = sqlite3.connect(self.db_path)
        try:
            return con.execute("SELECT rowid,* FROM mesures ORDER BY rowid").fetchall()
        finally:
            con.close()

    def test_add_is_canonical_sorted_and_idempotent(self):
        self.assertEqual(self.dispatch("hunt_add", "AB"), ["ab"])
        self.assertEqual(self.dispatch("hunt_add", "ab"), ["ab"])
        self.assertEqual(self.dispatch("hunt_add", "0007"), ["0007", "ab"])
        self.assertEqual(self.dispatch("hunt_list"), ["0007", "ab"])
        con = sqlite3.connect(self.db_path)
        try:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM hunt").fetchone()[0], 2)
        finally:
            con.close()

    def test_invalid_register_never_reaches_the_hunt_table(self):
        for reg in ("", "000", "00000", "xyz", "ab'; DROP TABLE mesures;--"):
            with self.subTest(reg=reg):
                self.assertEqual(self.dispatch("hunt_add", reg), [])
        self.assertEqual(self.dispatch("hunt_list"), [])
        self.assertEqual(len(self.measurement_rows()), 2)

    def test_add_changes_only_hunt_not_measurements(self):
        before = self.measurement_rows()
        self.dispatch("hunt_add", "ab")
        self.dispatch("hunt_add", "0007")
        self.assertEqual(self.measurement_rows(), before)


class HuntAddSourceTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(BASE, "viewer", "index.html"), encoding="utf-8") as f:
            cls.html = f.read()
        with open(os.path.join(BASE, "viewer", "hunt_advanced.js"), encoding="utf-8") as f:
            cls.advanced = f.read()

    def test_single_register_action_is_present_in_every_register_view(self):
        markers = (
            "s.csv_never_read.map(reg =>",                       # Stats
            "m.sub ? '' : huntAddButton(m.register",            # Measurements
            "r.sub ? '' : huntAddButton(r.register",            # Registers
            "huntAddButton(pollReg, 'Hunt', 'status')",         # Live
            "huntAddButton(m.register, 'Hunt', 'vsStatus')",    # Value search
            "huntAddButton(reg, 'Add to Hunt', 'status')",      # Detail
        )
        for marker in markers:
            with self.subTest(marker=marker):
                self.assertIn(marker, self.html)
        self.assertIn("huntAddButton(c.register, 'Hunt', 'haMessage')", self.advanced)
        self.assertIn("huntAddButton(row.register, 'Hunt', 'haMessage')", self.advanced)

    def test_views_share_pending_state_and_server_confirmed_update(self):
        for marker in (
                "const huntAddPending = new Set()",
                "function huntSyncAddButtons()",
                "const server = await api({ view: 'hunt_add', reg: id })",
                "huntSave(); huntGraphSave(); huntSelectionStatus(); huntRenderChips()",
                "huntAddPending.delete(id)"):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.html)
        self.assertNotIn('data-vs-action="hunt"', self.html)
        self.assertIn("return huntAddFromView(reg, null, null, 'haMessage')", self.advanced)

    def test_hunt_table_and_chip_list_are_scrollable(self):
        markers = (
            "#tblWrap { flex: 1 1 auto; min-height: 0; overflow: auto; scrollbar-gutter: stable; }",
            "#huntBox { min-height: 0; overflow: auto; }",
            "#huntChips { display: block; max-height: 132px; overflow-y: auto;",
            "#huntChips:empty { display: none; }",
            '<div id="huntChips" title="Scroll to see all hunted registers"></div>',
        )
        for marker in markers:
            with self.subTest(marker=marker):
                self.assertIn(marker, self.html)
        self.assertNotIn('<span id="huntChips"></span><br>', self.html)

    def test_hunt_charts_keep_and_use_enum_maps(self):
        markers = (
            "col: prev.col || '', enum: prev.enum || null",
            "info.enum = null;",
            "if (col === 'dec' && res && res.enum) info.enum = res.enum;",
            "function huntSharedEnum(regs)",
            "const emap = huntSharedEnum(g.regs);",
            "label: ctx => ttLabel(ctx, testDivisor(ctx.dataset.reg) === 1 ? (huntInfo[ctx.dataset.reg] || {}).enum : null)",
            "y: yOpts(g.regs.flatMap(r => huntData[r] || []), emap)",
        )
        for marker in markers:
            with self.subTest(marker=marker):
                self.assertIn(marker, self.html)
        self.assertEqual(self.html.count("enum: prev.enum || null"), 2)

    def test_enum_y_axis_uses_only_present_values(self):
        markers = (
            "const values = [...new Set(data.map(p => Number(p.y)).filter(v => isFinite(v)))]",
            ".sort((a, b) => a - b);",
            "ticks.autoSkip = false;",
            "afterBuildTicks: axis => {",
            "axis.ticks = values.map(value => ({ value }));",
            "ticks.callback = v => (emap[String(v)] !== undefined ? emap[String(v)] : v);",
        )
        for marker in markers:
            with self.subTest(marker=marker):
                self.assertIn(marker, self.html)
        self.assertNotIn("ticks.stepSize = 1;", self.html)

    def test_hunt_test_divisor_is_visible_and_not_cumulative(self):
        markers = (
            "const test = testDivisor(reg);",
            "const key = JSON.stringify([unit, col, scale.key, test]);",
            "(g.test !== 1 ? ' · test /' + g.test : '')",
            "testDivisorControl(reg, true)",
            'title="remove from the hunt list">✕</a>${testDivisorControl(r, true)}</span>',
            ".chip { display: inline-flex; align-items: center;",
            ".chip .testDivControl { margin-left: 5px; }",
            ".chip .testDivControl input { width: 52px; }",
            "huntRenderChips(); // keep the visible chip divisors synchronized with the table",
            "y = divideTestValue(y, reg);",
            "test_div: testDivisorParam(reg)",
        )
        for marker in markers:
            with self.subTest(marker=marker):
                self.assertIn(marker, self.html)

    def test_hunt_chart_time_sync_covers_every_navigation(self):
        markers = (
            'id="huntSyncGraphs" onchange="huntTimeSyncToggle(this.checked)"',
            "let huntTimeSyncEnabled = localStorage.getItem('huntTimeSync') !== '0'",
            "attachTimeZoom(ch, 'hunt')",
            "function huntChartApplyTimeSync()",
            "if (!huntTimeSyncIsEnabled() || !huntCharts.length) return;",
            "const range = huntTimeSyncRange || huntFullTimeRange()",
            "function huntTimeSyncIsEnabled()",
            "function applyTimeChartRange(c, range)",
            "const targets = huntCharts.includes(c) ? huntCharts : [c, ...huntCharts];",
            "for (const target of targets) setTimeChartRange(target, range)",
            "c.canvas.closest('#huntCharts')",
            "applyTimeChartRange(c, { min: t - ns * r, max: t + ns * (1 - r) })",
            "applyTimeChartRange(c, { min: drag.min - dt, max: drag.max - dt })",
            "huntTimeSyncRange = null;\n    huntChartApplyTimeSync()",
        )
        for marker in markers:
            with self.subTest(marker=marker):
                self.assertIn(marker, self.html)

    def test_hunt_chart_areas_align_numeric_and_enum_y_axes(self):
        markers = (
            "let huntYAxisWidth = 0;",
            "y.afterFit = huntYAxisFit;",
            "function huntYAxisFit(scale)",
            "if (huntYAxisWidth > 0) scale.width = huntYAxisWidth;",
            "function huntAlignChartAreas()",
            "huntYAxisWidth = 0;\n  for (const c of huntCharts) c.update('none');",
            "huntYAxisWidth = width;",
            "huntAlignChartAreas();   // visual alignment also applies when sync is disabled",
        )
        for marker in markers:
            with self.subTest(marker=marker):
                self.assertIn(marker, self.html)
        self.assertEqual(self.html.count("y.afterFit = huntYAxisFit;"), 1)

    def test_hunt_time_sync_behavior_with_fake_charts(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js is not available for the behavioral viewer test")
        result = subprocess.run(
            [node, os.path.join(BASE, "test_hunt_time_sync.js")],
            capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class ReleaseNotesSourceTests(unittest.TestCase):

    def test_published_111_starts_with_tools_and_new_work_is_unreleased(self):
        with open(os.path.join(BASE, "CHANGELOG.md"), encoding="utf-8") as f:
            text = f.read()
        heading = "## v1.1 (2026-12-24)"
        self.assertIn("## Unreleased", text.split(heading, 1)[0])
        published = text.split(heading, 1)[1].lstrip()
        self.assertTrue(published.startswith(
            "- Added **🧰 Outils**, a read-only builtin data-type converter. It accepts complete"))
        self.assertNotIn("Hunt **Sync graphes** is now enabled by default", published)


if __name__ == "__main__":
    unittest.main()
