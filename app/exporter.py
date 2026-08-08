"""Write the report workbook in the ``CapsulStore Edited 3`` layout.

The reference file lays each logger out as a five column block:

    <name>
    Date/time | Temp. | Temp Kelvin | Hum. | exp.

with a running row number in column A, and closes with ``Min`` / ``Max`` /
``Average`` / ``MKT`` rows underneath. The helper columns are kept as live
formulas (``=SUM(C3,273.15)`` and ``=EXP((-10000/D3))``) so the MKT can be
checked by hand inside Excel, exactly like the original.

Loggers are placed side by side positionally, not joined on time -- the
devices are not synchronised with each other and the reference file does the
same thing.
"""

from __future__ import annotations

import io
from datetime import datetime

import pandas as pd
from openpyxl import Workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .analytics import DELTA_H_OVER_R, KELVIN_OFFSET, channel_stats

DATE_FORMAT = "m/d/yyyy h:mm:ss AM/PM"
BLOCK_WIDTH = 5  # date, temp, temp-K, humidity, exp
HEADER_ROWS = 2  # logger name row + channel label row
FIRST_DATA_ROW = 3

_HEAD_FILL = PatternFill("solid", fgColor="1F3864")
_SUB_FILL = PatternFill("solid", fgColor="D9E2F3")
_STAT_FILL = PatternFill("solid", fgColor="FFF2CC")
_MKT_FILL = PatternFill("solid", fgColor="FCE4D6")
_BREACH_FILL = PatternFill("solid", fgColor="FFC7CE")
_HEAD_FONT = Font(bold=True, color="FFFFFF", size=11)
_THIN = Side(style="thin", color="BFBFBF")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)


def _autosize(sheet, widths: dict[int, int]) -> None:
    for index, width in widths.items():
        sheet.column_dimensions[get_column_letter(index)].width = width


def _write_data_sheet(sheet, datasets: list[dict], with_stats: bool) -> None:
    """Lay the loggers out in five-column blocks and optionally add the
    Min/Max/Average/MKT rows underneath."""
    sheet.cell(1, 1, "#").font = Font(bold=True)
    longest = max((len(d["frame"]) for d in datasets), default=0)

    for position, dataset in enumerate(datasets):
        frame: pd.DataFrame = dataset["frame"]
        base = 2 + position * BLOCK_WIDTH  # column of this block's Date/time
        date_c, temp_c, kelvin_c, hum_c, exp_c = (base + i for i in range(BLOCK_WIDTH))

        title = sheet.cell(1, date_c, dataset["name"])
        title.font = _HEAD_FONT
        title.alignment = Alignment(horizontal="center")
        for column in range(date_c, date_c + BLOCK_WIDTH):
            sheet.cell(1, column).fill = _HEAD_FILL
        sheet.merge_cells(
            start_row=1, start_column=date_c, end_row=1, end_column=date_c + BLOCK_WIDTH - 1
        )

        for column, label in (
            (temp_c, "Temp."),
            (kelvin_c, "Temp Kelvin"),
            (hum_c, "Hum."),
            (exp_c, "exp."),
        ):
            cell = sheet.cell(2, column, label)
            cell.font = Font(bold=True)
            cell.fill = _SUB_FILL
            cell.alignment = Alignment(horizontal="center")
        sheet.cell(2, date_c, "Date/time").font = Font(bold=True)
        sheet.cell(2, date_c).fill = _SUB_FILL

        has_temp = "temperature" in frame.columns
        has_hum = "humidity" in frame.columns
        low, high = dataset.get("limits", {}).get("temperature", (None, None))

        # Column arrays rather than row-wise iteration: on a full multi-logger
        # export this is the difference between seconds and minutes.
        stamps = frame["timestamp"].dt.to_pydatetime()
        temps = frame["temperature"].to_numpy() if has_temp else None
        hums = frame["humidity"].to_numpy() if has_hum else None
        temp_l, kelvin_l = get_column_letter(temp_c), get_column_letter(kelvin_c)

        for offset in range(len(frame)):
            row = FIRST_DATA_ROW + offset
            sheet.cell(row, 1, offset + 1)
            stamp = sheet.cell(row, date_c, stamps[offset])
            stamp.number_format = DATE_FORMAT

            if has_temp and pd.notna(temps[offset]):
                value = float(temps[offset])
                cell = sheet.cell(row, temp_c, value)
                cell.number_format = "0.0"
                if (low is not None and value < low) or (high is not None and value > high):
                    cell.fill = _BREACH_FILL
                # Live helper columns, matching the reference workbook.
                kelvin = sheet.cell(row, kelvin_c, f"=SUM({temp_l}{row},{KELVIN_OFFSET})")
                kelvin.number_format = "0.00"
                exp_cell = sheet.cell(
                    row, exp_c, f"=EXP((-{DELTA_H_OVER_R:.0f}/{kelvin_l}{row}))"
                )
                exp_cell.number_format = "0.00E+00"

            if has_hum and pd.notna(hums[offset]):
                cell = sheet.cell(row, hum_c, float(hums[offset]))
                cell.number_format = "0.0"

        if not with_stats or frame.empty:
            continue

        first, last = FIRST_DATA_ROW, FIRST_DATA_ROW + len(frame) - 1
        stat_row = FIRST_DATA_ROW + longest + 1
        hum_l, exp_l = get_column_letter(hum_c), get_column_letter(exp_c)

        for index, (label, func) in enumerate(
            (("Min", "MIN"), ("Max", "MAX"), ("Average", "AVERAGE"))
        ):
            row = stat_row + index
            if position == 0:  # labels live in the first block, as in the original
                cell = sheet.cell(row, 2, label)
                cell.font = Font(bold=True)
            if has_temp:
                cell = sheet.cell(row, temp_c, f"={func}({temp_l}{first}:{temp_l}{last})")
                cell.number_format = "0.00"
                cell.fill = _STAT_FILL
                cell.font = Font(bold=True)
            if has_hum:
                cell = sheet.cell(row, hum_c, f"={func}({hum_l}{first}:{hum_l}{last})")
                cell.number_format = "0.00"
                cell.fill = _STAT_FILL
                cell.font = Font(bold=True)

        mkt_row = stat_row + 3
        if position == 0:
            cell = sheet.cell(mkt_row, 2, "MKT")
            cell.font = Font(bold=True)
        if has_temp:
            kelvin = sheet.cell(
                mkt_row, kelvin_c,
                f"=({DELTA_H_OVER_R:.0f}/-(LN(AVERAGE({exp_l}{first}:{exp_l}{last}))))",
            )
            offset_cell = sheet.cell(mkt_row, hum_c, -KELVIN_OFFSET)
            result = sheet.cell(
                mkt_row, exp_c,
                f"=SUM({kelvin_l}{mkt_row},{hum_l}{mkt_row})",
            )
            for cell in (kelvin, offset_cell, result):
                cell.number_format = "0.00"
                cell.fill = _MKT_FILL
                cell.font = Font(bold=True)

    _autosize(sheet, {1: 6})
    for position in range(len(datasets)):
        base = 2 + position * BLOCK_WIDTH
        _autosize(sheet, {base: 21, base + 1: 9, base + 2: 12, base + 3: 9, base + 4: 12})
    sheet.freeze_panes = sheet.cell(FIRST_DATA_ROW, 2)


