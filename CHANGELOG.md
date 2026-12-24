# Changelog

## Unreleased

- Detail and Hunt charts now offer a temporary **test / …** divisor per register.
  In Hunt, the synchronized control is visible directly in every list chip as well
  as in the format column, without horizontal scrolling. For example, `/60` applies an additional division to every numeric decoded
  value, including generic columns of unknown registers and all fields of a
  multi-value telegram. Detail filters and historical/main/Hunt series use the
  same request-scoped `test_div`; new Hunt live points are divided once in the
  browser. Text (including numeric-looking text), enum labels, units, replies
  and metadata stay unchanged. Nothing is persisted to localStorage, CSV or
  SQLite. `/1` or a page reload
  disables the test. Added synthetic backend and frontend source regressions.
- Outils now has its own temporary **test / …** divisor for converted values.
  It applies after the builtin decoding to numeric and bit results, while raw
  values, numeric-looking text, dates/times, labels, errors and official examples
  remain unchanged. The request-scoped `view=convert` parameter is memory-only in
  the browser, with `/1` or reload restoring normal results and no cumulative
  division. Added pure synthetic API regressions and frontend source checks.
- Register Detail now shows the complete raw reply of the latest displayed
  measurement in a wrapped block above the history. Long multi-value telegrams
  remain fully visible instead of being hidden by the wide, non-wrapping history
  table. The reply is HTML-escaped and the stored data/decoding are unchanged.
  Added a frontend source regression.
- Enum chart y axes now show exactly the sorted unique values present in the
  data, with every tick displayed. Known values use their enum label and unknown
  values keep their number; intermediate values absent from the data are no
  longer invented by a fixed numeric step. Shared Hunt axes still require the
  same enum map for every grouped register. Added frontend source regressions.
- When a register has several active CSV definitions, an exact `r` row now takes
  priority over earlier or later `b`, `w` and other rows. Its fields, display
  format and Detail source line are selected together, plus the fallback name
  when the `r` row defines one. The first
  exact `r` wins among duplicates; numbered `r1`...`r9` variants and registers
  without an exact `r` retain the historical file order. Added synthetic
  priority and decoding regressions.
- Corrected the active CSV definition of `c04b` / `boiler.boiler_status` to
  `IGN:1 + boiler_status`, restoring the ignored status byte before template
  decoding in `mira_c_green_custom.csv`. The active `boiler_status` template now
  uses `BCD` (one byte, equivalent to `BCD:1` for its length). Added a synthetic
  regression test proving that Detail Recalculate reloads changed template types
  from `BCD:2` to `BCD:1`.
- Register Detail now has a **📄 Voir la ligne CSV** button for every register
  with an active CSV definition, including registers without measurements. The
  detail API returns the exact selected active source row from `CFG_LINES` as
  `csv_line`, and the UI displays it escaped in a collapsible block. Added
  synthetic API and frontend source regression tests.
- Hunt **Sync graphes** is now enabled by default when no preference has been
  saved; an explicit saved opt-out is still respected. Every Hunt plot area now
  uses the widest natural Y-axis width in the group, so numeric and enum scales
  start at the same horizontal pixel without truncating labels, while all charts
  retain the same absolute time range. Added fake-chart behavioral coverage for
  different and changing axis widths plus frontend source regressions.
- Fixed **Sync graphes** propagation when the checkbox state or a rebuilt Hunt
  chart disagreed with the internal chart marker. Zoom and pan now use the visible
  checkbox and `#huntCharts` membership, include the triggering chart, and leave
  the main chart independent. Added source regression coverage and a behavioral
  test with fake charts.
- Added **Sync graphes** to the Hunt charts. When enabled, every group shares the
  same time range and wheel zoom, drag panning, +/− buttons and reset on one chart
  apply to all. Automatic mode follows the union of all histories during polling;
  a manual shared window remains fixed until reset. The preference is persisted
  in the browser. Added frontend source regression coverage.

## v1.1 (2026-12-24)

- Added **🧰 Outils**, a read-only builtin data-type converter. It accepts complete
  `NN + payload` hex or a raw payload plus offset, displays every john30 catalog
  interpretation with byte range, raw value, errors and an **Exemple** button using
  official `test_data.cpp` vectors or labelled adaptations. Detail can open its latest
  reply directly in Outils. The pure `view=datatypes` and `view=convert` endpoints
  return before SQLite/ebusd access. Strict john30 and historical project conventions
  are both available. An **Ignorer le 1er octet du payload (IGN:1)** checkbox adds 1
  to the offset after NN removal, including for `NN=02`; results use a dedicated
  scrollable pane. Added a global length selector for `STR`, `NTS`, `HEX`, `IGN`
  and `BCD`, including `*` and the converter extension `BCD:*`. **Ajuster sur
  Exemple** automatically uses the payload size remaining after offset and IGN:1
  while keeping IGN enabled. **Masquer les conversions en erreur** filters error
  rows in the UI without another API call and reports the visible/hidden counts.
