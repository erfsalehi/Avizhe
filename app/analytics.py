"""Statistics over a selected time window.

The headline number is the mean kinetic temperature. It is computed with the
same convention as the reference workbook (``CapsulStore Edited 3.xlsx``):

    MKT = (dH/R) / -ln( mean( exp(-(dH/R) / T_K) ) ) - 273.15

with ``dH/R`` fixed at 10000 K, which is the usual pharmaceutical stability
value (dH = 83.144 kJ/mol). The workbook spreads this over two helper columns
per logger -- ``Temp Kelvin`` and ``exp.`` -- and the exporter reproduces those
so the numbers stay auditable inside Excel.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime

import numpy as np
import pandas as pd

# Activation energy over the gas constant, in kelvin.
DELTA_H_OVER_R = 10000.0

KELVIN_OFFSET = 273.15


def mean_kinetic_temperature(celsius: pd.Series | np.ndarray) -> float | None:
    """MKT in degrees Celsius, or ``None`` when there is nothing to average."""
    values = pd.Series(celsius).dropna().to_numpy(dtype=float)
    if values.size == 0:
        return None
    kelvin = values + KELVIN_OFFSET
    if np.any(kelvin <= 0):
        return None
    mean_exp = float(np.mean(np.exp(-DELTA_H_OVER_R / kelvin)))
    if mean_exp <= 0:
        return None
    return DELTA_H_OVER_R / -np.log(mean_exp) - KELVIN_OFFSET


@dataclass
class ChannelStats:
    channel: str
    count: int
    minimum: float | None
    maximum: float | None
    average: float | None
    mkt: float | None
    minimum_at: str | None
    maximum_at: str | None
    limit_low: float | None = None
    limit_high: float | None = None
    excursions: int = 0

    def as_dict(self) -> dict:
        return asdict(self)


def slice_window(
    frame: pd.DataFrame, start: datetime | None, end: datetime | None
) -> pd.DataFrame:
    """Rows whose timestamp falls inside ``[start, end]`` (both inclusive)."""
    mask = pd.Series(True, index=frame.index)
    if start is not None:
        mask &= frame["timestamp"] >= pd.Timestamp(start)
    if end is not None:
        mask &= frame["timestamp"] <= pd.Timestamp(end)
    return frame.loc[mask].reset_index(drop=True)


def _round(value: float | None, digits: int = 2) -> float | None:
    if value is None or (isinstance(value, float) and not np.isfinite(value)):
        return None
    return round(float(value), digits)


def channel_stats(
    frame: pd.DataFrame,
    channel: str,
    limits: tuple[float | None, float | None] = (None, None),
) -> ChannelStats:
    series = frame[channel] if channel in frame.columns else pd.Series(dtype=float)
    clean = series.dropna()
    low, high = limits

    if clean.empty:
        return ChannelStats(channel, 0, None, None, None, None, None, None, low, high, 0)

    min_index = clean.idxmin()
    max_index = clean.idxmax()
    stamps = frame["timestamp"]

    excursions = 0
    if low is not None:
        excursions += int((clean < low).sum())
    if high is not None:
        excursions += int((clean > high).sum())

    return ChannelStats(
        channel=channel,
        count=int(clean.size),
        minimum=_round(clean.min()),
        maximum=_round(clean.max()),
        average=_round(clean.mean()),
        # MKT is only meaningful for temperature.
        mkt=_round(mean_kinetic_temperature(clean)) if channel == "temperature" else None,
        minimum_at=stamps.loc[min_index].isoformat(),
        maximum_at=stamps.loc[max_index].isoformat(),
        limit_low=low,
        limit_high=high,
        excursions=excursions,
    )


def downsample(frame: pd.DataFrame, channels: list[str], budget: int = 1500) -> dict:
    """Thin a series down to something a chart can draw without choking.

    Instead of taking every Nth row (which hides spikes -- exactly the thing a
    temperature-mapping report is looking for) each bucket contributes its
    minimum and maximum, so the envelope of the data survives.
    """
    if frame.empty:
        return {"timestamps": [], **{c: [] for c in channels}}

    if len(frame) <= budget:
        return {
            "timestamps": [t.isoformat() for t in frame["timestamp"]],
            **{
                c: [None if pd.isna(v) else float(v) for v in frame[c]]
                for c in channels
                if c in frame.columns
            },
        }

    buckets = np.linspace(0, len(frame), num=budget // 2 + 1).astype(int)
    keep: set[int] = {0, len(frame) - 1}
    primary = channels[0] if channels else None
    for lo, hi in zip(buckets[:-1], buckets[1:]):
        if hi <= lo:
            continue
        chunk = frame.iloc[lo:hi]
        keep.add(lo)
        if primary and primary in chunk.columns:
            values = chunk[primary].dropna()
            if not values.empty:
                keep.add(frame.index.get_loc(values.idxmin()))
                keep.add(frame.index.get_loc(values.idxmax()))

    rows = frame.iloc[sorted(i for i in keep if 0 <= i < len(frame))]
    return {
        "timestamps": [t.isoformat() for t in rows["timestamp"]],
        **{
            c: [None if pd.isna(v) else float(v) for v in rows[c]]
            for c in channels
            if c in rows.columns
        },
    }
