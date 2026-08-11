"""Readers for the datalogger export files.

Three shapes show up in practice and all of them are named ``.xls``:

1. *Tab separated text* (e.g. ``1.xls``) -- a ``Number/Date/Time/Temperature/
   Humidity/Dew`` header, two rows of min/max metadata, then the readings.
2. *Real BIFF workbooks* (e.g. ``TDL02.xls``) -- a metadata block naming the
   instrument and the measuring window, then an ``id / Date/time / <channel>``
   table further down the sheet.
3. *Plain xlsx* -- anything already converted; located by scanning for a header
   row that has a date-ish column plus recognisable channel names.

Every reader returns the same tidy frame so the rest of the app never has to
care which one it came from.
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime

import pandas as pd

# The tidy columns produced by every parser. ``timestamp`` is always present;
# the three value columns are present only when the logger recorded them.
VALUE_COLUMNS = ("temperature", "humidity", "dew_point")

CHANNEL_LABELS = {
    "temperature": "Temp.",
    "humidity": "Hum.",
    "dew_point": "Dew",
}


class ParseError(Exception):
    """The file could not be understood as a datalogger export."""


@dataclass
class LoggerFile:
    """One parsed source file.

    ``limits`` holds *configured alarm thresholds* and drives the excursion
    count. ``device_extremes`` holds the min/max the device itself recorded
    over its whole memory -- informational only, and deliberately kept apart,
    since comparing readings against their own extremes would always report
    zero excursions.
    """

    name: str
    source_file: str
    source_format: str
    frame: pd.DataFrame
    channels: list[str]
    instrument: str | None = None
    limits: dict[str, tuple[float | None, float | None]] = field(default_factory=dict)
    device_extremes: dict[str, tuple[float | None, float | None]] = field(default_factory=dict)

    @property
    def start(self) -> datetime:
        return self.frame["timestamp"].iloc[0].to_pydatetime()

    @property
    def end(self) -> datetime:
        return self.frame["timestamp"].iloc[-1].to_pydatetime()


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _classify_channel(header: str) -> str | None:
    """Map a column header onto one of ``VALUE_COLUMNS``.

    Headers arrive as things like ``no name [°C]``, ``Temperature``,
    ``ch1[%rF]`` or ``Dew``, sometimes with the degree sign mangled by the
    exporting software, so matching is done on a de-accented lowercase copy.
    """
    text = re.sub(r"[^\x20-\x7e]", "", str(header)).strip().lower()
    if not text:
        return None
    unit = ""
    match = re.search(r"[\[(]([^\])]*)[\])]\s*$", text)
    if match:
        unit = match.group(1).strip()

    # Dew point has to be tested first: its unit (`°Ctd`) also contains "c".
    if "dew" in text or "td" in unit or "dp" in unit:
        return "dew_point"
    if "hum" in text or "%" in unit or "rh" in text or "rf" in unit:
        return "humidity"
    if "temp" in text or unit.endswith("c") or unit.endswith("f") or "tem" in text:
        return "temperature"
    return None


def _to_number(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", ".")
    if not text or text in {"-", "--", "n/a", "N/A", "---"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


_DATE_FORMATS = (
    "%m/%d/%Y %I:%M:%S %p",
    "%d/%m/%Y %I:%M:%S %p",
    "%m/%d/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M:%S",
    "%d.%m.%Y %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
)

# Some loggers export under a Persian Windows locale, which swaps "AM"/"PM"
# for "ق.ظ" (ghable az zohr, before noon) / "ب.ظ" (ba'd az
# zohr, after noon) in an otherwise day/month/year timestamp. Normalising
# these to plain AM/PM lets the formats above pick the string up as usual.
_FARSI_AMPM = (
    (re.compile(r"ق\s*\.?\s*ظ"), "AM"),
    (re.compile(r"ب\s*\.?\s*ظ"), "PM"),
)


def _parse_timestamps(values: pd.Series) -> pd.Series:
    """Parse a column of timestamps, trying the known layouts before pandas'
    general inference (which is both slower and happy to guess wrongly)."""
    if pd.api.types.is_datetime64_any_dtype(values):
        return values
    text = values.astype(str).str.strip()
    for pattern, replacement in _FARSI_AMPM:
        text = text.str.replace(pattern, replacement, regex=True)
    for fmt in _DATE_FORMATS:
        parsed = pd.to_datetime(text, format=fmt, errors="coerce")
        if parsed.notna().mean() > 0.9:
            return parsed
    return pd.to_datetime(text, errors="coerce", format="mixed", dayfirst=False)


def _finalise(frame: pd.DataFrame) -> pd.DataFrame:
    """Drop unusable rows, sort by time and coerce dtypes."""
    frame = frame.dropna(subset=["timestamp"])
    present = [c for c in VALUE_COLUMNS if c in frame.columns]
    for column in present:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    if present:
        frame = frame.dropna(subset=present, how="all")
    frame = frame.sort_values("timestamp", kind="stable").reset_index(drop=True)
    if frame.empty:
        raise ParseError("no readings found in the file")
    return frame[["timestamp", *present]]


def _clean_name(raw: str) -> str:
    """Turn ``TDL-02/TI01`` or ``capsule_store_01.xls`` into a short label."""
    text = re.sub(r"[^\x20-\x7e]", "", str(raw)).strip()
    text = text.split("/")[0].strip()
    text = re.sub(r"\.(xls|xlsx|csv|txt|tsv)$", "", text, flags=re.I)
    return text or "Logger"


# --------------------------------------------------------------------------
# format 1: tab / comma separated text saved as .xls
# --------------------------------------------------------------------------

def _parse_delimited(data: bytes, filename: str) -> LoggerFile:
    text = data.decode("utf-8-sig", errors="replace")
    delimiter = max("\t;,", key=lambda d: text.count(d))
    rows = [line.split(delimiter) for line in text.splitlines() if line.strip()]
    if len(rows) < 3:
        raise ParseError("not enough rows")

    header_index = None
    for index, row in enumerate(rows[:20]):
        lowered = [str(c).strip().lower() for c in row]
        if any(c.startswith("date") for c in lowered) and len(row) >= 3:
            header_index = index
            break
    if header_index is None:
        raise ParseError("no header row with a date column")

    header = [str(c).strip() for c in rows[header_index]]
    lowered = [c.lower() for c in header]
    date_col = next(i for i, c in enumerate(lowered) if c.startswith("date"))
    time_col = next((i for i, c in enumerate(lowered) if c.startswith("time")), None)
    channel_cols = {
        i: kind
        for i, c in enumerate(header)
        if i not in {date_col, time_col} and (kind := _classify_channel(c))
    }
    if not channel_cols:
        raise ParseError("no temperature/humidity/dew column found")

    # The rows between the header and the readings hold the logger's own
    # min/max summary (``tem-max 50.2 hum-max 99.9 ...``). These are recorded
    # extremes, not alarm thresholds, so they are kept separately and skipped;
    # real rows start with an integer sequence number.
    extremes: dict[str, dict[str, float]] = {}
    body: list[list[str]] = []
    for row in rows[header_index + 1:]:
        if len(row) < len(header):
            row = row + [""] * (len(header) - len(row))
        first = str(row[0]).strip()
        if re.fullmatch(r"\d+", first):
            body.append(row)
            continue
        for key, value in zip(row[0::2], row[1::2]):
            match = re.fullmatch(r"([a-z]+)-(max|min)", str(key).strip().lower())
            number = _to_number(value)
            if match and number is not None:
                kind = _classify_channel(match.group(1))
                if kind:
                    extremes.setdefault(kind, {})[match.group(2)] = number

    if not body:
        raise ParseError("no data rows")

    frame = pd.DataFrame(
        {
            "timestamp": [
                f"{r[date_col].strip()} {r[time_col].strip() if time_col is not None else ''}".strip()
                for r in body
            ],
            **{
                kind: [_to_number(r[i]) for r in body]
                for i, kind in channel_cols.items()
            },
        }
    )
    frame["timestamp"] = _parse_timestamps(frame["timestamp"])
    frame = _finalise(frame)

    return LoggerFile(
        name=_clean_name(filename),
        source_file=filename,
        source_format="delimited-text",
        frame=frame,
        channels=[c for c in VALUE_COLUMNS if c in frame.columns],
        device_extremes={k: (v.get("min"), v.get("max")) for k, v in extremes.items()},
    )


# --------------------------------------------------------------------------
# format 2 + 3: real spreadsheets
# --------------------------------------------------------------------------

def _sheet_matrix(data: bytes, filename: str) -> tuple[list[list], str]:
    """Return the first sheet as a list-of-lists plus the format label."""
    if data[:4] == b"PK\x03\x04":
        import openpyxl

        book = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        sheet = book[book.sheetnames[0]]
        matrix = [list(row) for row in sheet.iter_rows(values_only=True)]
        book.close()
        return matrix, "xlsx"

    import xlrd

    book = xlrd.open_workbook(file_contents=data, ignore_workbook_corruption=True)
    sheet = book.sheet_by_index(0)
    date_mode = book.datemode
    matrix = []
    for row_index in range(sheet.nrows):
        row = []
        for col_index in range(sheet.ncols):
            cell = sheet.cell(row_index, col_index)
            if cell.ctype == xlrd.XL_CELL_DATE:
                row.append(xlrd.xldate_as_datetime(cell.value, date_mode))
            else:
                row.append(cell.value)
        matrix.append(row)
    return matrix, "xls"


def _parse_spreadsheet(data: bytes, filename: str) -> LoggerFile:
    matrix, fmt = _sheet_matrix(data, filename)
    if not matrix:
        raise ParseError("empty sheet")

    header_index = None
    for index, row in enumerate(matrix[:60]):
        cells = [re.sub(r"[^\x20-\x7e]", "", str(c or "")).strip().lower() for c in row]
        has_date = any(c.startswith("date") or c in {"time", "date/time", "timestamp"} for c in cells)
        if has_date and any(_classify_channel(c) for c in row if c):
            header_index = index
            break
    if header_index is None:
        raise ParseError("no header row with a date and a measurement column")

    header = matrix[header_index]
    lowered = [re.sub(r"[^\x20-\x7e]", "", str(c or "")).strip().lower() for c in header]
    date_col = next(
        i for i, c in enumerate(lowered)
        if c.startswith("date") or c in {"time", "timestamp"}
    )
    channel_cols = {
        i: kind
        for i, c in enumerate(header)
        if i != date_col and c and (kind := _classify_channel(c))
    }
    if not channel_cols:
        raise ParseError("no temperature/humidity/dew column found")

    width = len(header)
    body = [r for r in matrix[header_index + 1:] if len(r) > date_col and r[date_col] not in (None, "")]
    if not body:
        raise ParseError("no data rows")

    def cell(row, index):
        return row[index] if index < len(row) else None

    frame = pd.DataFrame(
        {
            "timestamp": [cell(r, date_col) for r in body],
            **{
                kind: [_to_number(cell(r, i)) for r in body]
                for i, kind in channel_cols.items()
            },
        }
    )
    frame["timestamp"] = _parse_timestamps(frame["timestamp"])
    frame = _finalise(frame)

    instrument, limits = _spreadsheet_metadata(matrix[:header_index], channel_cols)

    return LoggerFile(
        name=_clean_name(instrument or filename),
        source_file=filename,
        source_format=fmt,
        frame=frame,
        channels=[c for c in VALUE_COLUMNS if c in frame.columns],
        instrument=instrument,
        limits=limits,
    )


def _spreadsheet_metadata(
    preamble: list[list], channel_cols: dict[int, str]
) -> tuple[str | None, dict[str, tuple[float | None, float | None]]]:
    """Pull the instrument name and the configured limit values out of the
    metadata block that sits above the readings table."""
    instrument = None
    limits: dict[str, tuple[float | None, float | None]] = {}

    limit_col = None
    for row in preamble:
        for index, value in enumerate(row):
            text = str(value or "").strip()
            if instrument is None and text.lower().startswith("instrument name:"):
                instrument = text.split(":", 1)[1].strip()
            if text.lower().startswith("limit values"):
                limit_col = index

    if limit_col is not None:
        for row in preamble:
            if limit_col >= len(row):
                continue
            kind = _classify_channel(str(row[0] if row else "")) or _classify_channel(
                str(row[1]) if len(row) > 1 else ""
            )
            match = re.fullmatch(
                r"\s*(-?[\d.]+)\s*/\s*(-?[\d.]+)\s*", str(row[limit_col] or "")
            )
            if kind and match:
                limits[kind] = (float(match.group(1)), float(match.group(2)))

    return instrument, limits


# --------------------------------------------------------------------------
# entry point
# --------------------------------------------------------------------------

def parse(data: bytes, filename: str) -> LoggerFile:
    """Parse an uploaded datalogger export, whatever shape it is in."""
    if not data:
        raise ParseError("the file is empty")

    is_ole = data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    is_zip = data[:4] == b"PK\x03\x04"

    attempts = []
    if is_ole or is_zip:
        attempts = [_parse_spreadsheet, _parse_delimited]
    else:
        attempts = [_parse_delimited, _parse_spreadsheet]

    errors = []
    for reader in attempts:
        try:
            return reader(data, filename)
        except (ParseError, ValueError, TypeError, KeyError, StopIteration,
                zipfile.BadZipFile, IndexError) as exc:
            errors.append(f"{reader.__name__}: {exc}")
        except Exception as exc:  # third-party readers raise their own types
            errors.append(f"{reader.__name__}: {exc}")

    raise ParseError(
        "could not read this file as a datalogger export. Tried: "
        + "; ".join(errors)
    )