def _write_summary_sheet(sheet, datasets: list[dict], meta: dict) -> None:
    sheet["A1"] = "Datalogger Report"
    sheet["A1"].font = Font(bold=True, size=16, color="1F3864")
    sheet["A2"] = f"Window: {meta['start']}  to  {meta['end']}"
    sheet["A3"] = f"Generated: {datetime.now():%Y-%m-%d %H:%M}"
    sheet["A4"] = (
        f"MKT uses dH/R = {DELTA_H_OVER_R:.0f} K (dH = 83.144 kJ/mol), "
        "computed over every reading in the window."
    )
    for row in (2, 3, 4):
        sheet.cell(row, 1).font = Font(size=10, color="595959")

    headers = [
        "Logger", "Channel", "Readings", "Min", "Max", "Average", "MKT (C)",
        "Min at", "Max at", "Limit low", "Limit high", "Excursions",
    ]
    header_row = 6
    for column, label in enumerate(headers, start=1):
        cell = sheet.cell(header_row, column, label)
        cell.font = _HEAD_FONT
        cell.fill = _HEAD_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = _BORDER

    row = header_row + 1
    for dataset in datasets:
        frame = dataset["frame"]
        channels = [c for c in ("temperature", "humidity", "dew_point") if c in frame.columns]
        for channel in channels:
            stats = channel_stats(
                frame, channel, dataset.get("limits", {}).get(channel, (None, None))
            )
            values = [
                dataset["name"],
                {"temperature": "Temperature (C)", "humidity": "Humidity (%RH)",
                 "dew_point": "Dew point (C)"}[channel],
                stats.count, stats.minimum, stats.maximum, stats.average, stats.mkt,
                pd.Timestamp(stats.minimum_at).to_pydatetime() if stats.minimum_at else None,
                pd.Timestamp(stats.maximum_at).to_pydatetime() if stats.maximum_at else None,
                stats.limit_low, stats.limit_high, stats.excursions,
            ]
            for column, value in enumerate(values, start=1):
                cell = sheet.cell(row, column, value)
                cell.border = _BORDER
                if column in (4, 5, 6, 7):
                    cell.number_format = "0.00"
                if column in (8, 9):
                    cell.number_format = DATE_FORMAT
                if column == 12 and isinstance(value, int) and value > 0:
                    cell.fill = _BREACH_FILL
                    cell.font = Font(bold=True, color="9C0006")
            row += 1

    _autosize(sheet, {1: 18, 2: 18, 3: 10, 4: 10, 5: 10, 6: 11, 7: 11,
                      8: 21, 9: 21, 10: 11, 11: 11, 12: 12})
    sheet.freeze_panes = sheet.cell(header_row + 1, 1)


