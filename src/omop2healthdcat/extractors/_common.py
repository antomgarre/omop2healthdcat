"""Shared Achilles/DQD aggregation helpers used by directory and SQL extractors."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from ..models import DatasetProfile, DqdSummary, GovernanceConfig, SdcAuditTrace, SdcConfig
from ..privacy import (
    clamp_typical_age_bounds,
    percentiles_from_age_deciles,
    percentiles_from_age_histogram,
    suppress_and_round_with_status,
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

# Unstratified in-observation domain totals used strictly as fallback when *01 is absent
DOMAIN_TOTAL_RECORD_ANALYSES: dict[int, str] = {
    230: "visit_occurrence",
    430: "condition_occurrence",
    530: "death",
    630: "procedure_occurrence",
    730: "drug_exposure",
    830: "observation",
    1330: "visit_detail",
    1830: "measurement",
    2130: "device_exposure",
}

# Source-concept record counts (*_source_concept_id in stratum_1) for local coding-system discovery
SOURCE_CONCEPT_ANALYSES: dict[int, str] = {
    225: "visit_occurrence",
    325: "provider",
    425: "condition_occurrence",
    525: "death",
    625: "procedure_occurrence",
    725: "drug_exposure",
    825: "observation",
    1325: "visit_detail",
    1425: "payer_plan_period",
    1825: "measurement",
    2125: "device_exposure",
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

_AUX_RECORD_ANALYSES: frozenset[int] = frozenset(
    {301, 901, 1001, 1101, 1201, 1409, 1411} | set(SOURCE_CONCEPT_ANALYSES)
)
_AUX_PERSON_ANALYSES: frozenset[int] = frozenset({300, 1100, 1200})
_CONCEPT_STRATUM1_ANALYSES: frozenset[int] = frozenset(
    set(DOMAIN_RECORD_ANALYSES) | set(DOMAIN_PERSON_ANALYSES) | set(SOURCE_CONCEPT_ANALYSES)
)

ACHILLES_NEEDED_ANALYSIS_IDS: frozenset[int] = frozenset(
    {0, 1, 2, 4, 101, 111, 112, 116}
    | set(DOMAIN_RECORD_ANALYSES)
    | set(DOMAIN_TOTAL_RECORD_ANALYSES)
    | set(DOMAIN_PERSON_ANALYSES)
    | set(SOURCE_CONCEPT_ANALYSES)
    | set(AUXILIARY_TABLE_ANALYSES)
)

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


@dataclass
class AchillesSignals:
    """Mutable accumulator for raw Achilles signals prior to output-level SDC suppression."""

    raw_persons: int | None = None
    raw_records_by_domain: dict[str, int] = field(default_factory=dict)
    populated_tables: set[str] = field(default_factory=set)
    suppressed_candidates: set[str] = field(default_factory=set)
    upstream_censored_cells: int = 0
    dist_age_bounds: tuple[float | None, float | None] = (None, None)
    age_histogram_bins: list[tuple[int, int]] = field(default_factory=list)
    observed_age_decile_bins: list[tuple[int, int]] = field(default_factory=list)
    observed_yyyymms: list[str] = field(default_factory=list)
    has_gender: bool = False
    has_non_zero_race: bool = False
    referenced_concept_ids: set[int] = field(default_factory=set)


def table_for_analysis(analysis_id: int) -> str | None:
    """Return OMOP table name associated with an Achilles analysis_id, if any."""
    if analysis_id == 1:
        return "person"
    if analysis_id in (111, 112):
        return "observation_period"
    if analysis_id in DOMAIN_RECORD_ANALYSES:
        return DOMAIN_RECORD_ANALYSES[analysis_id][0]
    if analysis_id in DOMAIN_TOTAL_RECORD_ANALYSES:
        return DOMAIN_TOTAL_RECORD_ANALYSES[analysis_id]
    if analysis_id in DOMAIN_PERSON_ANALYSES:
        return DOMAIN_PERSON_ANALYSES[analysis_id]
    if analysis_id in SOURCE_CONCEPT_ANALYSES:
        return SOURCE_CONCEPT_ANALYSES[analysis_id]
    return AUXILIARY_TABLE_ANALYSES.get(analysis_id)


def accumulate_achilles_results(
    rows: Iterable[dict[str, Any]],
    sdc_cfg: SdcConfig,
    cdm_meta: dict[str, Any],
    signals: AchillesSignals,
) -> None:
    """Aggregate Achilles rows first and apply `min_cell_count` at table/concept boundaries."""
    min_cell = sdc_cfg.min_cell_count
    fallback_records_by_domain: dict[str, int] = {}
    aux_records_by_analysis: dict[tuple[str, int], int] = {}
    person_max_by_table: dict[str, int] = {}

    for row in rows:
        aid = safe_int(row.get("analysis_id"))
        cnt = safe_int(row.get("count_value"))
        if aid is None or cnt is None:
            continue

        s1 = str(row.get("stratum_1") or "").strip()

        # Analysis 0 stores CDM source name metadata (count_value is typically 1, not patient data)
        if aid == 0:
            if not cdm_meta.get("cdm_source_name") and s1:
                cdm_meta["cdm_source_name"] = s1
            continue

        mapped_tbl = table_for_analysis(aid)
        if cnt < 0:
            signals.upstream_censored_cells += 1
            if mapped_tbl:
                signals.suppressed_candidates.add(mapped_tbl)
            continue
        if cnt == 0:
            continue

        if aid == 1:
            signals.raw_persons = cnt
            if cnt >= min_cell:
                signals.populated_tables.add("person")
            else:
                signals.suppressed_candidates.add("person")
            continue

        if aid == 2:
            if s1 and s1 != "0" and cnt >= min_cell:
                signals.has_gender = True
            continue

        if aid == 4:
            if s1 and s1 != "0" and cnt >= min_cell:
                signals.has_non_zero_race = True
            continue

        if aid == 101:
            age_val = safe_int(s1)
            if age_val is not None:
                signals.age_histogram_bins.append((age_val, cnt))
            continue

        if aid in (111, 112):
            if len(s1) == 6 and s1.isdigit():
                if cnt >= min_cell:
                    signals.observed_yyyymms.append(s1)
                    signals.populated_tables.add("observation_period")
                else:
                    signals.suppressed_candidates.add("observation_period")
            continue

        if aid == 116:
            decile = safe_int(row.get("stratum_3"))
            if decile is not None and 0 <= decile <= 12:
                signals.observed_age_decile_bins.append((decile, cnt))
            continue

        # Aggregate disjoint event record counts BEFORE applying small-cell suppression
        if aid in DOMAIN_RECORD_ANALYSES:
            tbl, _ = DOMAIN_RECORD_ANALYSES[aid]
            signals.raw_records_by_domain[tbl] = signals.raw_records_by_domain.get(tbl, 0) + cnt
        elif aid in DOMAIN_TOTAL_RECORD_ANALYSES:
            tbl = DOMAIN_TOTAL_RECORD_ANALYSES[aid]
            fallback_records_by_domain[tbl] = max(fallback_records_by_domain.get(tbl, 0), cnt)

        if aid in _AUX_RECORD_ANALYSES:
            tbl = SOURCE_CONCEPT_ANALYSES.get(aid) or AUXILIARY_TABLE_ANALYSES[aid]
            key = (tbl, aid)
            aux_records_by_analysis[key] = aux_records_by_analysis.get(key, 0) + cnt

        if aid in DOMAIN_PERSON_ANALYSES or aid in _AUX_PERSON_ANALYSES:
            tbl = DOMAIN_PERSON_ANALYSES.get(aid) or AUXILIARY_TABLE_ANALYSES[aid]
            person_max_by_table[tbl] = max(person_max_by_table.get(tbl, 0), cnt)

        # Gate individual concept_id references strictly by min_cell_count to avoid rare-vocab leaks
        if aid in _CONCEPT_STRATUM1_ANALYSES and cnt >= min_cell:
            cid = safe_int(s1)
            if cid and cid > 0:
                signals.referenced_concept_ids.add(cid)

    for tbl, f_cnt in fallback_records_by_domain.items():
        if tbl not in signals.raw_records_by_domain:
            signals.raw_records_by_domain[tbl] = f_cnt

    for tbl, dom_total in signals.raw_records_by_domain.items():
        if dom_total >= min_cell:
            signals.populated_tables.add(tbl)
        elif dom_total > 0:
            signals.suppressed_candidates.add(tbl)

    for (tbl, _), aux_total in aux_records_by_analysis.items():
        if aux_total >= min_cell:
            signals.populated_tables.add(tbl)
        elif aux_total > 0:
            signals.suppressed_candidates.add(tbl)

    for tbl, p_max in person_max_by_table.items():
        if p_max >= min_cell:
            signals.populated_tables.add(tbl)
        elif p_max > 0:
            signals.suppressed_candidates.add(tbl)


def accumulate_achilles_dist(
    rows: Iterable[dict[str, Any]],
    sdc_cfg: SdcConfig,
    signals: AchillesSignals,
) -> None:
    """Extract pre-computed entry-age percentiles from Achilles analysis 103."""
    for row in rows:
        aid = safe_int(row.get("analysis_id"))
        cnt = safe_int(row.get("count_value"))
        if cnt is not None and cnt < 0:
            signals.upstream_censored_cells += 1
            continue
        if cnt is not None and cnt < sdc_cfg.min_cell_count:
            continue
        if aid == 103 and signals.dist_age_bounds == (None, None):
            signals.dist_age_bounds = (
                safe_float(row.get("p10_value")),
                safe_float(row.get("p90_value")),
            )


def apply_governance_to_profile(profile: DatasetProfile, gov: GovernanceConfig) -> DatasetProfile:
    """Apply explicit governance typical-age overrides to a DatasetProfile consistently."""
    if gov.min_typical_age_override is None and gov.max_typical_age_override is None:
        return profile

    eff_min = (
        gov.min_typical_age_override
        if gov.min_typical_age_override is not None
        else profile.min_typical_age
    )
    eff_max = (
        gov.max_typical_age_override
        if gov.max_typical_age_override is not None
        else profile.max_typical_age
    )
    if eff_min is not None and eff_max is not None and eff_min > eff_max:
        raise ValueError(
            f"Effective typical age range is invalid: min_typical_age ({eff_min}) "
            f"> max_typical_age ({eff_max})."
        )

    dpv_types = list(profile.personal_data_types)
    age_dpv = f"{DPV_PD_BASE}Age"
    if (eff_min is not None or eff_max is not None) and age_dpv not in dpv_types:
        dpv_types.insert(0, age_dpv)

    new_audit = (
        profile.sdc_audit.model_copy(update={"age_method": "governance_override"})
        if profile.sdc_audit is not None
        else None
    )
    return profile.model_copy(
        update={
            "min_typical_age": eff_min,
            "max_typical_age": eff_max,
            "personal_data_types": dpv_types,
            "sdc_audit": new_audit,
        }
    )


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
    suppressed_candidates: set[str] | None = None,
    observed_age_decile_bins: list[tuple[int, int]] | None = None,
    upstream_censored_cells: int = 0,
    extraction_warnings: list[str] | None = None,
) -> DatasetProfile:
    """Assemble and privacy-sanitize a DatasetProfile from raw extracted signals."""
    min_cell = sdc.min_cell_count

    safe_persons, individuals_status = suppress_and_round_with_status(
        raw_persons, min_cell, sdc.person_rounding
    )

    raw_total_records = sum(v for v in raw_records_by_domain.values() if v and v > 0)
    has_records = raw_total_records > 0
    safe_records, records_status = suppress_and_round_with_status(
        raw_total_records if has_records else None,
        min_cell,
        sdc.record_rounding,
    )

    min_age: int | None = None
    max_age: int | None = None
    age_method = "not_available"
    if sdc.age_basis == "observed_person_years":
        min_age, max_age = percentiles_from_age_deciles(
            observed_age_decile_bins or [],
            p_low=sdc.age_lower_percentile,
            p_high=sdc.age_upper_percentile,
            min_cell_count=min_cell,
        )
        if min_age is not None or max_age is not None:
            age_method = "achilles_116_person_year_decile_p10_p90"
    else:
        min_age, max_age = clamp_typical_age_bounds(*dist_age_bounds)
        if min_age is not None or max_age is not None:
            age_method = "achilles_103_entry_age_p10_p90"
        if (min_age is None or max_age is None) and age_histogram_bins:
            h_low, h_high = percentiles_from_age_histogram(
                age_histogram_bins,
                p_low=sdc.age_lower_percentile,
                p_high=sdc.age_upper_percentile,
                min_cell_count=min_cell,
            )
            if min_age is None and max_age is None and (h_low is not None or h_high is not None):
                age_method = "achilles_101_entry_histogram_p10_p90"
            min_age = min_age if min_age is not None else h_low
            max_age = max_age if max_age is not None else h_high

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
        individuals_status=individuals_status,
        records_status=records_status,
        suppressed_tables=suppressed_tables,
        upstream_censored_cells=upstream_censored_cells,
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
        extraction_warnings=list(extraction_warnings or []),
        dqd=dqd,
        sdc_audit=sdc_audit,
    )
