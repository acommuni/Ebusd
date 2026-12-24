# AGENTS.md — Guide for agents working on this repository

eBUS register audit project (Vaillant/Mira boiler): massive dumping to SQLite,
local web viewer. Read `README.md` before any modification.

## Architecture (to be respected)

```
ebusd.conf.yaml (single config) ─► dump_registres.py ─► data/dump_registres.sqlite (WAL)
                                      │                        │
                                      └──► logs/*.csv          └─► viewer.py (JSON API) ─► viewer/index.html
```

- **ebusd_lib/**: shared package (paths, config, logutil, csvconfig, datatypes, decoding,
  ebusd, dbstore, decodeprefs, dumpsessions, dumpcompare, unitreads, huntadv, filters, reglist,
  views, webserver). `viewer.py` and
  `dump_registres.py` are thin entry points; the modules must stay coherent
  and single-purpose. Any behavior change must keep the two entry points
  working with the same command lines (`python viewer.py`, `python dump_registres.py ...`).
- **viewer.py**: entry point of the HTTP server (pure stdlib, `ThreadingHTTPServer`), bound to 127.0.0.1 only.
- **viewer/index.html**: single page, calls `/data` (including decoded live
  reads with `record=0`); `/poll` remains the legacy raw-text endpoint. No framework.
  Advanced event hunt is implemented in `viewer/hunt_advanced.js`, served by
  `webserver.py` at `/hunt_advanced.js`.
- **dump_registres.py** (Python): read loop through the ebusd TCP, multi-format decoding, batch writes. Options: `--minutes N`, `--csv-only` (CSV registers only), `--exclude-errors`. BAT: `dump_registres.bat`, `dump_csv.bat`. The legacy PS1 is kept as a reference.
- The PowerShell viewer (`archive/powershell/viewer.ps1`) is archived: everything evolves in Python, do not invest in it anymore.

## Mandatory rules

1. **SQL safety**: every query uses `?` placeholders + a parameter tuple.
   Never an f-string interpolating user data into SQL. Filters are
   regex-validated server side (dates, hex patterns, numbers) — columns on a whitelist.
2. **Numbers**: format with invariant culture (decimal point) in any constructed SQL.
   (PowerShell trap: the fr culture produces commas.)
3. **Network safety**: the server stays on localhost. Never add a tunnel,
   a 0.0.0.0 binding or any public exposure.
4. **Live database**: the dump writes continuously. The viewer opens the database in WAL mode
   with `timeout`. Ordinary analysis views do not modify `mesures`. Writes are
   limited to explicit workflows: hunt-list/direct-read actions, explicit
   decoding-preference changes, confirmed historical recalculation with backup,
   advanced-hunt dedicated tables, a confirmed dump that intentionally inserts
   new measurements, and the explicit
   `reimport_sessions.py --apply` workflow (SQLite backup first, existing rows only).
   Never run write tests or launch a dump against the real database/bus. Do not serve
   "hot" copies of the file to the browser. `dumpcompare.py` opens SQLite with
   `mode=ro` and only reconstructs comparison values in memory; it never writes
   measurements, hunt tables or CSV files and never contacts ebusd.
5. **Config**: connection and path settings (IP, ports, ranges, CSV paths) go through `ebusd.conf.yaml`.
   The mini-parsers (PS and Python) must handle the same sections: `ebusd`, `viewer`, `csv` (`file`, `templates`), `audit`.
   Interactive display preferences may use their dedicated SQLite tables, such as `decode_preferences`.
6. **API compatibility**: `viewer/index.html` and `viewer.py` evolve together.
   Any change to `/data` must stay backward compatible or include the page.

## Data schema

Table `mesures` (all decoded columns TEXT):
`register, timestamp, reply, csv_id, enum, nn, ign, uch, uch_signed, bcd,
uin_le, uin_le_div10, sin_le, sin_le_div10, uin_be, uin_be_div10, uin3_le, uin3_le_div10, erreur`.
The Registers view preserves a non-empty stored `csv_id` and falls back to
`csvconfig.CFG_NAME[register]` when the stored value is empty or NULL. This is a
read-only display fallback for old/imported rows; it does not rewrite `mesures`.
Nullable `dump_session_id` and `dump_cycle_id` link new dump measurements to their
launch/action and cycle; legacy measurements and untracked Live/raw-hex reads keep
both NULL. The Measurements API dynamically exposes both IDs plus `cycle_number`
through an optional `dump_cycles` join, with NULL fallbacks on legacy schemas and
no migration during the read. The frontend displays and filters the combined
`session / cycle` column.

`decode_preferences` stores the explicit display-only `IGN:1` generic decoding
option: register `*` is the global Hunt setting and other rows are per-register
exceptions. `ebusd_lib/decodeprefs.py` owns this table and its cache. Reads never
create or migrate the table; only an explicit setter creates it. Registers with
an active definition in `CFG_FMT`, `CFG_FIELDS` or `CFG_NAME` always use their
CSV decoding and reject local exceptions. The option never updates `mesures`.

All decoded formats are stored: the "correct" format is chosen at display time.
`dump_sessions` stores one row per connected script launch or unitary viewer action
(timestamp ID, type, options, source, start/end, status and totals). `dump_cycles`
stores each cycle with its own start/end, status and planned/read/error counts,
linked by `session_id`. `ebusd_lib/dumpsessions.py` owns the idempotent migration
and shared lifecycle. `ebusd_lib/unitreads.py` owns viewer units: direct Query =
`get`, each periodic Hunt round = `hunt_poll`, one-shot Hunt = `hunt_once`, all with
source `viewer` and exactly one cycle. The frontend starts a Hunt unit, performs
sequential linked reads, then closes it in `finally`; final read/error counts come
from actual linked measurements. The Dumps screen performs first-use schema
migration and inactivity reconciliation, but never changes measurement values.
`dump.session_timeout_hours` defaults to 3 and `0` disables expiration. Activity
is the latest session/cycle timestamp or linked measurement; stale running
sessions/cycles become `stopped`, with `ended` set to last activity plus the
timeout. Explicit session closure also closes orphaned running cycles and compatible
linked `hunt_runs`.

`reimport_sessions.py` reconstructs old CSV pairs without contacting ebusd or inserting
measurements. Its default dry-run opens SQLite read-only; `--apply` is required for a
backup, schema migration and per-session transactions. A cycle starts on a numeric
register decrease only when that exact register was already seen in the same success
CSV, which filters audit-range transitions. Successful matching is one-to-one by
register, timestamp and reply only, using `rowid` order for duplicates; decoded
columns and `erreur` do not participate. Errors use register/timestamp/error text.
`reimport_sessions.bat` forwards arguments unchanged and remains a dry-run without
`--apply`. Missing/already-linked rows and ambiguous errors block by default;
`--allow-missing`, `--allow-ambiguous` and
`--allow-running` are explicit partial/override workflows, not defaults. Reimported
sessions use type `reimport`, source `script`, deterministic filename-based IDs and a
`reimport:<filename>` options marker for idempotence. `done` means reconstructed, not
that the original dump exited cleanly. Tests must use synthetic temporary CSV/SQLite
files only.

`ebusd_lib/dumpcompare.py` owns `ha_compare_sessions` / `ha_compare`. It lists all
dump types and compares 2 to 8 cycles, sorted chronologically, with one dynamic
cell per cycle. The optional `dump_type` filter applies before the 500-session
limit. Running, stopped, error, empty and partially read cycles expose `issues`
and `incomplete`, remain selectable and produce comparison warnings. Tracked
cycles use their own status and counters, never their parent session's status:
completed earlier cycles stay complete while the session and a later cycle are
running. Multiple cycles from one session are independent columns. `mode=relations` accepts 1 to 32
JSON pairwise checks (`left`, `op`, `right`, with `op` = `=` or `<>`) between the
selected `cycle_ids`. It forces `format=reply` and evaluates the last raw reply per
register, returns `passed` as true/false/null and actual `=`/`<>`, and sorts failed
rows first. Missing sides are null/undetermined and replies compare as normalized
text. `passed_only` defaults to true and filters to rows where every relation is
true before pagination; `passed_only=0` restores all rows. The response keeps
`total_all` and `counts_all` alongside the filtered totals. The UI hides the decoding selector in relations mode and restores the saved
table format afterwards. The default `mode=table` preserves all decoding choices
and the dynamic table.
`cycle_ids` uses `session_ID:cycle_number` keys; legacy `session_ids` selections
expand to all their cycles. A session without cycle tracking becomes one virtual
cycle. Null cycle links are attributable only when the session has one cycle;
other unassigned measurements are excluded with a warning. The last reading of
each register/decoding is compared; distinct readings inside a cycle and missing
cells are explicit, and missing values are not changes. `auto` selects one preferred
channel per register, `all` keeps every channel and `reply` compares raw telegrams.
Statuses are `changed`, `stable`, `variable`, `partial` and `single`; numeric deltas
use first/last present readings. Each row also exposes `value_groups` (`value`,
`count`, zero-based `dumps`, now cycle indexes) so the UI can state patterns such
as two identical last values and one different cycle. Values are rebuilt from raw
replies with current CSV definitions. Value reads use a read-only connection after
`dumpsessions` reconciles inactive statuses; measurement values are never changed.
Running sessions/cycles are excluded, results are paginated and more than 300,000
selected measurements fails closed. Register filters apply to the result, not the
SQL row budget. Tests use synthetic temporary databases only.

The `hunt` table stores the working register list. The browser's shared
`huntAddButton` / `huntAddFromView` / `huntAddRegister` actions add one register
from Measurements, Registers, Detail, Live, Stats never-read registers, value
search, advanced-hunt candidates and dump comparison. They canonicalize and
deduplicate IDs, track pending buttons, await the existing `hunt_add` API before
updating localStorage, and synchronize every visible button through
`huntRenderChips()`. The bulk toolbar action remains separate. Advanced event hunt creates
`hunt_sessions`, `hunt_events`, `hunt_observations`, `hunt_runs` and
`hunt_candidates` on first use. `hunt_runs` also stores `dump_session_id`,
`dump_date` and `date_source` (`script` or `manual`). Analysis and candidate
validation never update `mesures`; only a confirmed dump intentionally inserts
new measurements.

## Advanced event hunt

- `ebusd_lib/huntadv.py` owns the advanced-hunt session/event/observation endpoints,
  dedicated schema, dump process management and heuristic temporal/value correlation.
  `ebusd_lib/dumpcompare.py` separately owns the `ha_compare*` endpoints and their
  read-only value queries. Hunt status refreshes apply the same inactivity
  reconciliation, including after a viewer restart. Explicit Hunt dump stops and
  process exits also close a still-running linked dump session and its cycles;
  abnormal exits preserve the Hunt error but mark the orphaned dump `stopped`.
- Event types are structured (`tap_open`, `tap_open_second`, `tap_close`,
  `heating_on`, `heating_off`, `setpoint`, `note`); free descriptions are
  evidence for the user, not NLP input.
- Analysis scans generic decoded columns, positional `dec` and named CSV
  subfields. It uses robust before/after medians, repeated-event coverage,
  opposite open/close directions and numeric/enum observations. Known
  incompatible units reject a match. Scores are clues, not automatic proof.
- Every candidate exposes a register/channel assessment, a potential measurement
  hypothesis and a CSV configuration. Existing definitions report their exact
  source row and field block; generic supported decodings produce copyable draft rows using the
  captured payload lengths and sample reply. Ambiguous/unsupported formats stay
  `manual`. This enrichment never writes the CSV or `mesures`; observation labels
  are reused verbatim, not interpreted by NLP.
- Dump start/stop requires `confirm=1` in the UI and server. Subprocesses use
  no shell, receive `--tracking-source advanced-hunt --hunt-run-id <id>` and
  write `logs/hunt_dump_<id>_<timestamp>.log`. The script supplies the dump date
  and session link; a manual date creates a non-controllable `manual` run. Tests
  must mock process creation and use a temporary SQLite database, never the real bus/DB.
- Analysis fails closed above 300,000 usable rows instead of sampling.

## ebusd formats (defined in the config CSV)

- Column 7 = register (2 or 4 lowercase hex digits). Fields: blocks of **6 columns** `(name, part, type, divider, unit, comment)` starting at column 8 (trap: a stride of 5 shifts everything). Never zero-pad a short ID: the ebusd read command uses NN=01 for 2 digits and NN=02 for 4 digits (`00` -> `3c20000100`, `0007` -> `3c2000020007`).
- Types (official ebusd doc): `IGN` = **ignored data** (n bytes, never a value); bits are `BI0`-`BI7`; `UCH`/`SCH`/`D1B` (1 byte), `BCD:n` (n bytes, `BCD`=1 byte 0-99, `BCD:2`=2 bytes 0-9999), `PIN` (BCD 2 bytes, **big-endian**, default 2 bytes), `HCD:n` (hex, little-endian), `UIN`/`SIN` (2 bytes little-endian, SIN signed), `ULG`/`SLG` (4 bytes), `D1C` (/2), `FLT` (/1000), `D2B` (/256), `D2C` (/16).
- **BCD/HCD endianness** (source: ebusd test_data.cpp): little-endian — bytes `26 01` → `126`; only `PIN` is big-endian (`12 34` → `1234`). Digit-bearing types (`D1B`, `D1C`, `BI6:2`...): the type regex must accept letters AND digits, otherwise the field is never decoded.
- `6147` / `dhw.dhw_real_temp` uses `IGN:1 + UIN/10` in the active custom CSV. Thus `03016400` skips the status byte, reads `64 00` as little-endian 100 and displays 10 °C; the generic BE column value 25600 is not the main interpretation.
- **Optional generic `IGN:1` display**: for registers without any active CSV
  definition, the global Hunt setting or a per-register Detail exception makes
  `decode_dump(..., ignore_first=True)` skip the first payload byte for every
  generic conversion, exactly like positional `IGN:1 + value`. Thus `03013403`
  gives `UCH = 52` and `UIN_LE = 820`. This is display-only and does not alter
  stored columns, positional CSV fields, value search or dump comparison.
- **Definition priority**: when several active CSV rows share a register, an exact `r` row wins over earlier or later `b`, `w` and other rows, including its fields, format and `CFG_LINES` source, plus its fallback name when defined. The first exact `r` wins among duplicates. Numbered `r1`...`r9` variants and registers without an exact `r` retain the historical first-row order.
- **Broadcast-only right-aligned fallback**: if the selected active definition is `b` and no `r`, `r1`...`r9` definition exists, the main fixed-width numeric field may be decoded from the right when its normal offset is zero and the complete `NN + payload` contains exactly `field size + 1` payload bytes. Allowed bases: `UCH`, `SCH`, `D1B`, `D1C`, `UIN`, `SIN`, `U3N`, `S3N`, `ULG`, `SLG`, `FLT`, `D2B`, `D2C`; exclude BCD/HCD/PIN, text, bits and IGN. Example: broadcast-only `UIN/10` with `03013403` displays 82 °C. Only the main field changes and is marked `right_aligned`; raw SQL columns, mismatch checks against those columns, other subfields, multi-value telegrams and calls without `reg` remain unchanged. Never add CSV `IGN` lines for this fallback.
- **Bits**: several `BIx` fields share one byte; any non-bit field that follows, including `IGN`, starts at the next byte.
- **Central builtin conversions**: `ebusd_lib/datatypes.py` is the pure-stdlib registry inspired by john30 `DataTypeList`/`NumberDataType`. Fixed-length positional CSV value conversions use `decode_spec(..., convention="project")`; NN extraction, IGN/bit alignment, CSV dividers and enums remain in `decoding.py`/`csvconfig.py`. Numeric, BCD/HCD, bit, string and date/time families share this registry. Numeric types without a historical raw SQL column, including `UIR`, `SIR`, `FLT` and `EXP`, must keep `col="dec"` so positional decoding and main-format selection still work. Generic `decode_dump` columns and advanced-hunt candidate mappings keep their separate dump-specific conventions, so do not claim that every decoding path is centralized. The contributed `TEM_P` type is context-dependent and is not in the builtin catalog.
- **`UIN`/`UIR` and floats**: `UIN` is always unsigned 2-byte little-endian, `UIR` is unsigned 2-byte big-endian. CSV dividers change scale and IGN/bit fields change position, not the base conversion. Generic stored `uin_le`/`uin_be` columns are separate fixed-position dump interpretations. `FLT`/`FLR` are signed 16-bit integers divided by 1000, little/big-endian. `EXP`/`EXR` are IEEE754 binary32 little/big-endian. The sign+11-bit-mantissa+4-bit-exponent `(0.01·m)·2^e` note applies only to the KNX `uint16ToFloat` helper, never to `FLT`.
- **Outils conversion API**: `view=datatypes` returns the catalog and examples; `view=convert` accepts `hex`, `mode=auto|payload`, `offset`, `ignore_first=0|1`, `length=default|*|1..31`, `convention=john30|project` and optional `test_div`. `ignore_first` adds 1 to the offset after NN removal and returns the effective offset plus an `ignore_first` flag. The global length applies to `STR`, `NTS`, `HEX`, `IGN` and `BCD` rows and variants; `BCD:*` is an explicit converter extension that materializes the remaining width. Results retain `catalog_type` and expose the effective `type`, plus `length_override`. The UI **Ajuster sur Exemple** option computes payload NN minus offset and IGN:1 without disabling IGN. Both return before preferences, filters, SQLite or ebusd access. Auto expects a complete `NN + payload`; payload mode treats every byte as data. Example: `03013403`, offset 1 gives `UCH=52`, `UIN=820`, `UIR=13315`. john30 strict mode masks replacements as `-` and rejects invalid values; project mode preserves historical raw replacements and permissive BCD. Each catalog row has an official or explicitly adapted `test_data.cpp` example. The UI button fills the input and converts immediately. **Masquer les conversions en erreur** is a UI-only filter over the retained results: toggling it must not call `view=convert`, and the status reports visible and hidden row counts.
- **Register Detail CSV source**: `view=detail` returns `csv_line`, the exact selected active source row from `csvconfig.CFG_LINES` for the register, or an empty string. **📄 Voir la ligne CSV** toggles this escaped raw row in the UI and must remain available when the register has no measurements. The generic **Ignorer le 1er octet** preference never overrides an active positional CSV definition; CSV `IGN:n` fields themselves are handled by `decode_telegram()`.
- **Register Detail full raw reply**: the UI shows a wrapped, escaped **Reply brute complète** block for the latest displayed measurement above the wide history table. It must contain the complete `reply`, including every byte of multi-value telegrams, without truncation or a fixed-height scroll area; the history table remains unchanged.
- **Temporary test divisor**: `view=detail` and `view=serie` accept an optional request-scoped `test_div` (finite, strictly positive; invalid/empty values mean 1). It applies an additional division after the current CSV/generic decoding to numeric `val_dec`, generic value columns, CSV field values and `_subs`; `reply`, timestamps, `nn`, `ign`, units, text and enum labels must remain unchanged. Detail filters run after this display transform. Dec series omit enum maps while a test is active. The browser keeps `testDivisors` only in page memory, never localStorage/CSV/SQLite, sends the parameter on every detail/series reload, and divides new Hunt live points once in `divideTestValue()` because historical points already arrive divided. `/1` or a page reload restores normal values. Hunt grouping/signature includes the divisor and titles/legends show `test /…`. The same compact control is visible in every Hunt list chip and in the format column; `renderRegs()` refreshes the chips so both copies always show the current memory-only value.
- **Outils temporary test divisor**: `view=convert` accepts the same optional,
  finite, strictly positive request-scoped `test_div`, applied after `convert_all()`.
  Only numeric `number` and `bits` results are divided; `raw_value`, offsets, sizes,
  errors, official examples, strings (including numeric-looking HEX), dates/times,
  weekday labels and strict replacements remain unchanged. The browser's independent
  `toolTestDivisor` is memory-only, sends the parameter on every conversion and
  restores unscaled results with `/1` or a reload. Repeated requests never divide
  cumulatively and the pure endpoint still returns before preferences, SQLite, CSV
  or ebusd access. Synthetic regressions live in `ConversionTestDivisorTests`.
- **Hunt chart time synchronization**: the **Sync graphes** checkbox makes every Hunt time chart share one absolute x range. Wheel zoom, drag pan, +/− buttons and reset must propagate through `applyTimeChartRange()` without another API call. `huntTimeSyncRange = null` means the automatic union of all chart ranges and follows new poll points; a manual range stays fixed until reset. Rebuilds must reapply the shared range, and the checkbox preference persists in localStorage. Propagation reads the visible checkbox through `huntTimeSyncIsEnabled()` and recognizes Hunt charts by their group, array membership or `#huntCharts` DOM container, so a rebuilt chart cannot silently fall back to independent navigation. The checkbox defaults to checked when `huntTimeSync` is absent; a saved `0` remains an explicit opt-out. `huntAlignChartAreas()` re-measures every natural Hunt Y-axis width and applies the maximum through `huntYAxisFit()`, aligning plot starts even for long enum labels without truncating them or changing other charts. Other time charts keep independent navigation.
- Reference source for the semantics: ebusd `datatype.h` / `datatype.cpp` / `test_data.cpp` (commit 38db2d2): flags `BCD/REV/SIG/IGN/REQ/HCD/EXP`, `NULL_VALUE` = `"-"`, negative divider = reciprocal.
- Divider (ebusd semantics, source: datatype.cpp): `> 1` = division; `< 0` = **multiplication** by -div. Positional CSV decoding applies the CSV divider after the type's own builtin divider. Generic stored `*_div10` columns keep their separate dump convention. In the Outils/project convention, ebusd replacement values (e.g. 0xff) are displayed raw, not masked as "-"; the john30-strict convention displays "-".
- `IGN` is never displayed: look for a value field in the same telegram.
- Templates (`_templates.csv`): name, type, values `0=off;1=on`. A field type can be a template name (e.g. `onoff`).
- Divider: positional CSV dividers are applied after the builtin type conversion; generic raw columns retain their historical fixed-position meanings.
- If the enum key is missing → raw value. The unit is a separate column. On an enum chart y axis, show exactly the sorted unique values present in the data, with `autoSkip = false`; use `afterBuildTicks` rather than `stepSize` so intermediate unused values are not invented. Unknown values keep their numeric label. Shared Hunt axes use enum labels only when all grouped registers have identical maps.

## Logging

`viewer.py` logs to the console AND `logs/viewer.log` (through `log()`):
series traces, live reads, active filters. Use `log()` for any useful event.

## Test before delivering

0. `test_decode.bat`: decoding test suite (vectors taken from ebusd `test_data.cpp`,
   commit 38db2d2). Must print `0 failure`; the "documented gaps"
   (replacement values displayed raw) are intentional. Also run
   `test_viewer_compat.bat` for short IDs, `HEX:12`, date/time fields, views
   and live reads: temporary CSV/SQLite and mocked sockets only, never the
   real database, CSV or bus;
1. `python viewer.py` starts without exception, creates the indexes, opens the browser;
2. Measurements and Registers views respond (`/data?view=stats`, `view=registres`);
3. a register filter (`Enter` in the field) actually filters;
4. Ctrl+F5 reloads the up-to-date page (Cache-Control: no-store already in place);
5. the dump runs in parallel: check that no WAL blocking/error appears;
6. advanced-hunt tests use synthetic data/a temporary database and mocked
   subprocesses: events, observations, units, correlation, candidate persistence,
   confirmation refusal, dump start/stop, row cap and unchanged `mesures`;
7. `test_dumpsessions.py` uses temporary databases and mocked bus reads only:
   migration/idempotence, legacy NULL links, session/cycle totals, batch measurement
   links, type/options, direct `get`, periodic/one-shot Hunt API lifecycle, linked
   measures, error counts, exact timeout boundary, recent activity, zero-timeout
   disable, orphaned-cycle closure and untracked Live reads; advanced-hunt tests
   also cover script tracking arguments, linked explicit stops, abnormal process
   exits, viewer-restart expiration and manual dates.
8. `python test_reimport_sessions.py` covers cycle/range discrimination, duplicate
   matching, date/register/reply-only matching, unchanged measurement counts,
   missing rows, ambiguous errors, dry-run, apply, backup and idempotence
   on synthetic temporary CSV/SQLite files only. Never point its tests or a dry-run
   at the real database during development; a real import requires separate, explicit
   user execution with `--apply` after report review.
9. `python test_dumpcompare.py` covers all dump types, server-side type filtering
   before the session limit, same-session and legacy cycles, running/empty/partial
   incomplete warnings, pairwise `=`/`<>` relations, false/missing/validation cases,
   stable/changed/missing/within-cycle/text values, automatic/raw decodings, scopes,
   filters, pagination, frontend cycle/relation selection and read-only enforcement
   on synthetic temporary SQLite files. Also run `node --check
   viewer/hunt_advanced.js` when Node is available and exercise the dynamic table
   and relation results with at least two fake cycles. Never use the real database for tests.
10. `python test_datatypes.py` covers official john30 numeric/date/time/text/bit
    vectors, strict versus project replacements, NN/payload offsets, every catalog
    example, positional CSV numeric types without raw columns and the pure conversion
    endpoints with database access mocked to fail.
    Also run it with `test_decode.py`, `test_decodeprefs.py`,
    `test_viewer_compat.py`, `test_dumpsessions.py`, `test_dumpcompare.py` and
    `test_huntadv.py`, always on synthetic inputs only.
11. `python test_huntadd.py` covers canonical/idempotent Hunt adds, invalid IDs,
    unchanged `mesures` and the presence of the shared action in every register
    view, plus scrollable Hunt table/chip containers. API tests use temporary
    SQLite only. Its behavioral sync test runs `test_hunt_time_sync.js` with fake
    charts and different/changing Y-axis widths when Node is available; the script reads the real viewer HTML but never
    opens a browser, database, CSV or bus. Also run `node --check` on the inline
    viewer script and `viewer/hunt_advanced.js`, and exercise one add from
    Measurements and one from Registers with a mocked API.
