# Ebusd — eBUS Register Audit (Vaillant/Mira boiler)

Tools to discover the eBUS registers of a boiler through [ebusd](https://github.com/john30/ebusd),
massive multi-format dumping to SQLite/CSV, and a local web viewer for analysis.

## Overview

```
ebusd (IP:port) ──► dump_registres.bat (Python) ──► data\dump_registres.sqlite + logs\dump_*.csv
                                              │
                                              ▼
                    viewer.py (HTTP localhost) ──► browser: filters, charts, live mode
```

## Contents

| File | Purpose |
|---|---|
| `ebusd.conf.yaml` | **Central configuration**: ebusd IP/port, viewer port, audit ranges, CSV paths, dump options (ignored by git: contains the local IP) |
| `ebusd.conf.example.yaml` | Configuration template to copy as `ebusd.conf.yaml` (masked IP, safe to commit) |
| `mira_master_20260307/` | ebusd CSV definitions: `mira_c_green_custom.csv` (registers) + `_templates.csv` (onoff, boiler_status... templates) |
| `data/` | SQLite database (`dump_registres.sqlite`), live-register lists (`sweep*.csv`), CSV dumps |
| `logs/` | Timestamped dumps (`dump_registres_*.csv`, `dump_erreurs_*.csv`) and viewer log (`viewer.log`) |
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
| `dump_errors` | Only the registers that went in error (`dump_erreurs_*.csv`, `--errors-only`) |
| `dump_live` | Intersection of the audit ranges with registers that already answered in the database (`--live-only`, no dead address) |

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
| `--errors-only` | Read only the registers that went in error in `dump_erreurs_*.csv` |
| `--errors-window H` | Window in hours of `dump_erreurs` files considered by `--errors-only` (default 24) |
| `--live-only` | Intersection of the audit ranges with registers that already answered (DISTINCT register in the database: no dead address) |

Examples:

```
python dump_registres.py --minutes 240 --exclude-errors
python dump_registres.py --csv-only --minutes 30
python dump_registres.py --errors-only --errors-window 48
python dump_registres.py --exclude-dead --exclude-errors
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
test_decode.bat    # 69 tests taken from test_data.cpp (official ebusd), 0 failure expected
```

### 3. Explore

- **Measurements**: paginated table (1000/page), filters: registers (`6847`, `4b*`, `6847,42d9`),
  csv_id, date range (empty end = always the latest), value ± tolerance,
  empty/non-empty column, display format. The ▾ button opens a multi-value
  picker with an Excel-like search box.
- **Registers**: one row per register: measurement count, status
  (moving / invariant / recovered / **dead** / **possibly_dead** / **no value**),
  last raw **and** decoded value (CSV formats + template labels), unit, format,
  date. `dead` = never answered a real value and got at least `dead_count`
  empty ("0100") answers: likely unimplemented register.
- **Detail** (click): all CSV definitions of the register with multi-field decoding
  of complex telegrams (e.g. `6475`), per-field values, units, then the last 20 measurements.
- **Chart**: double-click rows to select them, then "Plot selection".
- **Live**: real-time read of a register through ebusd (`/poll`), polling from 0.5 s to 60 s.
- Auto-refresh every 30 s while the dump is running.

## Database (`data/dump_registres.sqlite`)

Table `mesures` — one row per register read:
`register, timestamp, reply (hex), csv_id, enum, nn, ign, uch, uch_signed, bcd,
uin_le, uin_le_div10, sin_le, sin_le_div10, uin_be, uin_be_div10, uin3_le,
uin3_le_div10, erreur`

All decoded columns are kept: the correct format is decided at display time
(a CSV definition is sometimes only known after the fact).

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
| `ebusd_lib/dbstore.py` | SQLite access: `db_json`, ad-hoc inserts, dead registers, startup check |
| `ebusd_lib/filters.py` | SQL WHERE construction + Excel-like filters |
| `ebusd_lib/reglist.py` | Register list construction for the dump (sweep/CSV/audit/errors) |
| `ebusd_lib/views.py` | `/data` JSON views (stats, mesures, registres, detail, serie...) |
| `ebusd_lib/webserver.py` | HTTP handler, port takeover, `main()` of the viewer |

## Viewer architecture

`viewer.py` (via `ebusd_lib/webserver.py`) serves a static page and a JSON API:
- `GET /data?view=stats|mesures|registres|detail|serie&...` — **parameterized** SQLite queries
  (never SQL concatenated with user data), `LIMIT/OFFSET` pagination,
  filters validated by regex (dates `YYYY-MM-DDTHH:MM`, hex patterns, culture-invariant numbers);
- `GET /poll?reg=XXXX` — live read through the ebusd TCP (`hex 3c200002XXXX`);
- Chart.js assets served locally (`viewer_assets/`), no CDN or external network;
- database opened in **WAL** mode (viewer reads concurrent with dump writes),
  indexes `mesures(register, timestamp)` and `mesures(timestamp)` created at startup;
- logging to console + `logs/viewer.log`: every chart trace and live read.

Server reachable **from localhost only**: it must never be exposed.

## Prerequisites

- **ebusd** reachable on the network (configuration in `ebusd.conf.yaml`);
- **Python 3** for the viewer and the dumps (stdlib only);
- No other dependency. `viewer_assets/` is downloaded on first run
  (Chart.js); `tools/sqlite3.exe` is provided for the dump.
