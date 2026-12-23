# AGENTS.md — Guide for agents working on this repository

eBUS register audit project (Vaillant/Mira boiler): massive dumping to SQLite,
local web viewer. Read `README.md` before any modification.

## Architecture (to be respected)

```
ebusd.conf.yaml (single config) ─► dump_registres.py ─► data/dump_registres.sqlite (WAL)
                                      │                        │
                                      └──► logs/*.csv          └─► viewer.py (JSON API) ─► viewer/index.html
```

- **ebusd_lib/**: shared package (paths, config, logutil, csvconfig, decoding,
  ebusd, dbstore, huntadv, filters, reglist, views, webserver). `viewer.py` and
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
   limited to explicit workflows: hunt-list/direct-read actions, confirmed
   historical recalculation with backup, advanced-hunt dedicated tables, and a
   confirmed dump that intentionally inserts new measurements. Never run write
   tests or launch a dump against the real database/bus. Do not serve "hot"
   copies of the file to the browser.
5. **Config**: every setting (IP, ports, ranges, CSV paths) goes through `ebusd.conf.yaml`.
   The mini-parsers (PS and Python) must handle the same sections: `ebusd`, `viewer`, `csv` (`file`, `templates`), `audit`.
6. **API compatibility**: `viewer/index.html` and `viewer.py` evolve together.
   Any change to `/data` must stay backward compatible or include the page.

## Data schema

Table `mesures` (all columns TEXT):
`register, timestamp, reply, csv_id, enum, nn, ign, uch, uch_signed, bcd,
uin_le, uin_le_div10, sin_le, sin_le_div10, uin_be, uin_be_div10, uin3_le, uin3_le_div10, erreur`

All decoded formats are stored: the "correct" format is chosen at display time.

The `hunt` table stores the working register list. Advanced event hunt creates
`hunt_sessions`, `hunt_events`, `hunt_observations`, `hunt_runs` and
`hunt_candidates` on first use. Analysis and candidate validation never update
`mesures`; only a confirmed dump intentionally inserts new measurements.

## Advanced event hunt

- `ebusd_lib/huntadv.py` owns the `ha_*` endpoints, dedicated schema, dump
  process management and heuristic temporal/value correlation.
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
  no shell and write `logs/hunt_dump_<id>_<timestamp>.log`. Tests must mock
  process creation and use a temporary SQLite database, never the real bus/DB.
- Analysis fails closed above 300,000 usable rows instead of sampling.

## ebusd formats (defined in the config CSV)

- Column 7 = register (2 or 4 lowercase hex digits). Fields: blocks of **6 columns** `(name, part, type, divider, unit, comment)` starting at column 8 (trap: a stride of 5 shifts everything). Never zero-pad a short ID: the ebusd read command uses NN=01 for 2 digits and NN=02 for 4 digits (`00` -> `3c20000100`, `0007` -> `3c2000020007`).
- Types (official ebusd doc): `IGN` = **ignored data** (n bytes, never a value); bits are `BI0`-`BI7`; `UCH`/`SCH`/`D1B` (1 byte), `BCD:n` (n bytes, `BCD`=1 byte 0-99, `BCD:2`=2 bytes 0-9999), `PIN` (BCD 2 bytes, **big-endian**, default 2 bytes), `HCD:n` (hex, little-endian), `UIN`/`SIN` (2 bytes little-endian, SIN signed), `ULG`/`SLG` (4 bytes), `D1C` (/2), `FLT` (/1000), `D2B` (/256), `D2C` (/16).
- **BCD/HCD endianness** (source: ebusd test_data.cpp): little-endian — bytes `26 01` → `126`; only `PIN` is big-endian (`12 34` → `1234`). Digit-bearing types (`D1B`, `D1C`, `BI6:2`...): the type regex must accept letters AND digits, otherwise the field is never decoded.
- **Bits**: several `BIx` fields share one byte; any non-bit field that follows, including `IGN`, starts at the next byte.
- **Mira CSV types covered by `decode_telegram`**: `UCH/SCH/D1B/D1C`, `BCD:n`, `PIN`, `HCD:n`, `UIN/SIN`, `U3N/S3N` (3 bytes, little-endian, S3N signed), `ULG/SLG`, `BI0`-`BI7`, `IGN`, `HEX:n` (spaced hex octets), `HTM`/`VTM` (`hh:mm`), `HDA`/`HDA:3` (`dd.mm.yyyy`) and `TTM` (`hh:m0`). Textual fields use positional `dec`, can be the main display value and never produce invented numeric chart points. Not covered (displayed empty): other time/date types, `STR`/`NTS` and big-endian `UIR`/`SIR`. `FLT` (source: datatype.h) is a sign+11-bit-mantissa+4-bit-exponent format `(0.01·m)·2^e`, not a division; not used in the Mira CSV.
- Reference source for the semantics: ebusd `datatype.h` / `datatype.cpp` / `test_data.cpp` (commit 38db2d2): flags `BCD/REV/SIG/IGN/REQ/HCD/EXP`, `NULL_VALUE` = `"-"`, negative divider = reciprocal.
- Divider (ebusd semantics, source: datatype.cpp): `> 1` = division; `< 0` = **multiplication** by -div; in the viewer, only the /10 division is applied at display (project convention), negative multiplications are applied too. ebusd replacement values (e.g. 0xff) are displayed raw, not masked as "-".
- `IGN` is never displayed: look for a value field in the same telegram.
- Templates (`_templates.csv`): name, type, values `0=off;1=on`. A field type can be a template name (e.g. `onoff`).
- Divider: `/10` applied at display; other dividers → display the raw value.
- If the enum key is missing → raw value. The unit is a separate column.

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
   confirmation refusal, dump start/stop, row cap and unchanged `mesures`.
