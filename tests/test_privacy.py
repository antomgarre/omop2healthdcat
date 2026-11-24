"""Tests for Statistical Disclosure Control (SDC) privacy primitives."""

from datetime import date

from omop2healthdcat.privacy import (
    percentiles_from_age_histogram,
    suppress_and_round,
    truncate_yyyymm_bounds,
)


def test_suppress_and_round_blocks_small_and_negative_counts() -> None:
    assert suppress_and_round(None, min_cell_count=10, rounding_step=100) is None
    assert suppress_and_round(-5, min_cell_count=10, rounding_step=100) is None
    assert suppress_and_round(0, min_cell_count=10, rounding_step=100) is None
    assert suppress_and_round(9, min_cell_count=10, rounding_step=100) is None
    assert suppress_and_round(10, min_cell_count=10, rounding_step=100) == 100
    assert suppress_and_round(14237, min_cell_count=10, rounding_step=100) == 14200
    assert suppress_and_round(454020, min_cell_count=10, rounding_step=1000) == 454000


def test_percentiles_ignore_extreme_outliers() -> None:
    # 1 extreme baby (age 0) and 1 extreme centenarian (age 104), bulk between 20 and 80
    bins = [(0, 1), *[(age, 10) for age in range(20, 81)], (104, 1)]
    p10, p90 = percentiles_from_age_histogram(bins, p_low=0.10, p_high=0.90, min_cell_count=10)
    assert p10 is not None and p10 >= 25
    assert p90 is not None and p90 <= 75


def test_truncate_yyyymm_bounds_month_and_year() -> None:
    s_m, e_m = truncate_yyyymm_bounds(["201603", "202002", "202610"], granularity="month")
    assert s_m == date(2016, 3, 1)
    assert e_m == date(2026, 10, 31)

    s_y, e_y = truncate_yyyymm_bounds(["201603", "202610"], granularity="year")
    assert s_y == date(2016, 1, 1)
    assert e_y == date(2026, 12, 31)
