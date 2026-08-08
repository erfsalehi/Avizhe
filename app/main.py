"""FastAPI application: parse, compute, export.

Stateless by design so it runs unmodified on Vercel's serverless Python
runtime, which gives every request a fresh, disk-less process. Nothing is
persisted server-side -- the browser holds the parsed readings for the
session and resends them on every /report or /export call. See README for
the trade-off (refreshing the page forgets uploads).
"""

from __future__ import annotations

import os
import re
import uuid
from datetime import datetime
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import __version__
from .analytics import channel_stats, downsample, slice_window
from .exporter import build_workbook
from .parsers import VALUE_COLUMNS, ParseError, parse

app = FastAPI(title="Datalogger Report", version=__version__)


# --------------------------------------------------------------------------
# request / response shapes
# --------------------------------------------------------------------------

class DatasetIn(BaseModel):
    """A previously-parsed logger, as held by the browser."""

    id: str
    name: str
    timestamps: list[str]
    temperature: list[float | None] | None = None
    humidity: list[float | None] | None = None
    dew_point: list[float | None] | None = None
    limits: dict[str, list[float | None]] = Field(default_factory=dict)


class Query(BaseModel):
    start: datetime | None = None
    end: datetime | None = None
    datasets: list[DatasetIn]
    points: int = Field(default=1500, ge=100, le=20000)


class ExportQuery(Query):
    title: str | None = None
    include_full: bool = True


def _to_frame(dataset: DatasetIn) -> pd.DataFrame:
    columns = {"timestamp": pd.to_datetime(dataset.timestamps)}
    for channel in VALUE_COLUMNS:
        values = getattr(dataset, channel)
        if values is not None:
            columns[channel] = pd.to_numeric(pd.Series(values), errors="coerce")
    frame = pd.DataFrame(columns)
    if frame.empty:
        raise HTTPException(400, f"'{dataset.name}' has no readings")
    return frame.sort_values("timestamp", kind="stable").reset_index(drop=True)


def _limits(dataset: DatasetIn) -> dict[str, tuple[float | None, float | None]]:
    return {
        key: (value[0] if value else None, value[1] if len(value) > 1 else None)
        for key, value in dataset.limits.items()
    }


# --------------------------------------------------------------------------
# parse
# --------------------------------------------------------------------------

@app.post("/api/parse")
async def parse_files(files: list[UploadFile] = File(...)) -> dict:
    added, failed = [], []
    for upload_file in files:
        raw = await upload_file.read()
        try:
            logger_file = parse(raw, upload_file.filename or "logger")
        except ParseError as exc:
            failed.append({"file": upload_file.filename, "error": str(exc)})
            continue
        except Exception as exc:
            failed.append({"file": upload_file.filename, "error": f"unexpected: {exc}"})
            continue

        frame = logger_file.frame
        record = {
            "id": uuid.uuid4().hex[:12],
            "name": logger_file.name,
            "sourceFile": logger_file.source_file,
            "sourceFormat": logger_file.source_format,
            "instrument": logger_file.instrument,
            "channels": logger_file.channels,
            "limits": {k: list(v) for k, v in logger_file.limits.items()},
            "deviceExtremes": {k: list(v) for k, v in logger_file.device_extremes.items()},
            "timestamps": [t.isoformat() for t in frame["timestamp"]],
        }
        for channel in logger_file.channels:
            record[channel] = [None if pd.isna(v) else float(v) for v in frame[channel]]
        added.append(record)

    return {"added": added, "failed": failed}


# --------------------------------------------------------------------------
# report
# --------------------------------------------------------------------------

@app.post("/api/report")
def report(query: Query) -> dict:
    if not query.datasets:
        raise HTTPException(400, "no loggers selected -- upload a file first")

    results = []
    for dataset in query.datasets:
        frame = _to_frame(dataset)
        window = slice_window(frame, query.start, query.end)
        channels = [c for c in VALUE_COLUMNS if c in window.columns]
        limits = _limits(dataset)
        results.append(
            {
                "id": dataset.id,
                "name": dataset.name,
                "channels": channels,
                "rows": int(len(window)),
                "start": window["timestamp"].iloc[0].isoformat() if len(window) else None,
                "end": window["timestamp"].iloc[-1].isoformat() if len(window) else None,
                "stats": {
                    channel: channel_stats(
                        window, channel, limits.get(channel, (None, None))
                    ).as_dict()
                    for channel in channels
                },
                "series": downsample(window, channels, query.points),
            }
        )
    return {
        "window": {
            "start": query.start.isoformat() if query.start else None,
            "end": query.end.isoformat() if query.end else None,
        },
        "loggers": results,
    }


# --------------------------------------------------------------------------
# export
# --------------------------------------------------------------------------

@app.post("/api/export")
def export(query: ExportQuery) -> Response:
    if not query.datasets:
        raise HTTPException(400, "no loggers selected -- upload a file first")

    window_sets, full_sets = [], []
    for dataset in query.datasets:
        frame = _to_frame(dataset)
        limits = _limits(dataset)
        window = slice_window(frame, query.start, query.end)
        window_sets.append({"name": dataset.name, "frame": window, "limits": limits})
        full_sets.append({"name": dataset.name, "frame": frame, "limits": limits})

    if all(d["frame"].empty for d in window_sets):
        raise HTTPException(400, "no readings fall inside the selected range")

    def label(value: datetime | None, fallback: str) -> str:
        return value.strftime("%Y-%m-%d %H:%M") if value else fallback

    blob = build_workbook(
        window_sets,
        full_sets if query.include_full else None,
        {
            "start": label(query.start, "start of data"),
            "end": label(query.end, "end of data"),
            "title": query.title or "Temperature",
        },
    )

    stem = re.sub(r"[^A-Za-z0-9 _-]", "", query.title or "datalogger-report").strip() or "report"
    filename = f"{stem} {label(query.start, 'all')} to {label(query.end, 'all')}.xlsx"
    filename = filename.replace(":", "-")

    return Response(
        content=blob,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "version": __version__}


# --------------------------------------------------------------------------
# local dev convenience: serve the front end from the same process.
# On Vercel this is skipped -- /public is served natively by the platform,
# never routed through this function.
# --------------------------------------------------------------------------

if not os.environ.get("VERCEL"):
    from fastapi.staticfiles import StaticFiles

    PUBLIC_DIR = Path(__file__).resolve().parent.parent / "public"
    app.mount("/", StaticFiles(directory=PUBLIC_DIR, html=True), name="public")