- Centralized fixed-length positional CSV value conversions in the new pure-stdlib
  `ebusd_lib/datatypes.py` registry, while NN/IGN/bit alignment and CSV dividers remain
  in the positional decoder. Generic dump columns and advanced-hunt mappings retain
  their separate conventions. `UIN` remains unsigned little-endian and `UIR` big-endian;
  `FLT`/`FLR` are signed fixed-point /1000 and `EXP`/`EXR` IEEE754 binary32. Removed the
  duplicate JavaScript generic/IEEE754 decoders. Added official-vector, replacement,
  offset, catalog-example and no-database endpoint tests; numeric CSV types without a
  historical raw column now use positional `dec` decoding, including `UIR` and `SIR`.
  Corrected two HDA test vectors to use hexadecimal `0x0c` for December.
- Added a persistent **Ignorer le 1er octet** display option for registers without
  an active CSV definition. The global Hunt checkbox and per-register Detail
  exceptions (including **Auto**) recalculate generic values like positional
  `IGN:1`, so `03013403` gives `UCH = 52` and `UIN_LE = 820`. Tables, Detail,
  charts and Live/Hunt reads use the option; stored measurements, value search
  and dump comparisons remain unchanged. Preferences live in the dedicated
  `decode_preferences` table, created only by an explicit setting change. Added
  synthetic decoding, persistence, CSV-guard, view and database-preservation tests.
- Added a guarded right-aligned fallback for the main numeric field of registers
  defined only by broadcast (`b`), with no `r`/`r1`...`r9` definition. It requires
  offset zero and a complete reply containing exactly one extra payload byte.
  For example, broadcast-only `UIN/10` decodes `03013403` as 82 °C. Raw columns,
  subfields, multi-value telegrams and ordinary left-to-right decoding remain
  unchanged. Added synthetic loader, signed-value, divider, guard-rail and view
  regression tests.
- Corrected the active CSV definition of `6147` / `dhw.dhw_real_temp` to
  `IGN:1 + UIN/10`. The reply `03016400` now decodes positionally as 100 in
  little-endian UIN, displayed as 10 °C, instead of reading misaligned bytes or
  selecting the big-endian interpretation. Added a synthetic CSV/database
  regression test covering the loader, raw columns and displayed value.
- Comparison tables now use bounded, column-specific widths. Cycle headers are
  compacted to two lines, and relation headers show two lines per cycle with the
  operator between them, reducing excessive horizontal expansion.
- Pairwise-relation results now show only rows where every relation is true by
  default. The **Toutes les relations vraies** checkbox can reveal failures and
  undetermined rows. Filtering runs on the server before pagination, with filtered
  and unfiltered totals. Added synthetic default, opt-out, pagination and frontend
  regression tests.
- Fixed dump comparison cycle statuses: a running or stopped parent session no
  longer marks earlier completed cycles as incomplete. Only the affected cycle
  is flagged, while the session remains incomplete. Added a synthetic regression
  test with a completed first cycle and a running, partial second cycle.
- Dump comparison now offers an explicit pairwise-relation mode alongside the
  dynamic table. Users can build up to 32 checks such as `A = B` and `A <> C` from
  2 to 8 selected cycles. Relations always use the last raw reply per register;
  the decoding selector is hidden and the saved table format is restored afterwards.
  Each row reports true, false or undetermined per relation, with both replies and
  the actual operator. Missing values are undetermined and failures sort first. Added synthetic relation, missing-value, validation and
  frontend tests.
- Dump comparison now has a server-side type filter applied before the 500-session
  limit, preventing newer Hunt polls from hiding older `full` dumps. Selections
  survive type changes. Running, stopped, error, empty and partially read cycles
  are labelled as incomplete but remain selectable, with planned/read counts and
  comparison warnings. Added synthetic filter, empty/running/partial-cycle and
  frontend regression tests.
- The Hunt table and Hunt-list register chips now have bounded, vertically
  scrollable areas. Long lists remain fully reachable without pushing the filter
  and polling controls out of the fixed-height viewer. Added a viewer source
  regression test.
- The Registers view now falls back to the active CSV configuration when a
  measurement has an empty or NULL `csv_id`. This restores names such as `0011`
  / `dhw.dhw_withdrawal` on old or imported rows without rewriting the database;
  non-empty historical names remain authoritative. Added a synthetic regression test.
