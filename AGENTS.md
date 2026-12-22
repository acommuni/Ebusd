# AGENTS.md — Guide for agents working on this repository

eBUS register audit project (Vaillant/Mira boiler): massive dumping to SQLite,
local web viewer. Read `README.md` before any modification.

## Architecture (to be respected)

```
ebusd.conf.yaml (single config) ─► dump_registres.py ─► data/dump_registres.sqlite (WAL)
                                      │                        │
                                      └──► logs/*.csv          └─► viewer.py (JSON API) ─► viewer/index.html
```

- **ebusd_lib/**: shared package (paths, config, logutil, csvconfig, decoding,  ebusd, dbstore, filters, reglist, views, webserver). `viewer.py` and  `dump_registres.py` are thin entry points; the modules must stay coherent  and single-purpose. Any behavior change must keep the two entry points  working with the same command lines (`python viewer.py`, `python dump_registres.py ...`).- **viewer.py**: entry point of the HTTP server (pure stdlib, `ThreadingHTTPServer`), bound to 127.0.0.1 only.
- **viewer/index.html**: single page, calls `/data` and `/poll`. No framework.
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
4. **Live database**: the dump writes continuously. The viewer opens the database in WAL mode,
   with `timeout`, and does not modify it (except PRAGMA/index at startup).
   Do not serve "hot" copies of the file to the browser.
5. **Config**: every setting (IP, ports, ranges, CSV paths) goes through `ebusd.conf.yaml`.
   The mini-parsers (PS and Python) must handle the same sections: `ebusd`, `viewer`, `csv` (`file`, `templates`), `audit`.
6. **API compatibility**: `viewer/index.html` and `viewer.py` evolve together.
   Any change to `/data` must stay backward compatible or include the page.

## Data schema

Table `mesures` (all columns TEXT):
`register, timestamp, reply, csv_id, enum, nn, ign, uch, uch_signed, bcd,
uin_le, uin_le_div10, sin_le, sin_le_div10, uin_be, uin_be_div10, uin3_le, uin3_le_div10, erreur`

All decoded formats are stored: the "correct" format is chosen at display time.

## ebusd formats (defined in the config CSV)

- Column 7 = register (hex4). Fields: blocks of **6 columns** `(name, part, type, divider, unit, comment)` starting at column 8 (trap: a stride of 5 shifts everything).
- Types (official ebusd doc): `IGN` = **ignored data** (n bytes, never a value); bits are `BI0`-`BI7`; `UCH`/`SCH`/`D1B` (1 byte), `BCD:n` (n bytes, `BCD`=1 byte 0-99, `BCD:2`=2 bytes 0-9999), `PIN` (BCD 2 bytes, **big-endian**, default 2 bytes), `HCD:n` (hex, little-endian), `UIN`/`SIN` (2 bytes little-endian, SIN signed), `ULG`/`SLG` (4 bytes), `D1C` (/2), `FLT` (/1000), `D2B` (/256), `D2C` (/16).
- **BCD/HCD endianness** (source: ebusd test_data.cpp): little-endian — bytes `26 01` → `126`; only `PIN` is big-endian (`12 34` → `1234`). Digit-bearing types (`D1B`, `D1C`, `BI6:2`...): the type regex must accept letters AND digits, otherwise the field is never decoded.
- **Bits**: several `BIx` fields share one byte; a non-bit field that follows starts at the next byte.
- **Mira CSV types covered by `decode_telegram`**: `UCH/SCH/D1B/D1C`, `BCD:n`, `PIN`, `HCD:n`, `UIN/SIN`, `U3N/S3N` (3 bytes, little-endian, S3N signed), `ULG/SLG`, `BI0`-`BI7`, `IGN`. Not covered (displayed empty): time/date types (`HTM`, `VTM`, `TTM`...), strings (`STR`, `HEX`, `HDA`) and big-endian `UIR`/`SIR`. `FLT` (source: datatype.h) is a sign+11-bit-mantissa+4-bit-exponent format `(0.01·m)·2^e`, not a division; not used in the Mira CSV.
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
   (replacement values displayed raw) are intentional;
1. `python viewer.py` starts without exception, creates the indexes, opens the browser;
2. Measurements and Registers views respond (`/data?view=stats`, `view=registres`);
3. a register filter (`Enter` in the field) actually filters;
4. Ctrl+F5 reloads the up-to-date page (Cache-Control: no-store already in place);
5. the dump runs in parallel: check that no WAL blocking/error appears.
