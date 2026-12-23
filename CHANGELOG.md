# Changelog

## v1.0 (2026-12-23)

First stable release of the eBUS register audit toolset for the Chaffoteaux
Serelia Green boiler (eBUS via [ebusd](https://github.com/john30/ebusd)).

### The package

Two tools sharing one configuration (`ebusd.conf.yaml`), one SQLite database
(`data/dump_registres.sqlite`) and one set of decoding rules (the ebusd CSV
definitions):

- **The dump** (`dump_registres.py` + `dump_*.bat` / `dump_*.sh`): reads the
  bus through ebusd and stores every answer decoded in all plausible formats
  (UCH, UCH signed, BCD, UIN/SIN LE/BE, /10 variants) into SQLite + CSV logs.
  Modes: full audit of the address ranges, CSV-only, explicit list, registers
  in error, live registers, hunt list; dead-register detection, error
  tracking, cycle/time summaries.
- **The viewer** (`viewer.py` + `viewer.bat`, http://localhost:8787): four
  views (Measurements, Registers, 🎯 Hunt, 📊 Stats) with column filters,
  sort, pagination; per-register detail (CSV field definitions, decoded
  fields, full history, IEEE754 float trials); main chart, live poll of one
  register; Hunt mode with grouped charts by unit/scale, poll with max
  duration, list stored in SQLite and dumpable from the command line; direct
  ebusd queries (probe, read) recorded in the history.

### Highlights

**Dump**

- All the restricted modes with simple wrappers: `dump_csv`, `dump_list`,
  `dump_errors`, `dump_alive`, `dump_hunt`, `dump_live`.
- Hunt mode `--hunt`: dumps exactly the viewer's hunt list, with the standard
  `--minutes` period and options like `--exclude-errors`.
- `--least-first`: fair-rounds mode; each cycle reads only the registers of
  the least-attempted level, so rarely answered registers catch up instead
  of being starved by the busy ones.
- Dead-register detection and per-register attempt counters in the database.
- Packaging: `make_package.py` (+ `.bat`/`.sh`) builds a self-contained zip
  of the project in `dist/`, versioned from `ebusd_lib/version.py`; personal
  data (config, database, logs, archives) is never included.

**Viewer**

- Registers view: one row per register with dead/moving/invariant status,
  distinct-value counters per format, last/previous value, sub-parts of
  multi-value registers, column filters and sort.
- "Moving since" reference date: computes the moving status over a time
  window (e.g. now-15 min to see what just moved) without ever hiding or
  killing registers; the From/To range remains the only measurement window.
- 📊 Stats view: totals, register classes (dead, possibly dead, moving,
  invariant, CSV defined, never read), hour/day histogram, registers by
  attempt count, distinct-value distributions, and the four distribution
  charts (by attempts, cumulative by distinct values, cumulative by csv_id,
  exact histogram).
- 🎯 Hunt: chips list (localStorage + SQLite, shared with `dump_hunt`),
  filter-all-views switch, poll with progress bar and automatic stop, single
  1× round, grouped charts by unit/scale, 📌 Reference = now button.
- Export of the filtered views: **🎯→ Hunt** adds every register currently
  shown (any view, all filters applied) to the hunt list in one click;
  **📋 Copy** puts the same list on the clipboard (comma-separated).
- All 12 decoded columns everywhere: the Format selector, the column
  emptiness filter, the advanced filter builder, the detail's value filter
  and the detail history table all expose uch, uch±, bcd, uin_le, /10,
  sin_le, sin/10, be, be/10, uin3, uin3/10 (plus auto and raw reply).
- Per-register detail: CSV field definitions with decoded values, history
  with Excel-like filters on every column, IEEE754 float trials (LE/BE) on
  the last reply, direct 📡 Query ebusd and 📈 Plot.

### Fixed on the way to v1.0

- Moving-since date no longer blanks the Registers/Hunt views: it restricts
  only the moving indicators, never the register list or the dead
  classification (also fixed a SQL parameter-order bug that made the window
  collapse to an empty range).
- Range logs in dump summaries now list the single-register ranges too
  (previously only ranges with 2+ registers were shown).
- Hunt charts and Stats charts share the bottom-left area without leaking
  into each other on view switch.

### Requirements

- Python 3 on the dump/viewer machine; ebusd reachable at the address in
  `ebusd.conf.yaml`; no other dependency (standard library only).
- The viewer serves and talks to ebusd from the local machine only; the
  database and hunt list live in `data/`.

### Upgrade notes

- This release needs no database migration: the schema (mesures + hunt
  tables) is unchanged.
- After upgrading, restart `viewer.bat` (server-side Python changed) and
  hard-reload the browser page (Ctrl+F5) so the new `index.html` is used.
