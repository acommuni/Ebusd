# Ebusd: eBUS Register Audit (Chaffoteaux Serelia Green boiler)

Tools to discover the eBUS registers of a boiler through [ebusd](https://github.com/john30/ebusd),
massive multi-format dumping to SQLite/CSV, and a local web viewer for analysis: how many measurements exist, how they spread over time, which
registers are dead or undocumented, and which CSV definitions were never
confirmed by a single read on this boiler.

## In short: two tools

| | **The dump** (`dump_registres.py`, scripts `dump_*.bat`/`.sh`) | **The viewer** (`viewer.py`, `viewer.bat`) |
|---|---|---|
| Purpose | Read registers on the bus through ebusd and store everything | Explore, validate and interrogate, in the browser |
| Main functions | Full audit of the address ranges; restricted modes (CSV only, explicit list, registers in error, live registers, **hunt list**); every answer decoded in generic formats (UCH, BCD, UIN LE/BE, SIN LE, /10 variants) and stored in SQLite + CSV logs; dead-register detection, error tracking, cycle/time summaries; launch/cycle history linked to new measurements | Six views (Measurements, Registers, 🎯 Hunt, 📊 Stats, 📚 Dumps, 🧰 Outils) with column filters, sort, pagination; per-register detail (CSV definitions, decoded fields, history, reply conversion in Outils); main chart + live poll of one register; **Hunt mode**: grouped charts by unit/scale, poll with max duration, list stored in SQLite, dumpable from the command line; direct ebusd queries (probe, read) recorded in the history |
| Typical use | `dump_registres.bat` for hours in the background, `dump_alive.bat` to skip dead addresses, `dump_hunt.bat` to watch a specific list | `viewer.bat` then http://localhost:8787: filter what the dump collected, validate registers during real events (heating cycle, DHW draw), document them in the CSV |
| Writes | SQLite database + `logs/dump_*.csv` | SQLite database (hunt list, advanced-hunt sessions/candidates, probed/queried measurements, confirmed historical recalculation and confirmed dumps) + recalculation backups in `data/backup/` and dump logs in `logs/` |

Both share the same configuration (`ebusd.conf.yaml`), the same SQLite
database and the same decoding rules (the ebusd CSV definitions), so a
register dumped by night is analyzed the next morning with the exact same
interpretations.

## Overview

```
ebusd (IP:port) ──► dump_registres.bat (Python) ──► data\dump_registres.sqlite + logs\dump_*.csv
                                              │
                                              ▼
                    viewer.py (HTTP localhost) ──► browser: filters, charts, live mode
```

## Background

**eBUS** is the 2-wire serial protocol used by many heating appliances
(Vaillant, Ariston/Chaffoteaux, ...) to link the boiler to thermostats and zone/solar
controllers: 9600 baud, master/slave, register-oriented reads.

This project targets a **Chaffoteaux Serelia Green** gas boiler. Its register
map is only partly documented, so the goal is to *audit* the bus: read
every address, decode each answer in every plausible format, and store
all decodings in SQLite so the correct interpretation can be decided
later, once enough values are collected.

[ebusd](https://github.com/john30/ebusd) is the daemon that physically
speaks eBUS through the serial adapter (here a Home Assistant add-on,
see Prerequisites). This project never touches the bus directly: it is a
pure TCP client of ebusd (default port 8888).

Vocabulary used throughout this README:

- **register**: a 2 or 4 hex-digit address readable on the bus (e.g. `6847`
  the flame power, `7647` the outside temperature, `00` a short timer ID).
  Short IDs are never zero-padded: `00` and `0000` are different commands;
- **csv_id**: the human name of a register, given by the ebusd CSV
  definitions (`mira_master_20260307/mira_c_green_custom.csv`, derived
  from Yard's Mira C Green work and adapted to the Serelia Green). A
  register without csv_id is an address discovered by the audit that has
  no definition yet;
- **audit ranges**: address ranges swept entirely by the full dump to
  discover unknown registers (configured in `ebusd.conf.yaml`);
- **dead**: a register that answers on the bus but never carries data
  (empty "0100" replies): likely unimplemented on this boiler;
- **hunt**: the working list of registers currently under validation
  (see the Hunt view and `dump_hunt`).

## Quick start

```sh
cp ebusd.conf.example.yaml ebusd.conf.yaml   # then set your ebusd IP/port
dump_registres.bat                           # full audit, 90 min by default
viewer.bat                                    # open http://localhost:8787
```

## Contents

| File | Purpose |
|---|---|
| `ebusd.conf.yaml` | **Central configuration**: ebusd IP/port, viewer port, audit ranges, CSV paths, dump options (ignored by git: contains the local IP) |
| `ebusd.conf.example.yaml` | Configuration template to copy as `ebusd.conf.yaml` (masked IP, safe to commit). If no `ebusd.conf.yaml` exists, the dump and the viewer offer at startup to create it interactively from this template: the ebusd IP must be entered (mandatory), the port defaults to 8888 |
| `mira_master_20260307/` | ebusd CSV definitions: `mira_c_green_custom.csv` (registers) + `_templates.csv` (onoff, boiler_status... templates) |
| `data/` | SQLite database (`dump_registres.sqlite`), live-register lists (`sweep*.csv`), CSV dumps and recalculation backups (`backup/`) |
| `logs/` | Timestamped dumps (`dump_registres_*.csv`, `dump_erreurs_*.csv`), advanced-hunt dump logs (`hunt_dump_*.log`) and viewer log (`viewer.log`) |
| `tools/sqlite3.exe` | SQLite binary for the dump (the Python viewer uses the stdlib module) |
| `archive/powershell/` | Archived legacy PowerShell scripts (`viewer.ps1`, `sweep*.ps1`...) |
| `correlate_unknowns.py` | Correlation analysis of unknown registers |
| `reimport_sessions.py` / `reimport_sessions.bat` | Read-only-by-default reconstruction of historical dump sessions/cycles from existing CSV logs, linking existing SQLite measurements by date/register/reply without inserting rows |

## Scripts

Every script exists as a Windows `.bat` and a Linux `.sh` (same behavior, same
arguments). The `.sh` files need `chmod +x *.sh` once (or run them with
`sh <script>.sh`). All of them require Python 3.

### Dump scripts (all wrap `dump_registres.py`)

| Script | Registers dumped |
|---|---|
| `dump_registres` | **Full dump**: sweep lists (`data/sweep*.csv`) + config CSV registers + the whole audit ranges |
| `dump_alive` | Full dump **minus unimplemented registers** (`--exclude-dead`): skips registers that never answered a real value and received at least `dump.dead_count` "0100" (empty) answers. Registers never measured are kept |
| `dump_csv` | Only the registers defined in the config CSV (`--csv-only`) |
| `dump_list` | Only the explicit list from `ebusd.conf.yaml` (`dump: registers:`, `--list`) |
| `dump_hunt` | Only the **hunt list** stored in the database (`hunt` table, `--hunt`): the registers tracked in the viewer's Hunt view |
| `dump_errors` | Only the registers that went in error (`dump_erreurs_*.csv`, `--errors-only`) |
| `dump_live` | Intersection of the audit ranges with registers that already answered in the database (`--live-only`, no dead address) |
| `dump_least` | Full dump, **least-read first** (`--least-first`): each cycle dumps only the registers whose attempt count is the smallest in the database (all the never-read ones first, then all the 1-attempt ones, ...; register order kept within each group). The level is recomputed at each cycle, so never/rarely tried registers are covered first |
| `clean_errors` | Lists the **communication errors** stored in the database (`erreur` non-empty or `reply` starting with `ERR`, e.g. `ERR: no signal`): counts by message and by register, optional period filter (`--from`/`--to`). `--clean` deletes them after writing a CSV backup in `logs/` (confirmation asked, `--yes` skips it, `--dry-run` only shows) |
| `make_package` | Builds a **self-contained zip** (`dist/ebusd-audit_vX.Y_YYYYMMDD.zip`): code, wrappers, viewer + assets, the ebusd CSV definitions, README + CHANGELOG and the example config. Personal data (`ebusd.conf.yaml`, `data/`, `logs/`, archives, temp files, caches) is never included. The version comes from `ebusd_lib/version.py` (single source of truth: `APP_NAME`, `VERSION`, `RELEASE_DATE`); update it when releasing, then add the entry to `CHANGELOG.md` |

Common usage pattern (all dump scripts):

```
dump_registres.bat                  # default period: 90 min
dump_registres.bat 240              # custom duration in minutes
dump_registres.bat 240 --exclude-errors
dump_errors.bat [minutes] [hours]   # error window: 24 h by default
dump_alive.sh 240                   # Linux equivalent
```

While running, the console shows the dump speed (`reg/s`), a time estimate at
the start of each cycle and range section (initial speed `dump.speed`, then the
measured average), and the estimated **cycle time remaining** every 100
registers. A **time summary per stage** is printed at the end (list build,
SQLite setup, connection, eBUS wait, CSV/SQLite flush, per-range breakdown).

Each connected dump launch creates a `dump_sessions` row whose ID is its launch
timestamp (`YYYYMMDD-HHMMSS-microseconds`). Its type is `full`, `csv`, `alive`,
`hunt`, `errors`, `list` or `least`; combined flags and duration remain in
`options`. Every cycle creates a linked `dump_cycles` row with its own start/end,
status and planned/read/error counts. Successful and error measurements inserted
by the script reference both the session and cycle. Existing measurements and
untracked Live/raw-hex reads keep these links NULL. Recorded viewer actions also
create sessions: a direct Query is `get`, and each Hunt round is `hunt_poll` or
`hunt_once` (details below).

A clean Ctrl+C already closes the session as `stopped`. If the script is killed,
crashes or the viewer restarts before cleanup, opening Dumps or Compare dumps,
or refreshing advanced-hunt runs, reconciles inactive `running` rows. The default timeout is **3 hours without
activity**, where activity is the latest session/cycle timestamp or linked
measurement. The session and any running cycle become `stopped`, with `ended` set
to last activity plus the timeout; measurements are not changed. Set
`dump.session_timeout_hours` in `ebusd.conf.yaml` to adjust the delay, or to `0`
to disable automation. Explicit stops and observed process exits also close any
orphaned running cycle and the linked advanced-hunt run immediately. After an
abnormal exit, the Hunt run keeps its error code while a still-running dump
session/cycle becomes `stopped`; a normal process exit uses `done`.

### Reimport existing CSV logs

`reimport_sessions.py` reconstructs historical sessions and cycles from the existing
`logs/dump_registres_*.csv` and `logs/dump_erreurs_*.csv` pairs, then links the
matching rows already present in `mesures`. It **never inserts measurements**, never
contacts ebusd and does not launch a dump. Successful rows are matched only by
**timestamp + register + reply**; decoded columns and `erreur` are not part of the
key. Error rows use timestamp + register + error text because their CSV has no reply.
A new cycle is detected when the register
number decreases **and that exact register already occurred in the same success CSV**;
the second condition avoids confusing an audit-range transition with a new cycle.
Errors are attached by timestamp and register membership. Ambiguous errors, missing
SQLite rows and rows already linked to another session block the import by default.

The default is a read-only dry-run. Review one file first, then apply it explicitly:

```sh
python reimport_sessions.py --only 20261222-162656 --report reimport-report.json
python reimport_sessions.py --apply --only 20261222-162656 --report reimport-report.json
```

On Windows, `reimport_sessions.bat` forwards all arguments unchanged and also
defaults to the read-only dry-run:

```bat
reimport_sessions.bat --only 20261222-162656 --report reimport-report.json
reimport_sessions.bat --apply --only 20261222-162656 --report reimport-report.json
```

Omit `--only` to process every pair, but only after reviewing the global dry-run
report. `--apply` creates a timestamped SQLite backup in `data/backup/` before any
change and imports each ready session in its own transaction. Reconstructed sessions
have type `reimport`, source `script`, deterministic IDs ending in `-000000`, and an
options marker `reimport:<CSV filename>` that makes reruns idempotent. Their `done`
status describes the reconstruction, not proof that the original dump stopped cleanly;
the original dump options are not recoverable from CSV. Stop active dumps first:
tracked `running` sessions are refused unless `--allow-running` is explicitly supplied,
and older untracked dumps cannot be detected.

Optional overrides are `--allow-missing` (import only the rows that have a SQLite
match), `--allow-ambiguous` (leave ambiguous errors unlinked), `--db`, `--logs`,
`--backup-dir` and `--report`. Overrides should be used only after inspecting the
report: they can produce a partial reconstruction. Tests use synthetic CSV/SQLite
files only: `python test_reimport_sessions.py`.

### Other scripts

| Script | Purpose |
|---|---|
| `viewer.bat` / `viewer.sh` | Starts `viewer.py`: local HTTP viewer (Python 3 stdlib, no dependency), opens `http://localhost:8787/` |
| `test_decode.bat` / `test_decode.sh` | Decoding test suite (66 official ebusd and project vectors, 0 failure expected) |
| `python test_datatypes.py` | Official john30 builtin vectors, replacements, offsets, catalog examples and conversion endpoints without DB/bus access |
| `test_huntadv.bat` / `test_huntadv.sh` | Advanced-hunt synthetic tests on a temporary SQLite database; no bus or real measurement database access |
| `python test_dumpsessions.py` | Dump/unit-session migration, totals, measurement links, API lifecycle, inactivity timeout and type tests on temporary SQLite databases with mocked bus reads only |
| `test_dumpcompare.bat` / `test_dumpcompare.sh` | Cycle-granularity, all-dump-type comparison tests on synthetic temporary SQLite databases: same-session cycles, legacy fallback, stable/changed/missing/multiple/text values, filters, pagination and read-only enforcement |
| `test_huntadd.bat` / `test_huntadd.sh` | Single-register Hunt-add API tests on temporary SQLite and source checks for every viewer action; no bus or real data access |
| `test_viewer_compat.bat` / `test_viewer_compat.sh` | Short-ID, textual-field, temporary-divisor and viewer API tests on temporary CSV/SQLite files with mocked sockets; pure conversion divisor tests use synthetic replies only, with no bus or real data access |

## Command-line parameters (`dump_registres.py`)

The `.bat`/`.sh` wrappers pass their extra arguments through (first argument =
duration). Full list:

| Parameter | Effect |
|---|---|
| `--minutes N` | Total dump duration in minutes (default 90) |
| `--exclude-errors` | Skip registers in error for the next cycles (from previous `dump_erreurs_*.csv`) |
| `--exclude-dead` | Skip unimplemented registers: never answered a real value AND at least `dump.dead_count` "0100" answers. Needs a previous dump in the database |
| `--csv-only` | Read only the registers defined in the config CSV |
| `--list` | Read only the registers from the `dump: registers:` section of `ebusd.conf.yaml` |
| `--hunt` | Read only the working list stored in the database `hunt` table |
| `--errors-only` | Read only the registers that went in error in `dump_erreurs_*.csv` |
| `--errors-window H` | Window in hours of `dump_erreurs` files considered by `--errors-only` (default 24) |
| `--live-only` | Intersection of the audit ranges with registers that already answered (DISTINCT register in the database: no dead address) |
| `--least-first` | One attempt level per cycle: dump only the registers whose attempt count is the smallest of the list (all the 0s, then all the 1s, ...; register order kept within each group). Recomputed at each cycle from the database counts. Combines with the other list modes (`--csv-only --least-first`, `--exclude-dead --least-first`, ...) |

Examples:

```
python dump_registres.py --minutes 240 --exclude-errors
python dump_registres.py --csv-only --minutes 30
python dump_registres.py --errors-only --errors-window 48
python dump_registres.py --exclude-dead --exclude-errors
python dump_registres.py --least-first --minutes 180
```

## Configuration (`ebusd.conf.yaml`)

```yaml
ebusd:            # ebusd gateway (Home Assistant address / ebusd host)
  ip: 192.168.x.x # your local IP (real value lives in ebusd.conf.yaml, ignored by git)
  port: 8888
viewer:
  port: 8787      # first free port between 8787 and 8791 is used
csv:              # register and template definitions
  file: mira_master_20260307\mira_c_green_custom.csv
  templates: mira_master_20260307\_templates.csv
audit:            # hex ranges swept entirely by the dump
  ranges: 0000-0fff, 4000-4fff, 5000-5fff, 6000-6fff, 7000-7fff
dump:
  registers: 6847, 7647, 0120   # explicit list read by dump_list (--list)
  speed: 4.2                    # initial reg/s used for the time estimates
  dead_count: 10                # never a value + N x "0100" => unimplemented
```

## Usage

### 1. Dump the registers

See the **Scripts** section above. Each cycle (~12-15 min for ~5000 registers,
a few seconds in `--csv-only` over ~80 registers) writes to SQLite (batches of
100) and to `logs\dump_registres_YYYY-MM-DD-HHMMSS.csv`
(+ `dump_erreurs_*.csv` for failures).

### 2. Start the viewer

```
viewer.bat    # requires Python 3 (https://www.python.org/, check "Add to PATH")
```

Then open `http://localhost:8787/` (opened automatically). Ctrl+C to stop.

Optional, verify the decoding:

```
test_decode.bat          # 66 official ebusd + project tests, 0 failure expected
python test_datatypes.py # official builtin vectors, examples and pure conversion API
test_viewer_compat.bat   # IDs, timers, detail conversions and live API, synthetic only
```

### 3. Explore

The browser screen is split into four areas:

| Area | Content |
|---|---|
| **Top blue bar** | Filters common to all views, format selector, view buttons, pagination, plot/live controls (detailed below) |
| **Left table** | The active view's table: Measurements (raw history), Registers (one row per register, sub-counters gray and indented), Hunt (the registers of the hunt list), Stats (summary cards), or Dumps (launch sessions) |
| **Bottom-left (Hunt view)** | The hunt charts: one chart per group of registers sharing the same unit and value scale |
| **Right pane** | The main chart (plotted selection or clicked register), the 🔴 Live banner when polling, the detail panel of the clicked register (CSV definitions, decoded fields and history), or the selected dump's cycles. 🧰 Outils replaces the whole workspace with the conversion table |

**Measurements**: one row per register read, paginated (1000/page). Filters:
registers (`6847`, `4b*`, `6847,42d9`), csv_id, date range (empty end = always
the latest), value ± tolerance, empty/non-empty column, display format. The ▾
button opens a multi-value picker with an Excel-like search box. Sort by
clicking a header (▲/▼); the default is timestamp descending. The **session /
cycle** column shows the full dump session ID and cycle number for linked
measurements, including reimported history, and has its own filter. Legacy or
untracked measurements leave it blank. The first **🎯** column adds only the
row's register to the Hunt list; sub-rows do not duplicate the action.

**Registers**: one row per register: measurement count, status
(moving / invariant / recovered / **dead** / **possibly_dead** / **no value**),
last raw **and** decoded value (CSV formats + template labels), unit, format,
date. The `csv_id` comes from the stored measurements, with a read-only fallback
to the active CSV configuration when it is empty or `NULL` (for example `0011`
shows `dhw.dhw_withdrawal`); a non-empty historical name remains authoritative.
`dead` = never answered a real value and got at least `dead_count`
empty ("0100") answers: likely unimplemented register. Sub-counters (fields of a
multi-value telegram, shown with " · " in csv_id) appear gray/italic and
indented under their parent when "Sub" is checked; the parent register stays bold.
Outside Hunt, the first **🎯** column adds one register; inside Hunt, the same
column removes it. The **📄 Export vivants** button downloads the live registers currently shown
(at least one real value reply), after the active server and column filters, as
a UTF-8 CSV with semicolon separators for Excel. Its columns are `registre`,
`id csv`, `derniere mesure`, `dernier reply`, `type si connu` and
`derniere valeur interpretee`. The date, raw reply and interpreted value come
from the same last valid measurement; later empty `0100` replies and errors do
not replace them. The type is empty when no CSV definition is known.

**Detail** (single click on a row): the register's view. **🎯 Add to Hunt** adds
this register without leaving the detail panel. All CSV definitions with
multi-field decoding of complex telegrams (e.g. `6475`), per-field values, units,
then the history with its own filters. A wrapped **Reply brute complète** block
above the history shows every byte of the latest displayed raw reply, even when
the wide multi-value history table needs horizontal scrolling. **🧰 Ouvrir ce reply
dans Outils** sends the latest raw reply to the central conversion table. The
**test / …** control in Detail, in each Hunt list chip and in each Hunt format cell
applies an additional, temporary divisor to numeric decoded values, including generic columns for unknown
registers such as `6013`. For example, `60` tests a further division by 60 after
the current CSV/generic decoding. Text, enum labels, units, `reply`, timestamps,
`nn` and `ign` are preserved. The setting lasts only for the current page, is sent
as request-scoped `test_div`, and never writes the CSV or SQLite; `/1` or a page
reload disables it. Detail filters and historical/main/Hunt series use the same
test value, while new Hunt live points are divided once in the browser. The
history completes missing generic conversions from each raw `reply` in read-only
mode, including `SIN BE` and `SIN BE/10`; empty `UIN3` columns are hidden in this view but retained
in the database and other views. The field and history tables have **📋 Copier les champs** /
**📋 Copier la page** buttons. They copy the visible rows as tab-separated values (TSV)
with headers, ready to paste into Excel, LibreOffice or Google Sheets; the history button
exports the current page, including sub-values. After editing the CSV configuration,
**🔄 Recalculate** reloads the CSV/templates and decodes the stored
`reply` values again, then refreshes the table and chart; it does not rewrite the
database. **📄 Voir la ligne CSV** displays the exact active source row loaded for
the register, even when it has no measurement; this is the row returned as
`csv_line` by the detail API. **💾 Recalculate & save** additionally updates the historical decoded
columns and `csv_id`/`enum` after confirmation. It writes a CSV backup of every
changed row in `data/backup/` first, updates rows by `rowid` in one transaction,
and preserves `register`, `timestamp`, `reply` and `erreur`. From any chart,
clicking a line/point opens this view for the matching register.

**Chart / Live**: double-click rows to select them, then "Plot selection".
🔴 Live polls a single register through ebusd, from 0.5 s to 60 s.
On every time chart (main chart, live, hunt groups): **mouse wheel zooms in/out
around the cursor**, **drag pans** the time window, **double-click resets** the
full range (hover the chart for the reminder tooltip). In Hunt, **Sync graphes**
gives every group the same time range: wheel, drag, +/− buttons and reset on one
chart apply to all. Enabling it uses the union of the automatic ranges. After a
manual zoom or pan, polling keeps that shared window; reset returns to the full
shared range. Every Hunt plot area also uses the widest natural Y-axis width in
the group, so numeric and enum scales start at the same horizontal pixel without
truncating labels. Sync is enabled by default when no preference has been saved;
an explicit opt-out and later changes are saved in the browser.

**🎯 Hunt**: the working list for register *validation*: the registers you want
to observe together during a specific event (heating cycle, DHW draw, night
setback...).

- **List**: enter 4-hex-digit IDs (comma or space separated) and "+ Add"; each
  register becomes a chip. The list is stored in the `hunt` table of the SQLite
  database (source of truth, merged with the browser cache at startup), so it
  survives a browser/port change and is included in project backups.
  The **🎯→ Hunt** toolbar button adds the whole list shown in the active
  view (Measurements page or filtered Registers view), no typing needed. For one
  register, use the row's **🎯** button in Measurements or Registers, **Add to
  Hunt** in Detail or Live, the never-read register buttons in Stats, or the Hunt
  buttons in value search, advanced-hunt candidates and dump comparison. All these
  actions share the same pending/deduplicated state and update SQLite before the
  browser cache; a register already present shows **✓** and cannot be added twice.
- **Ignorer le 1er octet**: for registers without a CSV definition, the global
  Hunt checkbox recalculates every generic conversion as if the first payload
  byte were `IGN:1`. For example, `03013403` then gives `UCH = 52` and
  `UIN_LE = 820`. Detail offers a per-register exception with **Auto** to follow
  the global setting again. A register with an active CSV definition always keeps
  that definition. The option applies to the main tables, Detail, Hunt charts and
  Live/Hunt reads; value search and dump comparisons remain unchanged. It is a
  display-only preference stored in `decode_preferences`: measurements and their
  stored decoded columns are never rewritten.
- **🔎 Search by value** finds stored numeric encodings and offers the same
  single-register Hunt action on every result, without changing the read-only search.
- **▶ Poll hunt**: reads every hunted register on the bus at the chosen interval
  (1 to 30 s) and records each answer in the history (same insertion as the
  dump). Every round is one `hunt_poll` session with one cycle; its successful
  measurements reference both IDs. A status badge shows `● hunting every N s`
  (green) or `○ stopped`.
  While polling, the left table auto-refreshes (throttled to one refresh per 2 s)
  in whatever view is active. ⏹ stops the poll.
- **Grouped charts, bottom-left**: hunted registers are split into several
  stacked charts by **unit** (°C, kW, %...) and **value scale** (states < 2,
  < 20, < 200, < 2000), so registers with wildly different ranges never share a
  y axis. Groups rebuild automatically when a register changes scale or test
  divisor, and active tests are labelled `test /…` in the chart title and legend. On an enum
  y axis, only values actually present in the data get a tick, labelled with the
  enum text or the raw number when unknown; all ticks are shown. A shared Hunt
  axis uses labels only when every grouped register has the same enum map.
  Clicking a line opens the register's detail view. "↻ Chart" reloads the history.
- **Scrollable Hunt list**: the left table and the register chips have bounded,
  vertically scrollable areas. Long lists no longer push the filter and polling
  controls out of view.
- **Filter all views**: when ON, every view (measurements, registers, charts) is
  restricted to the hunt list, e.g. to review only the hunted registers.
- **🗑 Clear list** empties the hunt list (confirmation asked), both in the
  database and locally.
- **dump_hunt** (`dump_hunt.bat` / `.sh`, i.e. `--hunt`) dumps exactly this list
  from the command line, with the same cycle/decoding pipeline as the other
  dump scripts: useful to hunt unattended (e.g. `dump_hunt.bat 240` for the
  whole night) while the viewer stays open.
- **1×**: single immediate round on the whole hunt list (no periodic poll), recorded
  as one `hunt_once` session/cycle, with a progress bar showing the registers read
  in the current cycle. The progress bar is also displayed during a normal poll.

**🧪 Advanced event hunt** (button at the bottom of the Hunt bar): connects
real-world actions to the recorded history. Create a session, then:

1. **Add timestamped events**: open tap, open second tap, close tap, heating
   on/off, temperature setpoint change, or note/other event. The structured type
   drives the correlation; the free description is kept as evidence for the user.
2. **Add manual observations**: value seen on the boiler display or Expert HD,
   with timestamp, label, unit, source and optional numeric tolerance. Text
   values such as `on` are matched against decoded enum labels.
3. **Start a dump** of the current Hunt list, the CSV registers, or the live
   registers within the audit ranges. Both browser and server require explicit
   confirmation: this reads the bus and inserts new measurements. Runs can be
   stopped from the same viewer instance; logs are written to
   `logs/hunt_dump_<id>_<timestamp>.log`. The run table shows the dump date and
   its source: script launches fill it automatically and link the `dump_sessions`
   ID. **+ Manual dump date** records an externally performed dump at a chosen
   date/time without starting a process.
4. **Analyze** existing measurements over all registers, the Hunt list or the
   CSV registers. Before/after windows and the observation window are adjustable.
   The scan covers the generic decoded columns, the positional `dec` value and
   named CSV subfields. It compares robust medians, rewards repeated events and
   opposite open/close directions, and checks numeric/enum observations. Known
   incompatible units reject a numeric coincidence. More than 300,000 usable
   rows in the window fails closed; shorten the session or windows instead of
   silently sampling the data.
5. **Inspect candidates**: each result identifies the candidate register/channel,
   a **potential measurement** inferred from manual observation labels and
   structured events, and its **CSV configuration**. Existing definitions show
   their exact source row and field block; supported generic decodings produce a copyable draft
   full row with its sample reply and payload evidence. Ambiguous, big-endian or
   insufficiently evidenced channels remain marked `manual` instead of receiving
   an invented configuration. Drafts are never written to the CSV automatically.
   Plot the channel with event/observation markers, read the evidence and
   equivalent decodings, add the register to Hunt, or mark the candidate
   confirmed/rejected. These statuses survive later analyses.
6. **Compare dumps**: select 2 to 8 cycles. Running and incomplete cycles are
   flagged with their reason but remain selectable; comparing a running cycle can
   produce changing results. The **Mode** selector also offers explicit pairwise
   relations: build 1 to 32 checks such as `A = B` and `A <> C` from the selected
   cycles. Relations mode always compares the last **raw reply** per register and
   shows **True**, **False** or **Undetermined** per relation, with both values.
   Replies compare as normalized text, and a missing side is undetermined rather
   than false. By default, only rows where every relation is true are displayed;
   clearing **Toutes les relations vraies** reveals failures and undetermined rows.
   This filter runs on the server before pagination and retains the unfiltered total.
   The decoding selector is hidden in this mode and restored for table
   mode, where generic, CSV and named-field decodings remain available. Every dump type is accepted
   (`full`, `csv`, `reimport`, viewer reads, etc.), and several cycles from the same
   session can be selected. The table adds one
   chronological column per selected cycle, like the Registers view. Cycle headers
   use two lines and bounded column widths; relation headers keep two lines per cycle
   with the operator between them. `Auto` keeps
   one preferred decoding per register; `All decodings` exposes every generic, main
   CSV and named-field channel, and `Raw reply` compares the telegram itself. Scope,
   register wildcards, variations-only filtering and pagination are available. Each
   cell shows the last value, its timestamp, read count and distinct-value count.
   The status distinguishes changed, stable, within-cycle variable, stable-but-partial
   and non-comparable rows; numeric rows also show the first-to-last delta. Missing
   readings are never treated as changes. When one value differs from a majority,
   the Variation column states the pattern explicitly, for example
   `2 valeurs identiques (1) · 1 différente (2, cycle 3)`. Other distributions show
   their `count × value` groups. These groups compare the last reading of each cycle;
   multiple readings inside one cycle remain flagged separately. The type selector
   filters sessions on the server before applying the 500-session limit, so older
   `full` dumps are not hidden by newer Hunt polls. Selections are preserved when
   changing type. Running, stopped, error, empty and partially read cycles show an
   incomplete warning with planned/read counts when available. Cycle warnings use
   the cycle's own status and counters: a running parent session does not mark
   earlier completed cycles incomplete, although the session itself remains
   incomplete. Legacy session-only API selections expand to all their cycles too. A session without cycle tracking
   counts as one virtual cycle; measurements that cannot be attributed to a cycle
   in a multi-cycle session are excluded with a warning. Older CSV logs must first
   be linked with `reimport_sessions.py`.

Dump comparison recalculates values from raw replies through a SQLite connection
in **read-only mode** and never contacts ebusd or changes measurement values.
Before those reads, the shared session service can reconcile inactive statuses in
`dump_sessions`, `dump_cycles` and linked `hunt_runs`; candidate tables are not
changed. It fails closed above 300,000 selected measurements;
reduce the scope or the number of cycles. Several decodings can represent the same
telegram, so a changed channel is a clue to validate, not automatic identification.

The analysis itself never updates `mesures`; only a confirmed dump adds new
measurements. Sessions, events, observations, runs and candidate validations
live in dedicated `hunt_*` tables. Scores are **heuristic clues, not proof**:
scanning many registers increases false positives, and several decodings of the
same telegram can be equivalent. Validate every candidate on the boiler. The
measurement label is a hypothesis based on the observation label or structured
event type, not proof of the physical quantity; its confidence is displayed
separately from the correlation score. Free text descriptions are not
interpreted by NLP; use the structured event types and manual observations for
the correlation.

**📚 Dumps**: the launch/cycle history. The left table lists the latest 200
sessions, newest first: timestamp ID, type, start/end, status, cycle count,
planned/read/error totals and linked measurement count. Script types are `full`,
`csv`, `alive`, `hunt`, `errors`, `list`, `least` and `reimport` (reconstructed from
existing CSV logs). Viewer actions use source
`viewer`: **📡 Query ebusd** creates one `get` session/cycle, each periodic Hunt
round creates `hunt_poll`, and **1×** creates `hunt_once`. Click a session to show
its metadata, options, optional advanced-hunt run and every cycle in the right
pane. Running, done, stopped and error states are distinguished. Loading this
screen also applies the configurable inactivity timeout to stale running rows.
For a unit session, `registers_read` counts actual linked measurements and `errors` is the
remaining planned count; it is `done` with at least one measurement, otherwise
`error`. **Load** refreshes the list; pagination does not apply to this screen.

**🧰 Outils**: a read-only converter for the john30 builtin data types. Enter hex
as `NN + payload` (Auto), for example `03013403`, or choose **Payload brut** and an
offset. **Ignorer le 1er octet du payload (IGN:1)** adds 1 to that offset after NN
removal and also works with `NN=02`. With offset 1 or IGN:1, `03013403` gives
`UCH = 52`, `UIN = 820` and `UIR = 13315`. Results have a dedicated scrollable pane.
The global **Longueur** selector applies to `STR`, `NTS`, `HEX`, `IGN` and `BCD`,
including their variants: choose the catalog default, 1 to 31 bytes, or `*` for all
remaining bytes. `BCD:*` is a converter extension. **Ajuster sur Exemple** sets the
length to the example payload size minus offset and IGN:1, without disabling IGN.
The table shows every catalog interpretation, its byte offset and size, raw value,
display value and any length/format error. **Masquer les conversions en erreur**
filters these rows only in the UI, without another API call, and reports how many
are hidden; unchecking it restores them immediately. **Exemple** fills the input with the
corresponding vector from john30 `test_data.cpp` (or an explicitly labelled adapted
vector) and converts it immediately. A reply can also be sent here from Detail.
The **john30 strict** convention displays replacement values as `-` and rejects
invalid values; **Projet (historique)** preserves the viewer's raw replacements and
permissive BCD behavior for comparison with existing CSV decoding.
The Outils-specific **test / …** control applies one additional, temporary divisor
after the builtin conversion to every numeric result, including bit fields. For
example, `03005802` with offset 1 gives `UIN = 600`; entering `60` displays `10`
while **Valeur brute (sans test)** remains `600`. Raw values, offsets, sizes,
text (including numeric-looking HEX), dates/times, weekday labels, strict
replacements, errors and official examples stay unchanged. This setting is
independent of the per-register Detail/Hunt divisors, lasts only in page memory,
and is sent as request-scoped `test_div` to `view=convert`; `/1` or a page reload
restores the normal results without cumulative division or any CSV/SQLite write.

Conversions are centralized in `ebusd_lib/datatypes.py`, a pure-stdlib registry
inspired by `DataTypeList` and `NumberDataType`. Fixed-length positional CSV value
conversion uses this registry too, while NN extraction, IGN/bit alignment, CSV
dividers and enums remain in `decoding.py`/`csvconfig.py`. Numeric types without a
historical raw SQL column, including `UIR`, `SIR`, `FLT` and `EXP`, use the positional
`dec` field so they also remain visible as main CSV values. Generic dump columns and
advanced-hunt candidate mappings retain their own dump-specific conventions.
`UIN` is always an unsigned 2-byte little-endian integer; `UIR` is the big-endian
variant. A CSV divider changes only the displayed scale, and IGN/bit fields change
the byte position. The generic stored `uin_le`/`uin_be` dump columns are separate
fixed-position interpretations. `FLT`/`FLR` are signed 16-bit fixed-point values
divided by 1000, little/big-endian; `EXP`/`EXR` are IEEE754 binary32.

The pure endpoints `view=datatypes` and `view=convert` return before preferences,
filters, SQLite or ebusd access. They never read or write measurements and never
contact the bus. The contributed `TEM_P` type is omitted because it depends on
master/slave context. Tests use official vectors and synthetic inputs only.

**📊 Stats**: the health check of the whole audit, on one screen. The main
chart becomes an **histogram of the measurements over time** (one bar per hour
if the history spans less than 3 days, one bar per day otherwise, whole
history regardless of the filters), and the left table is replaced by summary
cards:

- **Measurements**: total count, in error, first/last measurement, span covered.
- **Registers**: alive (at least one real value on the bus), split into
  *moving* (more than one distinct value in any format column) and *invariant*;
  dead (never a value, at the `dead_count` threshold of empty "0100" answers);
  possibly dead; gaps only. Same classification as the Registers view, but
  computed over the whole history.
- **CSV definitions**: registers with/without a `csv_id`, definitions present
  in the CSV, and the list of registers **defined in the CSV but never read on
  this boiler** (absent hardware or outside the audit ranges) — the TODO list
  for a new dump session. Each listed register has its own **🎯** button to add
  it directly to Hunt.
- Hunt list size.

The bottom-left area (shared with the Hunt view) shows four **distribution
charts**:

1. **Registers per dump attempt count**: how many registers were read 1, 2, 3
   ... times (bucket 0 = the registers defined in the CSV but never read;
   grouped ranges 10-19, 20-49... when the counts get high). The companion of
   `--least-first`.
2. **Cumulative by distinct values ("varies")**: horizontal bars, one per
   distinct-value count (most varies at the bottom, one color per count):
   how many registers show at least N distinct values.
3. **Same cumulative distribution, stacked by csv_id** (green = documented in
   the CSV, gray = discovered by the audit, not documented yet).
4. **Varies only**: the exact (non-cumulative) histogram of registers per
   distinct-value count.

Auto-refresh every 30 s while the dump is running.

### The top filter bar

Every element of the blue bar at the top applies to the active view
(Measurements, Registers or Hunt) and is sent to the server on "Load"
(or automatically on change):

| Element | Meaning |
|---|---|
| **Circuit** | Restricts to one circuit of the CSV definitions (`boiler`, `broadcast`, ...); "— all —" keeps everything. The list comes from the config CSV. |
| **Registers** | One or more register IDs, comma separated, `*` wildcard: `6847`, `4b*`, `6847,42d9`. |
| **csv_id** | Search on the register name(s) from the CSV, `*` wildcard (`flame*`). **`*` alone = only the registers defined in the CSV file** (measurements whose csv_id is not empty): the quick way to exclude the raw audit addresses that have no definition yet. |
| **Column** + **any/non-empty/empty** | Emptiness filter on a decoded column (csv_id, uch, bcd, uin_le/10, ...): "non-empty" keeps only the rows where this column carries a value. |
| **From / to** | Timestamp range of the measurements; an empty end means "always up to the latest". |
| **moving values only** + **Moving since** | Keeps only the registers whose value changed after the reference date. "Moving since" sets that date (default 2020 = whole history); combine with "now minus a few minutes" to see what just moved. The 📌 button of the Hunt bar sets it to now. |
| **sub-parts** | Shows/hides the sub-counters (fields of multi-value telegrams, gray and indented) in the tables. |
| **no reply** | Keeps the rows without a bus reply (error/empty answers). |
| **Value** + **± tolerance / range** + **±** | Numeric filter across all decoded columns at once: either a center value with a tolerance (`23.5 ± 0.5`) or a min→max range. ✕ clears it. |
| **🔎 probe** + **Query** | Reads a register directly on the bus (hex ID), even if it has no measurement yet: the answer is decoded and added to the history in a new `get` session/cycle. |
| **+ Filter** | Advanced filter builder: pick a column, an operator (=, ≠, contains, starts with, <, >, is empty, is non-empty) and a value, ✓ adds it as a removable chip (several chips combine). |
| **Format** | Decoding used to display/plot the values: `auto` (best known format for the register), a specific column (uch, bcd, uin_le/10, ...) or the raw hex `reply`. |
| **Measurements / Registers / 🎯 Hunt / 📊 Stats / 📚 Dumps / 🧰 Outils** | View switch (Hunt adds its own green bar, Stats replaces the table with summary cards, Dumps shows session/cycle history, Outils opens the builtin converter). |
| **◀ ▶** + **Load** | Pagination of the Measurements table (1000 rows/page) and manual reload. |
| **📈 Plot selection** | Plots the registers selected by double-click in the main chart. |
| **🎯→ Hunt** | Adds every register currently shown in the active view to the hunt list in one click. Measurements view: the registers of the displayed page (column filter row applied). Registers/Hunt views: all filters (server filters, "moving values only", column filter row). E.g. set "Moving since" to now-15 min, check "moving values only", click: everything that just moved goes to the hunt list. |
| **📋 Copy** | Copies the same register list, comma-separated, to the clipboard (ready to paste in the Registers filter box or `dump_list`). |
| **🔴 Live** + interval + ▶/⏹ | Polls a single register on the bus, from 0.5 s to 60 s, and draws it live in the main chart. |

### Interrogating ebusd directly

The viewer never talks to the eBUS wire itself: its Python server opens a
TCP connection to ebusd and sends `hex` commands. Four ways to interrogate
the bus from the browser. Manual queries and hunt polls are recorded into
the database; the repeated Live poll uses `record=0` and does not write history:

| Control | What it does |
|---|---|
| **📡 Query ebusd** (detail panel of a register) | Immediate read of the open register on the bus. The raw hex answer and the decoded fields (name, value, unit) are shown next to the button. The read creates a `get` session/cycle; a successful answer is inserted into the history with both links. |
| **🔎 probe + Query** (top bar, or Enter in the field) | Same immediate `get` read, for *any* register, even one that has no measurement yet: the quick way to test an address discovered in an audit. Accepts a plain hex ID (`00`, `63a2`) or a full hex command (`3c20010263a2`, `hex 3c 2001 02 6226`) sent raw to ebusd. Raw hex commands stay untracked; invalid/absent answers are reported as such. |
| **🔴 Live** (top bar) | Polls one register repeatedly (0.5 s to 60 s), shows the main CSV value in an orange banner and draws numeric points in the main chart. Text values such as timer programs are displayed without invented numeric points. `record=0` keeps it untracked: no measurement, session or cycle. ⏹ stops it. |
| **▶ Poll hunt** (Hunt bar) | Polls the whole hunt list sequentially (1 to 30 s, maximum duration 10 min by default), draws the grouped hunt charts and records every answer in the history. Each round is a separate `hunt_poll` session/cycle, including when rounds overlap. |

Under the hood the server sends `hex 3c 2000 NN <ID>` over TCP: a poll
request to circuit `3c` (the boiler), read command `2000`, then the register
address. `NN` is the ID length in bytes: `01` for a short ID such as `00`
(`3c20000100`) and `02` for a long ID such as `0007` (`3c2000020007`).
ebusd answers with the raw telegram, which the server decodes with the CSV
definitions (and stores all format variants).

When several active CSV definitions share a register, an exact `r` definition
takes priority over earlier or later `b`, `w` and other definitions, including
its fields, display format and source line shown in Detail, plus its fallback
name when that row defines one. The
first `r` wins if several exact `r` rows exist. Numbered variants `r1`...`r9`
and registers without an exact `r` keep the historical first-row order.

Positional CSV decoding uses the central builtin registry for fixed-length
numeric, BCD/HCD, bit, string and date/time fields, including `HEX:n`,
`HTM`/`VTM`, `HDA`/`HDA:3`, `TTM`, `STR:n` and `NTS:n`. NN extraction, IGN/bit
alignment, CSV dividers and enums stay in the positional decoder. A textual field
can be the main displayed value in Registers, Measurements, Detail and Live. It
remains text and is not plotted as a numeric series.
A non-bit field after a bit field, including `IGN`, starts at the next byte.
For a register whose selected active definition is broadcast (`b`) and which has no
read definition (`r`, `r1`...`r9`), the main fixed-width numeric field can use a
narrow right-aligned fallback. It applies only at offset zero when the complete
`NN + payload` reply contains exactly one byte more than that field. For example,
a broadcast-only `UIN/10` definition decodes `03013403` as 82 °C from the last
two bytes. This fallback changes only the main displayed value: raw SQL columns,
other subfields, multi-value telegrams and calls without a register keep the
historical left-to-right decoding. It does not add `IGN` to the CSV.
These representations follow the official
[ebusd built-in data types](https://github.com/john30/ebusd/wiki/4.3.-Builtin-data-types).

Official decoding references, including fixed-point numbers and floats:

- [Builtin data types](https://github.com/john30/ebusd/wiki/4.3.-Builtin-data-types):
  `D1C`, `D2B`, `D2C`, `FLT`/`FLR` (fixed-point) and `EXP`/`EXR` (IEEE754 binary32);
- [datatype.cpp](https://github.com/john30/ebusd/blob/master/src/lib/ebus/datatype.cpp)
  and [datatype.h](https://github.com/john30/ebusd/blob/master/src/lib/ebus/datatype.h):
  numeric decoding, dividers, IEEE754 conversion and KNX conversion helpers;
- [test_data.cpp](https://github.com/john30/ebusd/blob/master/src/lib/ebus/test/test_data.cpp):
  official decoding vectors, including `FLT`, `FLR`, `EXP` and `EXR`;
- [KNX device](https://github.com/john30/ebusd/wiki/3.4.-KNX-device): DPT 9/DPT 14
  mappings and precision limits. The 16-bit sign + 11-bit mantissa + 4-bit exponent
  format `(0.01*m)*2^e` is used for KNX DPT 9, not for the ebusd `FLT` type.

Outside the viewer, ebusd stays reachable on the same socket, which is
what the manual validation commands use:

```sh
telnet 192.168.1.35 8888
info                              # daemon version, adapter signal state
find                              # devices seen on the bus
hex 3c 2000 02 6847               # raw read of one 2-byte register (same as the viewer)
hex 3c 2000 01 00                 # raw read of one 1-byte timer register
hex 3c 2001 02 6126               # read + min/max bounds of a parameter
```

**Note: native capture freeze and change notifications.** On the same TCP
connection, `grab stop` freezes ebusd's capture buffer and `grab result all`
prints the last grabbed telegram for each known or unknown message key; `grab`
resumes capture. This does not freeze values in the boiler. Use
`listen -v -u` to print changed cached values as they arrive (`-u` includes
unknown messages, `-U` shows only unknown ones), then `listen stop`. `listen`
does not actively scan every address. For an active raw read, use
`read -f -h 3c2000024060` (register `4060`), or the `hex` form above when
`--enablehex` is enabled. See the
[ebusd TCP client command reference](https://github.com/john30/ebusd/wiki/3.1.-TCP-client-commands).

Any ebusd client works the same way (`ebusctl` ships with ebusd), on
port 8888 as long as the daemon (or the Home Assistant add-on) exposes
it on the LAN (see Prerequisites).

## Screenshots

Screenshots of the viewer live in the `screenshots/` folder (taken with
`Win+Shift+S`, saved from the snipping tool):

| View | File |
|---|---|
| Measurements (filters, sort, pagination) | `screenshots/view_measurements.png` |
| Registers (status badges, dead registers, format column) | `screenshots/view_registers.png` |
| Hunt (chips, poll, grouped charts at the bottom-left) | `screenshots/view_hunt.png` |
| Register detail (history, CSV definitions, reply conversion link) | `screenshots/view_detail.png` |

![Measurements view](screenshots/view_measurements.png)
![Registers view](screenshots/view_registers.png)
![Hunt view](screenshots/view_hunt.png)
![Register detail](screenshots/view_detail.png)

## Database (`data/dump_registres.sqlite`)

Table `mesures`: one row per register read:
`register, timestamp, reply (hex), csv_id, enum, nn, ign, uch, uch_signed, bcd,
uin_le, uin_le_div10, sin_le, sin_le_div10, uin_be, uin_be_div10, uin3_le,
uin3_le_div10, erreur`, plus nullable `dump_session_id` and `dump_cycle_id`.
The migration is idempotent and preserves existing rows; legacy measurements not
reconstructed by `reimport_sessions.py` and untracked Live/raw-hex reads keep both
links NULL. Recorded direct Queries and Hunt rounds link their new measurements to
the corresponding unit session/cycle. The reimport script only updates these links
on existing rows after an explicit `--apply`; it never inserts a measurement.

All decoded columns are kept: the correct format is decided at display time
(a CSV definition is sometimes only known after the fact).

`dump_sessions` contains one row per connected script launch or unitary viewer
action: timestamp ID, `dump_type`, `options`, `source` (`script`, `advanced-hunt`
or `viewer`), optional `hunt_run_id`, `started`, `ended`, `status`,
`registers_planned`, `registers_read`, `errors` and `cycles`.
`dump_cycles` contains each cycle's `session_id`, `cycle_number`, start/end,
status and planned/read/error counts, with a unique `(session_id, cycle_number)`.
Session read/error/cycle totals are refreshed when each cycle closes. Terminal
session closure also closes orphaned running cycles; inactivity reconciliation
updates statuses and timestamps only, never measurement values.

The existing `hunt` table stores the working register list. Advanced event hunt
adds `hunt_sessions`, `hunt_events`, `hunt_observations`, `hunt_runs` and
`hunt_candidates` on first use. `hunt_runs` additionally stores
`dump_session_id`, `dump_date` and `date_source` (`script` or `manual`). These
tables are separate from `mesures`; candidate confirmation/rejection does not
alter the measurement history.

## Code layout (Python)

The logic is split into coherent modules in the `ebusd_lib/` package, shared by
the dump and the viewer; `viewer.py` and `dump_registres.py` are thin entry points:

| Module | Role |
|---|---|
| `ebusd_lib/paths.py` | Project paths (database, logs, viewer assets) |
| `ebusd_lib/config.py` | `ebusd.conf.yaml` mini-parser -> settings (IP, ports, CSV, dump) |
| `ebusd_lib/logutil.py` | `log()`: console + `logs/viewer.log` |
| `ebusd_lib/csvconfig.py` | Config CSV + templates -> field definitions (`CFG_FMT`, `CFG_FIELDS`, `CFG_NAME`, `CFG_TPL`) |
| `ebusd_lib/decoding.py` | Multi-format decoding: raw columns, full telegrams, `reply_kind`, display helpers |
| `ebusd_lib/ebusd.py` | ebusd TCP client: live read + frame-safe reply read |
| `ebusd_lib/dbstore.py` | SQLite access: `db_json`, ad-hoc inserts, dead registers, startup check, confirmed historical recalculation |
| `ebusd_lib/dumpsessions.py` | Dump session/cycle migration, lifecycle, totals, inactivity reconciliation and viewer queries |
| `ebusd_lib/dumpcompare.py` | Read-only all-type, cycle-granularity value comparison, dynamic cells, variation statuses, filters and pagination |
| `ebusd_lib/unitreads.py` | Direct `get` and Hunt `hunt_poll`/`hunt_once` unit sessions, linked reads and final counts |
| `ebusd_lib/huntadv.py` | Advanced-hunt sessions, events, observations, managed dumps and heuristic correlation |
| `ebusd_lib/filters.py` | SQL WHERE construction + Excel-like filters |
| `ebusd_lib/reglist.py` | Register list construction for the dump (sweep/CSV/audit/errors) |
| `ebusd_lib/views.py` | `/data` JSON views (stats, mesures, registres, detail, serie...) |
| `ebusd_lib/webserver.py` | HTTP handler, port takeover, `main()` of the viewer |

## Viewer architecture

`viewer.py` (via `ebusd_lib/webserver.py`) serves a static page and a JSON API:
- `GET /data?view=stats|mesures|registres|detail|serie&...`: **parameterized** SQLite queries
  (never SQL concatenated with user data), `LIMIT/OFFSET` pagination,
  filters validated by regex (dates `YYYY-MM-DDTHH:MM`, hex patterns, culture-invariant numbers);
- `GET /data?view=read&reg=00&record=0`: decoded live read through ebusd TCP,
  without a history write or unit session. Manual reads omit `record=0` and create
  a `get` session; Hunt reads supply `dump_session_id` and `dump_cycle_id` from
  `dump_unit_start`, then close them with `dump_unit_finish`.
  `GET /poll?reg=XXXX` remains as the legacy raw-text live endpoint;
- `GET /data?view=dump_sessions` and `view=dump_session&id=...`: script/unit session
  and cycle history for the Dumps screen;
- `GET /data?view=hunt_list`, `view=hunt_add&reg=...` and `view=hunt_remove&reg=...`:
  the shared Hunt list used by every single-register and bulk viewer action;
- `GET /data?view=ha_*`: advanced-hunt session/event/observation APIs, candidate
  validation, analysis/series and confirmed dump management; `ha_compare_sessions`
  and `ha_compare` provide the read-only multi-dump selector and comparison; dump start/stop
  also requires `confirm=1` server-side, and `ha_dump_date_manual` records a
  manual dump date;
- `viewer/hunt_advanced.js` and Chart.js assets served locally, no CDN or
  external network;
- database opened in **WAL** mode (viewer reads concurrent with dump writes),
  indexes `mesures(register, timestamp)` and `mesures(timestamp)` created at startup;
- logging to console + `logs/viewer.log`: every chart trace and live read.

Server reachable **from localhost only**: it must never be exposed.

## Prerequisites

- **Python 3** for the viewer and the dumps (stdlib only);
- No other dependency. `viewer_assets/` is downloaded on first run
  (Chart.js); `tools/sqlite3.exe` is provided for the dump;
- **ebusd** reachable on the network, listening on TCP port 8888.
  ebusd is the daemon that talks on the eBUS (the two-wire bus of the
  boiler); this project (viewer + dumps) is only a TCP client of ebusd.

### Configuring ebusd in Home Assistant (add-on)

The setup used here runs ebusd as a Home Assistant add-on, reachable at
`ebusd.ip` (the IP of the HA machine) on port 8888 (labels below may vary
slightly with the add-on version):

1. **Install**: Settings → Add-ons → Add-on Store, search for `ebusd`
   and install the community add-on
   ([LukasGrebe's ebusd add-on](https://github.com/LukasGrebe/ha-addons/tree/main/ebusd),
   see Acknowledgements).
2. **Adapter** (Configuration tab of the add-on): point to the eBUS
   adapter, e.g. `/dev/ttyUSB0` for a USB adapter, `enh:` for an enhanced
   (network) adapter. For an enhanced module the baudrate is 115200.
3. **Port**: 8888 is the default TCP port of ebusd, so a default add-on
   setup already listens there. Only change it if something else occupies
   8888 on the HA machine; if you do, update `ebusd.port` accordingly.
4. **Network exposure**: make sure the add-on port is reachable from the
   LAN and not restricted to localhost (in the add-on's Network section,
   publish TCP 8888). The viewer and the dumps connect over the network,
   not from inside HA.
5. **Start on boot**: enable it, then start the add-on.

The values to report in this project's `ebusd.conf.yaml` (copy
`ebusd.conf.example.yaml` first):

```yaml
ebusd:
  ip: 192.168.1.35   # IP of the Home Assistant machine
  port: 8888         # ebusd TCP port (default of the daemon)
```

### Standalone ebusd (no Home Assistant)

`8888` is the daemon's default port, so a plain start already matches:

```sh
ebusd --device=/dev/ttyUSB0          # USB adapter, port 8888 by default
ebusd --device=enh: --port=8888      # enhanced network adapter
```

Docker users must publish the port (`-p 8888:8888`) and pass the adapter
(`--device /dev/ttyUSB0`).

### Checking the connection

From any machine on the LAN:

```sh
telnet 192.168.1.35 8888    # then type: info
```

The daemon answers with its version and the adapter state ("signal" ...).
The viewer does the same check at startup (`Configuration: ebusd ...` in
`logs/viewer.log`), and the 🔴 Live / Hunt poll buttons give an immediate
read on the bus.

### Upstream configuration notes (Yard's repository)

If you use Yard's
[Chaffoteaux/BridgeNet configuration](https://github.com/ysard/ebusd_configuration_chaffoteaux_bridgenet)
directly, follow his guidance from
[issue #12](https://github.com/ysard/ebusd_configuration_chaffoteaux_bridgenet/issues/12):

- **use the `master` or `ebusd_24.1.x` branches**, not the tagged
  releases (1.3, 1.4.dev0): the CSVs were migrated to ebusd 24 and a
  workaround ("hack") was removed from the files. With ebusd ≥ 24.1, the
  old tags fail to load (`ERR: invalid argument, field name 0`);
- the same issue, opened by the author of this project on his own Serelia
  Green, collects *unknown* broadcast and master-slave telegrams
  (scan errors on circuits 75/f5, recurring
  `received unknown BC/MS cmd` frames): exactly the kind of frames this
  audit project is meant to identify and document, so its findings can
  feed back into Yard's CSV definitions.

## Acknowledgements

This tool was developed through intensive use of Mistral AI (Vibe Work):
not a single line of code was written by hand. Specification, the Python
package (dump, decoding, viewer server), the whole web UI (Hunt mode
included) and this documentation are entirely AI-written, iterated on
with the assistant through specification, review and testing.

Credits also go to:

- **Yard ([ysard](https://github.com/ysard))**, for his
  [Chaffoteaux/BridgeNet ebusd
  configurations](https://github.com/ysard/ebusd_configuration_chaffoteaux_bridgenet),
  his extensive work and register review on the Mira C Green, and his
  validation methodology, on which the Serelia Green definitions of this
  project are based;
- **[wrongisthenewright](https://github.com/wrongisthenewright)**, for
  his [Ariston/BridgeNet ebusd
  configurations](https://github.com/wrongisthenewright/ebusd-configuration-ariston-bridgenet),
  the main source of the register definitions used here;
- **[John (john30)](https://github.com/john30), author of
  [ebusd](https://github.com/john30/ebusd)** ([ebusd.eu](https://ebusd.eu/)),
  and all the project's contributors, for the daemon, its CSV registry
  format and the documentation that makes such an audit possible;
- **[LukasGrebe](https://github.com/LukasGrebe)**, for his
  [Home Assistant ebusd add-on](https://github.com/LukasGrebe/ha-addons/tree/main/ebusd),
  the easy way to run the daemon alongside Home Assistant (the setup used
  here, see Prerequisites);
- the [eBUS protocol documentation](https://ebus.github.io/), the
  reference that explains the frames, circuits and commands used
  throughout this audit.
