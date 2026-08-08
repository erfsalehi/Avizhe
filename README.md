# Datalogger Report

A local web app for turning datalogger exports into a range-filtered report:
**min, max, average, MKT**, charts, and an Excel export in the `CapsulStore Edited 3` layout.

## Running it

```bash
powershell -ExecutionPolicy Bypass -File run.ps1
```

Or double-click `run.bat`. The first run creates a `.venv` and installs dependencies;
after that it starts in a second or two and opens <http://127.0.0.1:8765>.

Nothing leaves the machine — the app binds to localhost and the front end has no
external dependencies (the charts are drawn by hand on a canvas), so it works offline.

## Using it

1. **Drop files** into the left panel. Several at once is fine; each becomes one logger.
2. **Rename** a logger by clicking its name, or untick it to leave it out of the report.
3. **Set the range** with the From/To boxes or the quick-range buttons, then **Show data**.
4. **Export Excel** writes the workbook for the range currently on screen.

Loaded files are remembered across restarts (parsed copies live in `data/parsed`).
"Remove all" clears them.

### Limits and excursions

Each logger card has a **Limits °C** low/high pair. Readings outside the band are
counted as `Excursions` in the stats table, highlighted in the exported workbook, and
drawn as a green band on the chart when every selected logger shares the same band.

TDL exports declare their own limits (`Limit values 15.0/30.0`) and are prefilled.
Others start blank — fill them in to get excursion counts.

Note the `device …°C` tag is *not* a limit: it is the min/max the device recorded over
its whole memory, which is why it is kept separate from the alarm band.

## Supported files

All three shapes are auto-detected regardless of the extension, since these exports are
routinely named `.xls` whatever they actually contain:

| Shape | Example | Notes |
| --- | --- | --- |
| Tab/comma separated text | `1.xls` | `Number/Date/Time/Temperature/Humidity/Dew` header, then two rows of device min/max |
| BIFF `.xls` workbook | `TDL02.xls` | Instrument metadata block, then an `id / Date/time / <channel>` table |
| `.xlsx` / `.csv` | — | Any sheet with a date column plus recognisable channel columns |

Channels are matched on the column header and its unit, so `no name [°C]`, `Temperature`,
`ch1[%rF]` and `ch3[°Ctd]` all land in the right place. Temperature-only loggers are fine —
the humidity columns are simply left empty.

## MKT

Mean kinetic temperature uses the same convention as the reference workbook:

```
MKT = (ΔH/R) / -ln( mean( exp( -(ΔH/R) / T_K ) ) ) - 273.15
```

with `ΔH/R = 10000 K` (ΔH = 83.144 kJ/mol), computed over **every** reading in the window.

The exported `Sheet2` keeps the two helper columns from the original — `Temp Kelvin`
(`=SUM(C3,273.15)`) and `exp.` (`=EXP((-10000/D3))`) — plus live `MIN`/`MAX`/`AVERAGE`/`MKT`
formulas, so the numbers can be re-checked inside Excel rather than taken on trust.

> **A note on the reference file.** In `CapsulStore Edited 3.xlsx`, `Sheet2` rows 8–16 have
> the `Temp Kelvin` column overwritten with humidity values (48.3, 48.1, …) instead of the
> `=SUM(C8,273.15)` formula. `exp.` then evaluates to ~1e-90 for those rows and drags the
> result down, so that sheet reports **MKT = 11.90 °C** where the correct answer for the
> same 14 readings is **20.89 °C**. This app computes it correctly.

## Exported workbook

| Sheet | Contents |
| --- | --- |
| `Summary` | One row per logger per channel: readings, min, max, average, MKT, when the extremes occurred, limits, excursions |
| `Sheet1` | Every reading, untrimmed (skip it with `include_full: false`) |
| `Sheet2` | The selected window plus the `Min`/`Max`/`Average`/`MKT` block |
| `Temperature Chart` | Loggers joined on time, with a line chart |
| `Humidity Chart` | Same, when any logger records humidity |

`Sheet1`/`Sheet2` use the reference layout: a row number in column A, then a five-column
block per logger (`Date/time`, `Temp.`, `Temp Kelvin`, `Hum.`, `exp.`). Loggers sit side by
side positionally rather than joined on time, because the devices are not synchronised with
each other — the original workbook does the same. Timestamps are written as real Excel
datetimes formatted to look like the originals, so they sort and chart properly.

## Layout

```
app/
  parsers.py    file sniffing + the three readers
  analytics.py  windowing, stats, MKT, chart downsampling
  exporter.py   the CapsulStore-format workbook
  store.py      in-memory datasets, mirrored to data/parsed
  main.py       FastAPI routes
  static/       front end (index.html, app.js, chart.js, styles.css)
```

## API

| Route | Purpose |
| --- | --- |
| `POST /api/upload` | multipart upload; returns what parsed and what failed |
| `GET /api/datasets` | loaded loggers plus overall coverage |
| `PATCH /api/datasets/{id}` | rename, enable/disable, set limits |
| `DELETE /api/datasets/{id}` | drop one (`DELETE /api/datasets` drops all) |
| `POST /api/report` | stats + downsampled series for a range |
| `POST /api/export` | the `.xlsx` |

`/api/report` and `/api/export` take `{start, end, datasets, points}`; `start`/`end` are
ISO timestamps and may be `null` to mean "unbounded".

Charts are thinned to roughly `points` samples using a min/max envelope per bucket, so
spikes survive the downsampling instead of being skipped over.