- Dump comparison now accepts every dump type at cycle granularity. The selector
  lists individual cycles, allows several cycles from one session and compares 2
  to 8 cycles in chronological columns. `cycle_ids` uses `session_ID:cycle_number`
  keys; legacy session selections expand to their cycles, while sessions without
  cycle tracking remain comparable as one virtual cycle. Unattributable measurements
  in multi-cycle sessions are excluded explicitly. Added synthetic multi-type,
  same-session, legacy fallback, validation and frontend source tests.
- Measurements now display and filter the full dump session ID and cycle number
  alongside each linked value. Legacy measurements remain blank, and the read-only
  view supports old databases without tracking columns. Added linked-measurement
  and legacy-schema synthetic tests.
- Added `reimport_sessions.bat`, with read-only dry-run by default and unchanged
  argument forwarding. Successful reimport matching now relies only on
  timestamp/register/reply, even when `erreur` or decoded columns differ. The
  import only adds session/cycle links to existing measurements, never duplicate
  measurement rows. Added synthetic key, unchanged-data and rerun tests.
- Multi-dump comparison now exposes and displays groups of identical last values.
  A majority plus one outlier is stated explicitly, for example `2 valeurs
  identiques (1) · 1 différente (2, dump 3)`; other changed distributions show
  their count/value groups. Added synthetic coverage for the `1, 1, 2` case.
- Running dump sessions left behind by a kill, crash or viewer restart are now
  reconciled as `stopped` after 3 hours without session, cycle or measurement
  activity. `dump.session_timeout_hours` configures the delay and `0` disables it.
  Expiration closes running cycles and compatible linked advanced-hunt runs,
  preserves every measurement and timestamps the end at last activity plus the
  timeout. Dumps, comparison and advanced-hunt status refreshes trigger the
  reconciliation. Explicit stops and observed process exits also close orphaned
  cycles; abnormal exits preserve the Hunt error but mark the orphaned dump
  `stopped`. Added synthetic boundary, activity, disable, restart, linked-run,
  process-exit and comparison tests.
- A register can now be added individually to the Hunt list from Measurements,
  Registers, Detail, Live, Stats never-read registers, numeric value search,
  advanced-hunt candidates and multi-dump comparison. The shared browser action
  canonicalizes/deduplicates IDs, tracks pending requests, waits for the existing
  SQLite `hunt_add` API before updating local state and synchronizes every visible
  button to an already-added state. Added synthetic API/source tests and wrappers.
- Advanced Hunt can now compare 2 to 8 finished dumps in a Registers-like table
  with one chronological column per dump. Auto/all/raw decodings, scope/register
  filters, variations-only mode and pagination help find changed values. Cells show
  last value, timestamp, read/distinct counts and missing readings; statuses separate
  between-dump changes, stable values, within-dump variation and partial data.
  Comparison recalculates current CSV decodings in memory through a read-only SQLite
  connection, excludes running dumps, never contacts ebusd and never writes measurements.
  Added `ebusd_lib/dumpcompare.py`, synthetic tests and packaging/documentation.
- Fixed invalid line continuations in `test_huntadv.py` so the test module compiles.
- Added `reimport_sessions.py` to reconstruct historical dump sessions/cycles from
  existing success/error CSV pairs and link matching SQLite measurements without
  inserting rows or contacting ebusd. A repeated register after a numeric decrease
  starts a cycle, avoiding false cycles at audit-range transitions. Dry-run is the
  default; `--apply` requires explicit execution, creates a SQLite backup and uses
  per-session transactions. Missing/already-linked rows and ambiguous errors block
  by default, deterministic IDs/options make reruns idempotent, and reconstructed
  sessions use type `reimport`. Added synthetic tests and packaging/documentation.
- Connected dump launches and every cycle are now recorded in `dump_sessions` / `dump_cycles`,
  with type, options, start/end, status, planned/read/error counts and links from
  new measurements. A direct register Query creates a `get` session; each basic-Hunt
  round creates `hunt_poll` or `hunt_once`, with source `viewer`, one cycle and linked
  measurements. Legacy measurements and untracked Live/raw-hex reads keep NULL links.
  The Dumps viewer screen lists sessions and their cycles; advanced-hunt dumps carry
  their script date automatically and accept a manually entered dump date.
- Register detail now completes missing generic conversions from raw replies in
  read-only mode and adds `SIN BE` / `SIN BE/10` columns and filters. Empty
  `UIN3` columns are hidden in this view only; database data and other views are
  unchanged. Added synthetic decoding, filtering and read-only regression tests.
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
