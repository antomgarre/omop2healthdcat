"""Shared Achilles/DQD aggregation helpers used by directory and SQL extractors."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from ..models import DatasetProfile, DqdSummary, SdcConfig
from ..privacy import (
    clamp_typical_age_bounds,
    percentiles_from_age_histogram,
    suppress_and_round,
    truncate_yyyymm_bounds,
)
from ..vocab_mapper import map_omop_vocabularies

DPV_PD_BASE = "https://w3id.org/dpv/dpv-pd#"

# Achilles domain record-count analysis ID -> (OMOP table name, human domain label)
DOMAIN_RECORD_ANALYSES: dict[int, tuple[str, str]] = {
    201: ("visit_occurrence", "Visits"),
    401: ("condition_occurrence", "Conditions"),
    601: ("procedure_occurrence", "Procedures"),
    701: ("drug_exposure", "Drug Exposures"),
    801: ("observation", "Observations"),
    1801: ("measurement", "Measurements"),
    2101: ("device_exposure", "Devices"),
}

# Fallback person-count analysis ID -> OMOP table name
DOMAIN_PERSON_ANALYSES: dict[int, str] = {
    200: "visit_occurrence",
    400: "condition_occurrence",
    600: "procedure_occurrence",
    700: "drug_exposure",
    800: "observation",
    1800: "measurement",
    2100: "device_exposure",
}

CANONICAL_TABLE_ORDER = [
    "person",
    "observation_period",
    "visit_occurrence",
    "visit_detail",
    "condition_occurrence",
    "drug_exposure",
    "procedure_occurrence",
    "device_exposure",
    "measurement",
    "observation",
    "death",
    "note",
    "specimen",
    "condition_era",
    "drug_era",
]


def parse_date_safe(val: Any) -> date | None:
    """Parse common ISO/SQL/R date representations cleanly."""
    if val is None or val == "" or str(val).strip().upper() in {"NA", "NULL", "NONE"}:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    text = str(val).strip()[:10]
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def safe_int(val: Any) -> int | None:
    """Parse integer values safely from strings, floats, or None."""
    if val is None or val == "" or str(val).strip().upper() in {"NA", "NULL", "NONE"}:
        return None
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return None


def safe_float(val: Any) -> float | None:
    """Parse float values safely from strings or numbers."""
    if val is None or val == "" or str(val).strip().upper() in {"NA", "NULL", "NONE"}:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def normalize_dict_keys(row: dict[str, Any]) -> dict[str, Any]:
    """Lowercase dictionary keys for uniform OHDSI SQL/CSV/JSON handling."""
    return {str(k).strip().lower(): v for k, v in row.items()}


def parse_dqd_payload(payload: dict[str, Any]) -> DqdSummary | None:
    """Parse DataQualityDashboard `dq-result.json` (camelCase or snake_case)."""
    if not isinstance(payload, dict):
        return None
    norm = normalize_dict_keys(payload)
    overview = normalize_dict_keys(norm.get("overview") or {})
    meta = normalize_dict_keys(norm.get("metadata") or {})

    total = safe_int(
        overview.get("counttotal") or overview.get("count_total") or overview.get("total")
    )
    passed = safe_int(
        overview.get("countpassed") or overview.get("count_passed") or overview.get("passed")
    )
    failed = safe_int(
        overview.get("countoverallfailed")
        or overview.get("count_overall_failed")
        or overview.get("countfailed")
        or overview.get("count_failed")
    )
    pct = safe_float(
        overview.get("percentpassed")
        or overview.get("percent_passed")
        or overview.get("pct_passed")
    )

    if total is None and passed is not None and failed is not None:
        total = passed + failed
    if pct is None and total and passed is not None and total > 0:
        pct = round(100.0 * passed / total, 2)
    elif pct is not None and pct <= 1.0 and total and total > 0:
        pct = round(pct * 100.0, 2)

    dqd_version = meta.get("dqdversion") or meta.get("dqd_version")
    if total is None and pct is None and dqd_version is None:
        return None

    return DqdSummary(
        pct_passed=round(pct, 2) if pct is not None else None,
        total_checks=total,
        passed_checks=passed,
        failed_checks=failed,
        dqd_version=str(dqd_version) if dqd_version else None,
    )


def metadata_from_dqd(payload: dict[str, Any]) -> dict[str, Any]:
    """Extract fallback cdm_source fields from DQD Metadata block when cdm_source is absent."""
    norm = normalize_dict_keys(payload)
    meta = normalize_dict_keys(norm.get("metadata") or {})
    if not meta:
        return {}
    return {
        "cdm_source_name": meta.get("cdmsourcename") or meta.get("cdm_source_name"),
        "cdm_source_abbreviation": (
            meta.get("cdmsourceabbreviation") or meta.get("cdm_source_abbreviation")
        ),
        "cdm_holder": meta.get("cdmholder") or meta.get("cdm_holder"),
        "source_description": meta.get("sourcedescription") or meta.get("source_description"),
        "cdm_etl_reference": meta.get("cdmetlreference") or meta.get("cdm_etl_reference"),
        "source_documentation_reference": (
            meta.get("sourcedocumentationreference") or meta.get("source_documentation_reference")
        ),
        "source_release_date": meta.get("sourcereleasedate") or meta.get("source_release_date"),
        "cdm_release_date": meta.get("cdmreleasedate") or meta.get("cdm_release_date"),
        "cdm_version": meta.get("cdmversion") or meta.get("cdm_version"),
        "vocabulary_version": meta.get("vocabularyversion") or meta.get("vocabulary_version"),
    }


def build_profile_from_signals(
    *,
    cdm_meta: dict[str, Any],
    sdc: SdcConfig,
    raw_persons: int | None,
    raw_records_by_domain: dict[str, int],
    populated_tables_set: set[str],
    dist_age_bounds: tuple[float | None, float | None],
    age_histogram_bins: list[tuple[int, int]],
    observed_yyyymms: list[str],
    has_gender: bool,
    has_non_zero_race: bool,
    vocab_ids: set[str],
    dqd: DqdSummary | None,
) -> DatasetProfile:
    """Assemble and privacy-sanitize a DatasetProfile from raw extracted signals."""
    min_cell = sdc.min_cell_count

    safe_persons = suppress_and_round(raw_persons, min_cell, sdc.person_rounding)
    raw_total_records = sum(v for v in raw_records_by_domain.values() if v and v > 0)
    safe_records = suppress_and_round(
        raw_total_records if raw_total_records > 0 else None,
        min_cell,
        sdc.record_rounding,
    )

    min_age, max_age = clamp_typical_age_bounds(*dist_age_bounds)
    if (min_age is None or max_age is None) and age_histogram_bins:
        h_low, h_high = percentiles_from_age_histogram(
            age_histogram_bins,
            p_low=sdc.age_lower_percentile,
            p_high=sdc.age_upper_percentile,
            min_cell_count=min_cell,
        )
        min_age = min_age if min_age is not None else h_low
        max_age = max_age if max_age is not None else h_high

    t_start, t_end = truncate_yyyymm_bounds(observed_yyyymms, sdc.temporal_granularity)

    # Order populated tables canonically, filtering anything unknown/empty
    ordered_tables = [t for t in CANONICAL_TABLE_ORDER if t in populated_tables_set]
    for extra in sorted(populated_tables_set):
        if extra not in ordered_tables:
            ordered_tables.append(extra)

    # Infer DPV Personal Data categories safely
    dpv_types: list[str] = []
    if min_age is not None or max_age is not None or "person" in populated_tables_set:
        dpv_types.append(f"{DPV_PD_BASE}Age")
    if has_gender or "person" in populated_tables_set:
        dpv_types.append(f"{DPV_PD_BASE}Gender")
    if len(populated_tables_set) > 0:
        dpv_types.append(f"{DPV_PD_BASE}HealthRecord")
    if has_non_zero_race:
        dpv_types.append(f"{DPV_PD_BASE}EthnicOrigin")

    clinical_domains = [
        label
        for _, (tbl, label) in sorted(DOMAIN_RECORD_ANALYSES.items())
        if tbl in populated_tables_set
    ]

    src_name = str(cdm_meta.get("cdm_source_name") or "OMOP CDM Dataset").strip()
    src_abbr = str(
        cdm_meta.get("cdm_source_abbreviation") or src_name.replace(" ", "_")[:20]
    ).strip()

    return DatasetProfile(
        cdm_source_name=src_name,
        cdm_source_abbreviation=src_abbr,
        cdm_holder=str(cdm_meta["cdm_holder"]).strip() if cdm_meta.get("cdm_holder") else None,
        source_description=(
            str(cdm_meta["source_description"]).strip()
            if cdm_meta.get("source_description")
            else None
        ),
        cdm_etl_reference=(
            str(cdm_meta["cdm_etl_reference"]).strip()
            if cdm_meta.get("cdm_etl_reference")
            else None
        ),
        source_documentation_reference=(
            str(cdm_meta["source_documentation_reference"]).strip()
            if cdm_meta.get("source_documentation_reference")
            else None
        ),
        source_release_date=parse_date_safe(cdm_meta.get("source_release_date")),
        cdm_release_date=parse_date_safe(cdm_meta.get("cdm_release_date")),
        cdm_version=str(cdm_meta.get("cdm_version") or "5.4").strip().lstrip("vV"),
        vocabulary_version=(
            str(cdm_meta["vocabulary_version"]).strip()
            if cdm_meta.get("vocabulary_version")
            else None
        ),
        number_of_unique_individuals=safe_persons,
        number_of_records=safe_records,
        min_typical_age=min_age,
        max_typical_age=max_age,
        temporal_start=t_start,
        temporal_end=t_end,
        coding_systems=map_omop_vocabularies(vocab_ids, include_ohdsi_vocab=True),
        populated_tables=ordered_tables,
        personal_data_types=dpv_types,
        clinical_domains=clinical_domains,
        dqd=dqd,
    )
