# Changelog

## Unreleased

- Hunt charts now prefer the unscaled `uin_le` series for unknown registers when
  16-bit values exist, instead of a divided variant or a flat UCH/status byte.
  A persistent per-register format selector can override the global/automatic
  choice; opening Hunt loads register metadata before requesting chart series.
- Hunt now has a read-only numeric value search over the latest stored value or
  paged history, with tolerance, dates and all/Hunt/CSV/explicit-list scopes.
  It reports every matching generic or positional CSV encoding with raw and
  decoded values, and can add the register to Hunt or plot the matching series.
- The viewer, CSV loader, hunts and dump accept 2 or 4 lowercase hex-digit
  register IDs without zero-padding. Read commands derive their NN length byte
  from the ID (`00` -> `3c20000100`, `0007` -> `3c2000020007`), and the probe
  extracts IDs from full commands using that byte instead of a fixed suffix.
- `HEX:n`, `HTM`, `VTM`, `HDA`/`HDA:3` and `TTM` are decoded positionally.
  Timer programs and date/time fields appear in Registers, Measurements,
  Detail and Live; textual values are not converted into numeric chart points.
  Live polling uses the main CSV value with `record=0`, so it writes no history.
- Bit-field alignment now also applies before `IGN`, keeping following
  date/time fields at the correct offset. Added synthetic viewer-compatibility
  tests with temporary CSV/SQLite files and mocked sockets.
- Measurement mismatch warnings now compare only aligned, unscaled raw values.
  Fields after `IGN` or bits, divider-scaled values and multi-byte BCD values
  no longer produce false warnings; genuine aligned mismatches remain visible.
  Parent warnings are no longer copied onto unrelated named sub-rows.
- Advanced-hunt candidates now identify the register/channel, a potential
  measurement and its confidence, plus an existing or draft CSV configuration.
  Drafts include sample-frame/payload evidence and are never saved automatically;
  ambiguous or unsupported decodings remain manual.
- The CSV loader keeps the first active source row for exact candidate
  restitution. Added synthetic advanced-hunt tests using temporary SQLite only.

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
- Maintenance: `clean_errors.py` (+ `.bat`/`.sh`) lists and cleans the
  communication errors stored in the database (bus outages like
  `ERR: no signal`), with a CSV backup before any deletion.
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
  exact histogram). Error counters in the summary: total, communication
  errors (ebusd `ERR` replies like `ERR: no signal`) and other errors.
- 🎯 Hunt: chips list (localStorage + SQLite, shared with `dump_hunt`),
  filter-all-views switch, poll with progress bar and automatic stop, single
  1× round, grouped charts by unit/scale, 📌 Reference = now button. Each
  register row also has a ✕ button to remove it directly from the hunt list.
- Hunt row checkboxes select any subset for **Poll selected** / **1× selected**,
  with **☑ All** and **☐ None** shortcuts. The 📈 / ○ icon shows or hides a
  register on the hunt charts without removing it from the list or its polls.
  Selection and graph visibility are persisted in localStorage. Bulk actions
  invert the selection, show/hide only the selected registers on charts, or
  delete the selected registers from the hunt list after confirmation (history
  is kept). Selection, graph and remove controls are compact and grouped on
  the left; the Format column has the same fixed 220 px width in Registers and
  Hunt to limit scrolling.
- Export of the filtered views: **🎯→ Hunt** adds every register currently
  shown (any view, all filters applied) to the hunt list in one click;
  **📋 Copy** puts the same list on the clipboard (comma-separated).
- All 12 decoded columns everywhere: the Format selector, the column
  emptiness filter, the advanced filter builder, the detail's value filter
  and the detail history table all expose uch, uch±, bcd, uin_le, /10,
  sin_le, sin/10, be, be/10, uin3, uin3/10 (plus auto and raw reply).
- Time charts are zoomable without any plugin: wheel zooms in/out around the
  cursor, drag pans, double-click resets the full range, and visible + / − / reset
  buttons work without a wheel. Zoom uses the same chart-area coordinates as pan
  and no longer depends on a pixel-to-timestamp conversion that could abort silently.
- Per-register detail: CSV field definitions with decoded values, history
  with Excel-like filters on every column, IEEE754 float trials (LE/BE) on
  the last reply, direct 📡 Query ebusd and 📈 Plot. **🔄 Recalculate** reloads
  the CSV/templates and decodes the stored replies again after a configuration
  change, then refreshes the table and chart without writing to the database.
  **💾 Recalculate & save** persists the historical decoded columns and
  `csv_id`/`enum` after confirmation, with a per-row CSV backup in `data/backup/`
  and a single `rowid`-targeted transaction; replies, timestamps and errors are
  preserved.
- 🧪 **Advanced event hunt**: timestamped sessions for tap/heating/setpoint
  events and manual boiler/Expert HD observations; confirmed, stoppable dumps
  with logs; historical correlation across generic decodings, positional `dec`
  and named CSV subfields. Candidates include evidence, equivalent channels,
  plots, Hunt-list addition and persistent confirmed/rejected statuses. The
  analysis never updates `mesures`; scores remain heuristic clues and free-text
  descriptions are not semantically interpreted.

### Fixed on the way to v1.0

- Moving-since date no longer blanks the Registers/Hunt views: it restricts
  only the moving indicators, never the register list or the dead
  classification (also fixed a SQL parameter-order bug that made the window
  collapse to an empty range).
- Range logs in dump summaries now list the single-register ranges too
  (previously only ranges with 2+ registers were shown).
- Hunt charts and Stats charts share the bottom-left area without leaking
  into each other on view switch.
- Hunt registers are deduplicated everywhere: the browser cache is normalized
  (lowercase, unique) and the registers query returns one row per register even
  when its `csv_id` changed over time. Repeated additions no longer duplicate
  chips, table rows, charts or poll reads; existing cached duplicates are
  cleaned automatically on the next page load.

### Requirements

- Python 3 on the dump/viewer machine; ebusd reachable at the address in
  `ebusd.conf.yaml`; no other dependency (standard library only).
- The viewer serves and talks to ebusd from the local machine only; the
  database and hunt list live in `data/`.

### Upgrade notes

- The `mesures` and `hunt` schemas are unchanged. Advanced event hunt creates
  its dedicated `hunt_sessions`, `hunt_events`, `hunt_observations`, `hunt_runs`
  and `hunt_candidates` tables automatically on first use.
- After upgrading, restart `viewer.bat` (server-side Python changed) and
  hard-reload the browser page (Ctrl+F5) so the new `index.html` is used.