def _write_chart_sheet(sheet, datasets: list[dict], channel: str, title: str) -> None:
    """A timestamp column plus one column per logger, then a line chart over it
    -- the same shape as the reference file's ``Power Failure`` sheet."""
    usable = [d for d in datasets if channel in d["frame"].columns and not d["frame"].empty]
    if not usable:
        return

    # Charts need a shared category axis, so here the loggers really are joined
    # on time (nearest reading within a tolerance).
    merged: pd.DataFrame | None = None
    for dataset in usable:
        column = dataset["frame"][["timestamp", channel]].rename(columns={channel: dataset["name"]})
        column = column.dropna(subset=["timestamp"]).sort_values("timestamp")
        if merged is None:
            merged = column
        else:
            merged = pd.merge_asof(
                merged, column, on="timestamp",
                tolerance=pd.Timedelta("10min"), direction="nearest",
            )
    assert merged is not None

    if len(merged) > 4000:  # keep the workbook openable
        merged = merged.iloc[:: (len(merged) // 4000 + 1)].reset_index(drop=True)

    sheet.cell(1, 1, "Date/time").font = Font(bold=True)
    for index, dataset in enumerate(usable):
        cell = sheet.cell(1, 2 + index, dataset["name"])
        cell.font = Font(bold=True)
        cell.fill = _SUB_FILL

    stamps = merged["timestamp"].dt.to_pydatetime()
    columns = [merged[d["name"]].to_numpy() for d in usable]
    for offset in range(len(merged)):
        row = 2 + offset
        stamp = sheet.cell(row, 1, stamps[offset])
        stamp.number_format = DATE_FORMAT
        for index, values in enumerate(columns):
            if pd.notna(values[offset]):
                cell = sheet.cell(row, 2 + index, float(values[offset]))
                cell.number_format = "0.0"

    last_row = 1 + len(merged)
    chart = LineChart()
    chart.title = title
    chart.style = 2
    chart.height = 12
    chart.width = 30
    chart.y_axis.title = "Temperature (C)" if channel == "temperature" else "Humidity (%RH)"
    chart.x_axis.title = "Date/time"
    chart.x_axis.delete = False
    chart.y_axis.delete = False

    data = Reference(sheet, min_col=2, max_col=1 + len(usable), min_row=1, max_row=last_row)
    categories = Reference(sheet, min_col=1, min_row=2, max_row=last_row)
    chart.add_data(data, titles_from_data=True)
    chart.set_categories(categories)
    for series in chart.series:
        series.smooth = False
        series.marker.symbol = "none"

    sheet.add_chart(chart, f"{get_column_letter(3 + len(usable))}2")
    _autosize(sheet, {1: 21, **{2 + i: 12 for i in range(len(usable))}})


def build_workbook(
    window_datasets: list[dict],
    full_datasets: list[dict] | None,
    meta: dict,
) -> bytes:
    """Assemble the report.

    ``window_datasets`` are the rows inside the selected range, ``full_datasets``
    the untrimmed series (written to ``Sheet1`` to mirror the reference file, and
    omitted when the caller does not want them).
    """
    book = Workbook()
    summary = book.active
    summary.title = "Summary"
    _write_summary_sheet(summary, window_datasets, meta)

    if full_datasets:
        _write_data_sheet(book.create_sheet("Sheet1"), full_datasets, with_stats=False)

    _write_data_sheet(book.create_sheet("Sheet2"), window_datasets, with_stats=True)

    _write_chart_sheet(
        book.create_sheet("Temperature Chart"), window_datasets, "temperature",
        meta.get("title") or "Temperature",
    )
    if any("humidity" in d["frame"].columns for d in window_datasets):
        _write_chart_sheet(
            book.create_sheet("Humidity Chart"), window_datasets, "humidity", "Humidity",
        )

    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
