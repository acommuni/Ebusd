# Ebusd: eBUS Register Audit (Chaffoteaux Serelia Green boiler)

Tools to discover the eBUS registers of a boiler through [ebusd](https://github.com/john30/ebusd),
massive multi-format dumping to SQLite/CSV, and a local web viewer for analysis: how many measurements exist, how they spread over time, which
registers are dead or undocumented, and which CSV definitions were never
confirmed by a single read on this boiler.

## In short: two tools

| | **The dump** (`dump_registres.py`, scripts `dump_*.bat`/`.sh`) | **The viewer** (`viewer.py`, `viewer.bat`) |
|---|---|---|
| Purpose | Read registers on the bus through ebusd and store everything | Explore, validate and interrogate, in the browser |
| Main functions | Full audit of the address ranges; restricted modes (CSV only, explicit list, registers in error, live registers, **hunt list**); every answer decoded in all plausible formats (UCH, BCD, UIN/SIN LE/BE, /10 variants) and stored in SQLite + CSV logs; dead-register detection, error tracking, cycle/time summaries | Four views (Measurements, Registers, 🎯 Hunt, 📊 Stats) with column filters, sort, pagination; per-register detail (CSV definitions, decoded fields, IEEE754 trials, history); main chart + live poll of one register; **Hunt mode**: grouped charts by unit/scale, poll with max duration, list stored in SQLite, dumpable from the command line; direct ebusd queries (probe, read) recorded in the history |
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
measured average), and a **time summary per stage** at the end (list build,
SQLite setup, connection, eBUS wait, CSV/SQLite flush, per-range breakdown).

### Other scripts

