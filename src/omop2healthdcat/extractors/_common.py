"""Shared Achilles/DQD aggregation helpers used by directory and SQL extractors."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from ..models import DatasetProfile, DqdSummary, SdcAuditTrace, SdcConfig
from ..privacy import (
    clamp_typical_age_bounds,
    percentiles_from_age_histogram,
    suppress_and_round,
    truncate_yyyymm_bounds,
)
from ..vocab_mapper import map_omop_vocabularies

DPV_PD_BASE = "https://w3id.org/dpv/dpv-pd#"

# Achilles primary clinical event record-count analysis ID -> (OMOP table name, human domain label)
DOMAIN_RECORD_ANALYSES: dict[int, tuple[str, str]] = {
    201: ("visit_occurrence", "Visits"),
    401: ("condition_occurrence", "Conditions"),
    501: ("death", "Mortality"),
    601: ("procedure_occurrence", "Procedures"),
    701: ("drug_exposure", "Drug Exposures"),
    801: ("observation", "Observations"),
    1301: ("visit_detail", "Visit Details"),
    1801: ("measurement", "Measurements"),
    2101: ("device_exposure", "Devices"),
    2201: ("note", "Clinical Notes"),
}

# Derived eras, payer periods, and structural tables (tracked for CSVW, NOT summed into records)
AUXILIARY_TABLE_ANALYSES: dict[int, str] = {
    300: "provider",
    301: "provider",
    900: "drug_era",
    901: "drug_era",
    1000: "condition_era",
    1001: "condition_era",
    1100: "location",
    1101: "location",
    1200: "care_site",
    1201: "care_site",
    1409: "payer_plan_period",
    1411: "payer_plan_period",
    1425: "payer_plan_period",
}

# Concept-bearing person-count analysis ID -> OMOP table name
DOMAIN_PERSON_ANALYSES: dict[int, str] = {
    200: "visit_occurrence",
    400: "condition_occurrence",
    500: "death",
    600: "procedure_occurrence",
    700: "drug_exposure",
    800: "observation",
    900: "drug_era",
    1000: "condition_era",
    1300: "visit_detail",
    1800: "measurement",
    2100: "device_exposure",
    2200: "note",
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
    "payer_plan_period",
    "location",
    "care_site",
    "provider",
]


def table_for_analysis(analysis_id: int) -> str | None:
    """Return OMOP table name associated with an Achilles analysis_id, if any."""
    if analysis_id in DOMAIN_RECORD_ANALYSES:
        return DOMAIN_RECORD_ANALYSES[analysis_id][0]
    if analysis_id in DOMAIN_PERSON_ANALYSES:
        return DOMAIN_PERSON_ANALYSES[analysis_id]
    return AUXILIARY_TABLE_ANALYSES.get(analysis_id)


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


def _compute_attained_upper_age(
    *,
    min_age: int | None,
    obs_length_p90_days: float | None,
    observed_age_decile_bins: list[tuple[int, int]],
    sdc: SdcConfig,
) -> int | None:
    if obs_length_p90_days is not None and obs_length_p90_days > 0:
        obs_p90_years = int(round(obs_length_p90_days / 365.25))
        base_entry = min_age if min_age is not None else 0
        return min(120, base_entry + obs_p90_years)

    if observed_age_decile_bins:
        _, decile_high = percentiles_from_age_histogram(
            observed_age_decile_bins,
            p_low=sdc.age_lower_percentile,
            p_high=sdc.age_upper_percentile,
            min_cell_count=sdc.min_cell_count,
        )
        if decile_high is not None:
            return min(120, decile_high + 5)

    return None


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
    suppressed_candidates: set[str] | None = None,
    obs_length_p90_days: float | None = None,
    observed_age_decile_bins: list[tuple[int, int]] | None = None,
) -> DatasetProfile:
    """Assemble and privacy-sanitize a DatasetProfile from raw extracted signals."""
    min_cell = sdc.min_cell_count

    safe_persons = suppress_and_round(raw_persons, min_cell, sdc.person_rounding)
    if raw_persons is None:
        individuals_status = "not_available"
    elif safe_persons is None:
        individuals_status = "suppressed_small_cell"
    elif sdc.person_rounding <= 1:
        individuals_status = "exact"
    else:
        individuals_status = "rounded"

    raw_total_records = sum(v for v in raw_records_by_domain.values() if v and v > 0)
    has_records = raw_total_records > 0
    safe_records = suppress_and_round(
        raw_total_records if has_records else None,
        min_cell,
        sdc.record_rounding,
    )
    if not has_records:
        records_status = "not_available"
    elif safe_records is None:
        records_status = "suppressed_small_cell"
    elif sdc.record_rounding <= 1:
        records_status = "exact"
    else:
        records_status = "rounded"

    min_age, max_age = clamp_typical_age_bounds(*dist_age_bounds)
    age_method = (
        "entry_age_p10_p90" if (min_age is not None or max_age is not None) else "not_available"
    )
    if (min_age is None or max_age is None) and age_histogram_bins:
        h_low, h_high = percentiles_from_age_histogram(
            age_histogram_bins,
            p_low=sdc.age_lower_percentile,
            p_high=sdc.age_upper_percentile,
            min_cell_count=min_cell,
        )
        min_age = min_age if min_age is not None else h_low
        max_age = max_age if max_age is not None else h_high
        if min_age is not None or max_age is not None:
            age_method = "entry_age_p10_p90"

    attained_p90 = _compute_attained_upper_age(
        min_age=min_age,
        obs_length_p90_days=obs_length_p90_days,
        observed_age_decile_bins=observed_age_decile_bins or [],
        sdc=sdc,
    )
    if attained_p90 is not None and (max_age is None or (max_age <= 1 and attained_p90 > max_age)):
        max_age = attained_p90
        age_method = "entry_p10_plus_longitudinal_followup_p90"

    t_start, t_end = truncate_yyyymm_bounds(observed_yyyymms, sdc.temporal_granularity)
    temporal_truncation = sdc.temporal_granularity if (t_start or t_end) else "not_available"

    suppressed_tables = sorted((suppressed_candidates or set()) - populated_tables_set)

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

    sdc_audit = SdcAuditTrace(
        min_cell_count=min_cell,
        person_rounding=sdc.person_rounding,
        record_rounding=sdc.record_rounding,
        individuals_status=individuals_status,  # type: ignore[arg-type]
        records_status=records_status,  # type: ignore[arg-type]
        suppressed_tables=suppressed_tables,
        age_method=age_method,
        temporal_truncation=temporal_truncation,
    )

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
        sdc_audit=sdc_audit,
    )
