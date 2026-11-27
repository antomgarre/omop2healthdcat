"""Tests for Statistical Disclosure Control (SDC) privacy primitives and vocabulary mapper."""

from datetime import date

from omop2healthdcat.privacy import (
    percentiles_from_age_deciles,
    percentiles_from_age_histogram,
    suppress_and_round,
    suppress_and_round_with_status,
    truncate_yyyymm_bounds,
)
from omop2healthdcat.validator.shacl import _load_eu_skos_index
from omop2healthdcat.vocab_mapper import CODING_SYSTEM_BASE, OMOP_VOCAB_TO_EU_CODE


def test_suppress_and_round_blocks_small_and_negative_counts() -> None:
    assert suppress_and_round(None, min_cell_count=10, rounding_step=100) is None
    assert suppress_and_round(-5, min_cell_count=10, rounding_step=100) is None
    assert suppress_and_round(0, min_cell_count=10, rounding_step=100) is None
    assert suppress_and_round(9, min_cell_count=10, rounding_step=100) is None
    assert suppress_and_round(10, min_cell_count=10, rounding_step=100) == 100
    assert suppress_and_round(14237, min_cell_count=10, rounding_step=100) == 14200
    assert suppress_and_round(454020, min_cell_count=10, rounding_step=1000) == 454000


def test_suppress_and_round_with_status_distinguishes_floor_elevation() -> None:
    assert suppress_and_round_with_status(None, 10, 100) == (None, "not_available")
    assert suppress_and_round_with_status(-5, 10, 100) == (None, "suppressed_small_cell")
    assert suppress_and_round_with_status(8, 10, 100) == (None, "suppressed_small_cell")
    assert suppress_and_round_with_status(15, 10, 100) == (100, "rounded_up_to_floor")
    assert suppress_and_round_with_status(99, 10, 100) == (100, "rounded_up_to_floor")
    assert suppress_and_round_with_status(100, 10, 100) == (100, "rounded")
    assert suppress_and_round_with_status(15, 10, 1) == (15, "exact")


def test_percentiles_ignore_extreme_outliers() -> None:
    # 1 extreme baby (age 0) and 1 extreme centenarian (age 104), bulk between 20 and 80
    bins = [(0, 1), *[(age, 10) for age in range(20, 81)], (104, 1)]
    p10, p90 = percentiles_from_age_histogram(bins, p_low=0.10, p_high=0.90, min_cell_count=10)
    assert p10 is not None and p10 >= 25
    assert p90 is not None and p90 <= 75


def test_percentiles_from_age_deciles_aggregates_across_years_and_genders() -> None:
    # Multiple rows for deciles 1 (10..19), 6 (60..69), and 7 (70..79)
    deciles = [(1, 120), (1, 80), (6, 200), (7, 60), (7, 40)]
    low, high = percentiles_from_age_deciles(deciles, p_low=0.10, p_high=0.90, min_cell_count=10)
    assert low == 10
    assert high == 79


def test_truncate_yyyymm_bounds_month_and_year() -> None:
    s_m, e_m = truncate_yyyymm_bounds(["201603", "202002", "202610"], granularity="month")
    assert s_m == date(2016, 3, 1)
    assert e_m == date(2026, 10, 31)

    s_y, e_y = truncate_yyyymm_bounds(["201603", "202610"], granularity="year")
    assert s_y == date(2016, 1, 1)
    assert e_y == date(2026, 12, 31)


def test_all_mapped_omop_vocabularies_exist_in_bundled_eu_skos_index() -> None:
    skos_index = _load_eu_skos_index()
    for omop_vocab, eu_code in OMOP_VOCAB_TO_EU_CODE.items():
        uri = f"{CODING_SYSTEM_BASE}/{eu_code}"
        assert uri in skos_index, f"OMOP vocab {omop_vocab!r} maps to unknown EU URI {uri}"
        schemes = skos_index[uri].get("schemes", [])
        assert CODING_SYSTEM_BASE in schemes