| Script | Purpose |
|---|---|
| `viewer.bat` / `viewer.sh` | Starts `viewer.py`: local HTTP viewer (Python 3 stdlib, no dependency), opens `http://localhost:8787/` |
| `test_decode.bat` / `test_decode.sh` | Decoding test suite (69 vectors taken from the official ebusd tests `test_data.cpp`, 0 failure expected) |
| `test_huntadv.bat` / `test_huntadv.sh` | Advanced-hunt synthetic tests on a temporary SQLite database; no bus or real measurement database access |
| `test_viewer_compat.bat` / `test_viewer_compat.sh` | Short-ID, textual-field and viewer API tests on temporary CSV/SQLite files with a mocked socket; no bus or real data access |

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
test_decode.bat          # 69 tests taken from test_data.cpp (official ebusd), 0 failure expected
test_viewer_compat.bat   # short IDs, HEX:12 timers, date/time fields and live API, synthetic only
```

### 3. Explore

The browser screen is split into four areas:

| Area | Content |
|---|---|
| **Top blue bar** | Filters common to all views, format selector, view buttons, pagination, plot/live controls (detailed below) |
| **Left table** | The active view's table: Measurements (raw history), Registers (one row per register, sub-counters gray and indented), Hunt (the registers of the hunt list), or Stats (summary cards) |
| **Bottom-left (Hunt view)** | The hunt charts: one chart per group of registers sharing the same unit and value scale |
| **Right pane** | The main chart (plotted selection or clicked register), the 🔴 Live banner when polling, and the detail panel of the clicked register (CSV definitions, decoded fields, history, IEEE754 trials) |

**Measurements**: one row per register read, paginated (1000/page). Filters:
registers (`6847`, `4b*`, `6847,42d9`), csv_id, date range (empty end = always
the latest), value ± tolerance, empty/non-empty column, display format. The ▾
button opens a multi-value picker with an Excel-like search box. Sort by
clicking a header (▲/▼); the default is timestamp descending.

**Registers**: one row per register: measurement count, status
(moving / invariant / recovered / **dead** / **possibly_dead** / **no value**),
last raw **and** decoded value (CSV formats + template labels), unit, format,
date. `dead` = never answered a real value and got at least `dead_count`
empty ("0100") answers: likely unimplemented register. Sub-counters (fields of a
multi-value telegram, shown with " · " in csv_id) appear gray/italic and
indented under their parent when "Sub" is checked; the parent register stays bold.

**Detail** (single click on a row): the register's view. All CSV definitions with
multi-field decoding of complex telegrams (e.g. `6475`), per-field values, units,
IEEE754 float trials, then the history with its own filters. After editing the CSV
configuration, **🔄 Recalculate** reloads the CSV/templates and decodes the stored
`reply` values again, then refreshes the table and chart; it does not rewrite the
database. **💾 Recalculate & save** additionally updates the historical decoded
columns and `csv_id`/`enum` after confirmation. It writes a CSV backup of every
changed row in `data/backup/` first, updates rows by `rowid` in one transaction,
and preserves `register`, `timestamp`, `reply` and `erreur`. From any chart,
clicking a line/point opens this view for the matching register.

**Chart / Live**: double-click rows to select them, then "Plot selection".
🔴 Live polls a single register through ebusd, from 0.5 s to 60 s.
On every time chart (main chart, live, hunt groups): **mouse wheel zooms in/out
around the cursor**, **drag pans** the time window, **double-click resets** the
full range (hover the chart for the reminder tooltip).

**🎯 Hunt**: the working list for register *validation*: the registers you want
to observe together during a specific event (heating cycle, DHW draw, night
setback...).

- **List**: enter 4-hex-digit IDs (comma or space separated) and "+ Add"; each
  register becomes a chip. The list is stored in the `hunt` table of the SQLite
  database (source of truth, merged with the browser cache at startup), so it
  survives a browser/port change and is included in project backups.
  The **🎯→ Hunt** toolbar button adds the whole list shown in the active
  view (Measurements page or filtered Registers view), no typing needed.
- **▶ Poll hunt**: reads every hunted register on the bus at the chosen interval
  (1 to 30 s) and records each answer in the history (same insertion as the
  dump). A status badge shows `● hunting every N s` (green) or `○ stopped`.
  While polling, the left table auto-refreshes (throttled to one refresh per 2 s)
  in whatever view is active. ⏹ stops the poll.
- **Grouped charts, bottom-left**: hunted registers are split into several
  stacked charts by **unit** (°C, kW, %...) and **value scale** (states < 2,
  < 20, < 200, < 2000), so registers with wildly different ranges never share a
  y axis. Groups rebuild automatically when a register changes scale. Clicking
  a line opens the register's detail view. "↻ Chart" reloads the history.
- **Filter all views**: when ON, every view (measurements, registers, charts) is
  restricted to the hunt list, e.g. to review only the hunted registers.
- **🗑 Clear list** empties the hunt list (confirmation asked), both in the
  database and locally.
- **dump_hunt** (`dump_hunt.bat` / `.sh`, i.e. `--hunt`) dumps exactly this list
  from the command line, with the same cycle/decoding pipeline as the other
  dump scripts: useful to hunt unattended (e.g. `dump_hunt.bat 240` for the
  whole night) while the viewer stays open.
- **1×**: single immediate round on the whole hunt list (no periodic poll),
  with a progress bar showing the registers read in the current cycle. The
  progress bar is also displayed during a normal poll.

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
   `logs/hunt_dump_<id>_<timestamp>.log`.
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
  for a new dump session.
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
| **🔎 probe** + **Query** | Reads a register directly on the bus (hex ID), even if it has no measurement yet: the answer is decoded and added to the history. |
| **+ Filter** | Advanced filter builder: pick a column, an operator (=, ≠, contains, starts with, <, >, is empty, is non-empty) and a value, ✓ adds it as a removable chip (several chips combine). |
| **Format** | Decoding used to display/plot the values: `auto` (best known format for the register), a specific column (uch, bcd, uin_le/10, ...) or the raw hex `reply`. |
| **Measurements / Registers / 🎯 Hunt / 📊 Stats** | View switch (Hunt adds its own green bar, Stats replaces the table with summary cards, see above). |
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
| **📡 Query ebusd** (detail panel of a register) | Immediate read of the open register on the bus. The raw hex answer and the decoded fields (name, value, unit) are shown next to the button, and the answer is inserted into the history. |
| **🔎 probe + Query** (top bar, or Enter in the field) | Same immediate read, for *any* register, even one that has no measurement yet: the quick way to test an address discovered in an audit. Accepts a plain hex ID (`00`, `63a2`) or a full hex command (`3c20010263a2`, `hex 3c 2001 02 6226`) sent raw to ebusd. Invalid/absent answers are reported as such. |
| **🔴 Live** (top bar) | Polls one register repeatedly (0.5 s to 60 s), shows the main CSV value in an orange banner and draws numeric points in the main chart. Text values such as timer programs are displayed without invented numeric points. ⏹ stops it. |
| **▶ Poll hunt** (Hunt bar) | Polls the whole hunt list sequentially (1 to 30 s, maximum duration 10 min by default), draws the grouped hunt charts and records every answer in the history. |

Under the hood the server sends `hex 3c 2000 NN <ID>` over TCP: a poll
request to circuit `3c` (the boiler), read command `2000`, then the register
address. `NN` is the ID length in bytes: `01` for a short ID such as `00`
(`3c20000100`) and `02` for a long ID such as `0007` (`3c2000020007`).
ebusd answers with the raw telegram, which the server decodes with the CSV
definitions (and stores all format variants).

Positional CSV decoding covers numeric fields, bit fields, ignored bytes and
the textual types used by the Mira definitions: `HEX:n` (spaced hex octets),
`HTM`/`VTM` (`hh:mm`), `HDA`/`HDA:3` (`dd.mm.yyyy`) and `TTM` (`hh:m0`).
A textual field can be the main displayed value in Registers, Measurements,
Detail and Live. It remains text and is not plotted as a numeric series.
A non-bit field after a bit field, including `IGN`, starts at the next byte.
These representations follow the official
[ebusd built-in data types](https://github.com/john30/ebusd/wiki/4.3.-Builtin-data-types).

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
| Register detail (history, CSV definitions, IEEE754 trials) | `screenshots/view_detail.png` |

![Measurements view](screenshots/view_measurements.png)
![Registers view](screenshots/view_registers.png)
![Hunt view](screenshots/view_hunt.png)
![Register detail](screenshots/view_detail.png)

## Database (`data/dump_registres.sqlite`)

Table `mesures`: one row per register read:
`register, timestamp, reply (hex), csv_id, enum, nn, ign, uch, uch_signed, bcd,
uin_le, uin_le_div10, sin_le, sin_le_div10, uin_be, uin_be_div10, uin3_le,
uin3_le_div10, erreur`

All decoded columns are kept: the correct format is decided at display time
(a CSV definition is sometimes only known after the fact).

The existing `hunt` table stores the working register list. Advanced event hunt
adds `hunt_sessions`, `hunt_events`, `hunt_observations`, `hunt_runs` and
`hunt_candidates` on first use. These tables are separate from `mesures`;
candidate confirmation/rejection does not alter the measurement history.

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
  without a history write; manual reads omit `record=0` and are recorded.
  `GET /poll?reg=XXXX` remains as the legacy raw-text live endpoint;
- `GET /data?view=ha_*`: advanced-hunt session/event/observation APIs, candidate
  validation, analysis/series and confirmed dump management; dump start/stop
  also requires `confirm=1` server-side;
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
