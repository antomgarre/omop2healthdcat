"""Statistical Disclosure Control (SDC) primitives for safe metadata export."""

from __future__ import annotations

import calendar
import math
from collections.abc import Iterable
from datetime import date
from typing import Literal


def suppress_and_round(
    value: int | float | None,
    min_cell_count: int = 10,
    rounding_step: int = 100,
) -> int | None:
    """Suppress counts below `min_cell_count` (or negative Achilles codes) and round safely."""
    if value is None:
        return None
    int_val = int(value)
    if int_val <= 0 or int_val < min_cell_count:
        return None
    if rounding_step <= 1:
        return int_val
    rounded = int(math.floor((int_val + rounding_step / 2) / rounding_step) * rounding_step)
    floor_min = max(min_cell_count, rounding_step)
    return max(rounded, floor_min)


def percentiles_from_age_histogram(
    bins: Iterable[tuple[int, int]],
    p_low: float = 0.10,
    p_high: float = 0.90,
    min_cell_count: int = 10,
) -> tuple[int | None, int | None]:
    """Compute empirical lower/upper typical age bounds from an Achilles age histogram."""
    clean_bins: list[tuple[int, int]] = []
    for age, cnt in bins:
        if cnt is None or cnt <= 0:
            continue
        if 0 <= age <= 120:
            clean_bins.append((int(age), int(cnt)))

    clean_bins.sort(key=lambda item: item[0])
    total = sum(cnt for _, cnt in clean_bins)
    if total < min_cell_count or not clean_bins:
        return None, None

    target_low = total * p_low
    target_high = total * p_high

    cum = 0
    low_age: int | None = None
    high_age: int | None = None
    for age, cnt in clean_bins:
        cum += cnt
        if low_age is None and cum >= target_low:
            low_age = age
        if high_age is None and cum >= target_high:
            high_age = age
            break

    return low_age, high_age


def clamp_typical_age_bounds(
    p_low_val: float | int | None,
    p_high_val: float | int | None,
) -> tuple[int | None, int | None]:
    """Normalize pre-computed p10/p90 age percentiles into safe non-negative integers."""
    low = int(round(p_low_val)) if p_low_val is not None and 0 <= p_low_val <= 120 else None
    high = int(round(p_high_val)) if p_high_val is not None and 0 <= p_high_val <= 120 else None
    if low is not None and high is not None and low > high:
        return None, None
    return low, high


def truncate_yyyymm_bounds(
    yyyymms: Iterable[str | int],
    granularity: Literal["month", "year"] = "month",
) -> tuple[date | None, date | None]:
    """Convert Achilles YYYYMM period values into privacy-safe start/end dates."""
    parsed: list[tuple[int, int]] = []
    for raw in yyyymms:
        s = str(raw).strip()
        if len(s) != 6 or not s.isdigit():
            continue
        year = int(s[:4])
        month = int(s[4:6])
        if 1900 <= year <= 2100 and 1 <= month <= 12:
            parsed.append((year, month))

    if not parsed:
        return None, None

    min_y, min_m = min(parsed)
    max_y, max_m = max(parsed)

    if granularity == "year":
        return date(min_y, 1, 1), date(max_y, 12, 31)

    last_day = calendar.monthrange(max_y, max_m)[1]
    return date(min_y, min_m, 1), date(max_y, max_m, last_day)
