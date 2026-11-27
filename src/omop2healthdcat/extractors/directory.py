"""OMOP CDM / Achilles / ARES directory-based extractor (zero SQL access required)."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from ..models import DatasetProfile, SdcConfig
from ._common import (
    AUXILIARY_TABLE_ANALYSES,
    DOMAIN_PERSON_ANALYSES,
    DOMAIN_RECORD_ANALYSES,
    build_profile_from_signals,
    metadata_from_dqd,
    normalize_dict_keys,
    parse_dqd_payload,
    safe_float,
    safe_int,
    table_for_analysis,
)

ARES_DOMAIN_SUMMARY_PREFIX = "domain-summary-"


def _read_csv_rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fp:
        return [normalize_dict_keys(row) for row in csv.DictReader(fp)]


def _read_json_file(path: Path) -> Any:
    if not path.is_file():
        return None
    with path.open(encoding="utf-8") as fp:
        return json.load(fp)


def _extract_ares_summary_value(summary_rows: list[dict[str, Any]], key_substr: str) -> Any:
    for row in summary_rows:
        norm = normalize_dict_keys(row)
        attr = str(norm.get("attribute_name") or "").lower()
        if key_substr in attr:
            return norm.get("attribute_value")
    return None


def extract_from_directory(dir_path: Path, sdc: SdcConfig | None = None) -> DatasetProfile:
    """Extract a privacy-safe DatasetProfile from an Achilles CSV and/or OHDSI ARES folder."""
    if not dir_path.is_dir():
        raise FileNotFoundError(f"Input directory does not exist: {dir_path}")

    sdc_cfg = sdc or SdcConfig()

    # 1. DQD summary (also provides fallback cdm_source metadata in ARES exports)
    dqd_payload = _read_json_file(dir_path / "dq-result.json") or _read_json_file(
        dir_path / "dq-result_camel.json"
    )
    dqd = parse_dqd_payload(dqd_payload) if isinstance(dqd_payload, dict) else None

    # 2. CDM source metadata (cdm_source.csv / cdmsource.csv / DQD fallback)
    cdm_meta: dict[str, Any] = {}
    for fname in ("cdm_source.csv", "cdmsource.csv"):
        rows = _read_csv_rows(dir_path / fname)
        if rows:
            cdm_meta = rows[0]
            break
    if not cdm_meta and isinstance(dqd_payload, dict):
        cdm_meta = metadata_from_dqd(dqd_payload)

    # 3. Signals from Achilles raw CSVs (achilles_results.csv / achilles_results_dist.csv)
    raw_persons: int | None = None
    raw_records_by_domain: dict[str, int] = {}
    populated_tables: set[str] = set()
    suppressed_candidates: set[str] = set()
    dist_age_bounds: tuple[float | None, float | None] = (None, None)
    obs_length_p90_days: float | None = None
    age_histogram_bins: list[tuple[int, int]] = []
    observed_age_decile_bins: list[tuple[int, int]] = []
    observed_yyyymms: list[str] = []
    has_gender = False
    has_non_zero_race = False
    referenced_concept_ids: set[int] = set()

    achilles_rows = _read_csv_rows(dir_path / "achilles_results.csv")
    for row in achilles_rows:
        aid = safe_int(row.get("analysis_id"))
        cnt = safe_int(row.get("count_value"))
        if aid is None or cnt is None:
            continue

        mapped_tbl = table_for_analysis(aid)
        if cnt < 0 or (0 < cnt < sdc_cfg.min_cell_count):
            if mapped_tbl:
                suppressed_candidates.add(mapped_tbl)
            continue
        if cnt == 0:
            continue

        s1 = str(row.get("stratum_1") or "").strip()

        if aid == 0 and not cdm_meta.get("cdm_source_name") and s1:
            cdm_meta["cdm_source_name"] = s1
        elif aid == 1:
            raw_persons = cnt
            populated_tables.add("person")
        elif aid == 2:
            if s1 and s1 != "0":
                has_gender = True
        elif aid == 4:
            if s1 and s1 != "0":
                has_non_zero_race = True
        elif aid == 101:
            age_val = safe_int(s1)
            if age_val is not None:
                age_histogram_bins.append((age_val, cnt))
        elif aid in (111, 112):
            if len(s1) == 6 and s1.isdigit():
                observed_yyyymms.append(s1)
                populated_tables.add("observation_period")
        elif aid == 116:
            decile = safe_int(row.get("stratum_3"))
            if decile is not None and 0 <= decile <= 12:
                observed_age_decile_bins.append((decile * 10, cnt))
        elif aid in DOMAIN_RECORD_ANALYSES:
            tbl, _ = DOMAIN_RECORD_ANALYSES[aid]
            raw_records_by_domain[tbl] = raw_records_by_domain.get(tbl, 0) + cnt
            populated_tables.add(tbl)
        elif aid in DOMAIN_PERSON_ANALYSES:
            tbl = DOMAIN_PERSON_ANALYSES[aid]
            populated_tables.add(tbl)
            cid = safe_int(s1)
            if cid and cid > 0:
                referenced_concept_ids.add(cid)
        elif aid in AUXILIARY_TABLE_ANALYSES:
            populated_tables.add(AUXILIARY_TABLE_ANALYSES[aid])

    dist_rows = _read_csv_rows(dir_path / "achilles_results_dist.csv")
    for row in dist_rows:
        aid = safe_int(row.get("analysis_id"))
        cnt = safe_int(row.get("count_value"))
        if cnt is not None and cnt < sdc_cfg.min_cell_count:
            continue
        if aid == 103 and dist_age_bounds == (None, None):
            dist_age_bounds = (
                safe_float(row.get("p10_value")),
                safe_float(row.get("p90_value")),
            )
        elif aid == 105 and obs_length_p90_days is None:
            obs_length_p90_days = safe_float(row.get("p90_value"))

    # 4. Native OHDSI ARES folder support (person.json, observationperiod.json, records-by-domain)
    person_json = _read_json_file(dir_path / "person.json")
    if isinstance(person_json, dict):
        p_norm = normalize_dict_keys(person_json)
        if raw_persons is None and isinstance(p_norm.get("summary"), list):
            p_cnt = safe_int(_extract_ares_summary_value(p_norm["summary"], "number of persons"))
            if p_cnt is not None:
                raw_persons = p_cnt
                if p_cnt >= sdc_cfg.min_cell_count:
                    populated_tables.add("person")
                elif p_cnt > 0 or p_cnt < 0:
                    suppressed_candidates.add("person")
        if raw_persons is None and isinstance(p_norm.get("birth_year_data"), list):
            total_by = sum(
                safe_int(normalize_dict_keys(r).get("count_person")) or 0
                for r in p_norm["birth_year_data"]
            )
            if total_by > 0:
                raw_persons = total_by
                if total_by >= sdc_cfg.min_cell_count:
                    populated_tables.add("person")
                else:
                    suppressed_candidates.add("person")
        if not has_gender and isinstance(p_norm.get("gender_data"), list):
            has_gender = any(
                (safe_int(normalize_dict_keys(r).get("count_value")) or 0) >= sdc_cfg.min_cell_count
                for r in p_norm["gender_data"]
            )
        if not has_non_zero_race and isinstance(p_norm.get("race_data"), list):
            for r in p_norm["race_data"]:
                rn = normalize_dict_keys(r)
                cname = str(rn.get("concept_name") or "").lower()
                cval = safe_int(rn.get("count_value")) or 0
                if cval >= sdc_cfg.min_cell_count and "no matching" not in cname:
                    has_non_zero_race = True

    op_json = _read_json_file(dir_path / "observationperiod.json")
    if isinstance(op_json, dict):
        op_norm = normalize_dict_keys(op_json)
        if not age_histogram_bins and isinstance(op_norm.get("age_at_first_observation"), list):
            for r in op_norm["age_at_first_observation"]:
                rn = normalize_dict_keys(r)
                idx = safe_int(rn.get("interval_index"))
                cval = safe_int(rn.get("count_value"))
                if idx is not None and cval is not None and cval > 0:
                    age_histogram_bins.append((idx, cval))
        if not observed_yyyymms and isinstance(op_norm.get("observed_by_month"), list):
            for r in op_norm["observed_by_month"]:
                rn = normalize_dict_keys(r)
                my = str(rn.get("month_year") or "").strip()
                cval = safe_int(rn.get("count_value")) or 0
                if my and cval >= sdc_cfg.min_cell_count:
                    observed_yyyymms.append(my)
                    populated_tables.add("observation_period")

    if not raw_records_by_domain:
        for row in _read_csv_rows(dir_path / "records-by-domain.csv"):
            dom = str(row.get("domain") or "").strip().lower()
            cnt = safe_int(row.get("count_records"))
            if dom and cnt is not None:
                if cnt >= sdc_cfg.min_cell_count:
                    if dom not in {"drug_era", "condition_era"}:
                        raw_records_by_domain[dom] = cnt
                    populated_tables.add(dom)
                elif cnt != 0:
                    suppressed_candidates.add(dom)

    for csv_path in dir_path.glob(f"{ARES_DOMAIN_SUMMARY_PREFIX}*.csv"):
        tbl = csv_path.stem[len(ARES_DOMAIN_SUMMARY_PREFIX) :].lower()
        rows = _read_csv_rows(csv_path)
        if rows:
            populated_tables.add(tbl)

    # 5. Vocabularies from optional vocabularies.csv or referenced concepts in concept.csv
    vocab_ids: set[str] = set()
    for row in _read_csv_rows(dir_path / "vocabularies.csv"):
        vid = row.get("vocabulary_id")
        if not vid:
            continue
        cnt_raw = (
            row.get("record_count")
            or row.get("count_value")
            or row.get("person_count")
            or row.get("concept_count")
        )
        if cnt_raw is not None and str(cnt_raw).strip() != "":
            cnt_val = safe_int(cnt_raw)
            if cnt_val is None or cnt_val < sdc_cfg.min_cell_count:
                continue
        vocab_ids.add(str(vid).strip())

    if referenced_concept_ids:
        for row in _read_csv_rows(dir_path / "concept.csv"):
            cid = safe_int(row.get("concept_id"))
            vid = row.get("vocabulary_id")
            if vid and cid is not None and cid in referenced_concept_ids:
                vocab_ids.add(str(vid).strip())

    if not cdm_meta and not achilles_rows and person_json is None and not raw_records_by_domain:
        raise ValueError(f"No OMOP/Achilles/ARES metadata files found in directory: {dir_path}")

    return build_profile_from_signals(
        cdm_meta=cdm_meta,
        sdc=sdc_cfg,
        raw_persons=raw_persons,
        raw_records_by_domain=raw_records_by_domain,
        populated_tables_set=populated_tables,
        dist_age_bounds=dist_age_bounds,
        age_histogram_bins=age_histogram_bins,
        observed_yyyymms=observed_yyyymms,
        has_gender=has_gender,
        has_non_zero_race=has_non_zero_race,
        vocab_ids=vocab_ids,
        dqd=dqd,
        suppressed_candidates=suppressed_candidates,
        obs_length_p90_days=obs_length_p90_days,
        observed_age_decile_bins=observed_age_decile_bins,
    )
