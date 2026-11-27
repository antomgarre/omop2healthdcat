"""OMOP CDM / Achilles / ARES directory-based extractor (zero SQL access required)."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from ..models import DatasetProfile, SdcConfig
from ._common import (
    AchillesSignals,
    accumulate_achilles_dist,
    accumulate_achilles_results,
    build_profile_from_signals,
    metadata_from_dqd,
    normalize_dict_keys,
    parse_dqd_payload,
    safe_int,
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
    signals = AchillesSignals()
    achilles_rows = _read_csv_rows(dir_path / "achilles_results.csv")
    accumulate_achilles_results(achilles_rows, sdc_cfg, cdm_meta, signals)

    dist_rows = _read_csv_rows(dir_path / "achilles_results_dist.csv")
    accumulate_achilles_dist(dist_rows, sdc_cfg, signals)

    # 4. Native OHDSI ARES folder support (person.json, observationperiod.json, records-by-domain)
    person_json = _read_json_file(dir_path / "person.json")
    if isinstance(person_json, dict):
        p_norm = normalize_dict_keys(person_json)
        if signals.raw_persons is None and isinstance(p_norm.get("summary"), list):
            p_cnt = safe_int(_extract_ares_summary_value(p_norm["summary"], "number of persons"))
            if p_cnt is not None:
                if p_cnt < 0:
                    signals.upstream_censored_cells += 1
                    signals.suppressed_candidates.add("person")
                else:
                    signals.raw_persons = p_cnt
                    if p_cnt >= sdc_cfg.min_cell_count:
                        signals.populated_tables.add("person")
                    elif p_cnt > 0:
                        signals.suppressed_candidates.add("person")
        if signals.raw_persons is None and isinstance(p_norm.get("birth_year_data"), list):
            total_by = sum(
                max(0, safe_int(normalize_dict_keys(r).get("count_person")) or 0)
                for r in p_norm["birth_year_data"]
            )
            if total_by > 0:
                signals.raw_persons = total_by
                if total_by >= sdc_cfg.min_cell_count:
                    signals.populated_tables.add("person")
                else:
                    signals.suppressed_candidates.add("person")
        if not signals.has_gender and isinstance(p_norm.get("gender_data"), list):
            signals.has_gender = any(
                (safe_int(normalize_dict_keys(r).get("count_value")) or 0) >= sdc_cfg.min_cell_count
                for r in p_norm["gender_data"]
            )
        if not signals.has_non_zero_race and isinstance(p_norm.get("race_data"), list):
            for r in p_norm["race_data"]:
                rn = normalize_dict_keys(r)
                cname = str(rn.get("concept_name") or "").lower()
                cval = safe_int(rn.get("count_value")) or 0
                if cval >= sdc_cfg.min_cell_count and "no matching" not in cname:
                    signals.has_non_zero_race = True

    op_json = _read_json_file(dir_path / "observationperiod.json")
    if isinstance(op_json, dict):
        op_norm = normalize_dict_keys(op_json)
        if not signals.age_histogram_bins and isinstance(
            op_norm.get("age_at_first_observation"), list
        ):
            for r in op_norm["age_at_first_observation"]:
                rn = normalize_dict_keys(r)
                idx = safe_int(rn.get("interval_index"))
                hist_cnt = safe_int(rn.get("count_value"))
                if idx is not None and hist_cnt is not None and hist_cnt > 0:
                    signals.age_histogram_bins.append((idx, hist_cnt))
        if not signals.observed_yyyymms and isinstance(op_norm.get("observed_by_month"), list):
            for r in op_norm["observed_by_month"]:
                rn = normalize_dict_keys(r)
                my = str(rn.get("month_year") or "").strip()
                cval = safe_int(rn.get("count_value")) or 0
                if my and cval >= sdc_cfg.min_cell_count:
                    signals.observed_yyyymms.append(my)
                    signals.populated_tables.add("observation_period")

    if not signals.raw_records_by_domain:
        for row in _read_csv_rows(dir_path / "records-by-domain.csv"):
            dom = str(row.get("domain") or "").strip().lower()
            cnt = safe_int(row.get("count_records"))
            if not dom or cnt is None:
                continue
            if cnt < 0:
                signals.upstream_censored_cells += 1
                signals.suppressed_candidates.add(dom)
            elif cnt > 0:
                if dom not in {"drug_era", "condition_era"}:
                    signals.raw_records_by_domain[dom] = cnt
                if cnt >= sdc_cfg.min_cell_count:
                    signals.populated_tables.add(dom)
                else:
                    signals.suppressed_candidates.add(dom)

    for csv_path in dir_path.glob(f"{ARES_DOMAIN_SUMMARY_PREFIX}*.csv"):
        tbl = csv_path.stem[len(ARES_DOMAIN_SUMMARY_PREFIX) :].lower()
        rows = _read_csv_rows(csv_path)
        if rows:
            signals.populated_tables.add(tbl)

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

    if signals.referenced_concept_ids:
        for row in _read_csv_rows(dir_path / "concept.csv"):
            cid = safe_int(row.get("concept_id"))
            vid = row.get("vocabulary_id")
            if vid and cid is not None and cid in signals.referenced_concept_ids:
                vocab_ids.add(str(vid).strip())

    if (
        not cdm_meta
        and not achilles_rows
        and person_json is None
        and not signals.raw_records_by_domain
    ):
        raise ValueError(f"No OMOP/Achilles/ARES metadata files found in directory: {dir_path}")

    return build_profile_from_signals(
        cdm_meta=cdm_meta,
        sdc=sdc_cfg,
        raw_persons=signals.raw_persons,
        raw_records_by_domain=signals.raw_records_by_domain,
        populated_tables_set=signals.populated_tables,
        dist_age_bounds=signals.dist_age_bounds,
        age_histogram_bins=signals.age_histogram_bins,
        observed_yyyymms=signals.observed_yyyymms,
        has_gender=signals.has_gender,
        has_non_zero_race=signals.has_non_zero_race,
        vocab_ids=vocab_ids,
        dqd=dqd,
        suppressed_candidates=signals.suppressed_candidates,
        observed_age_decile_bins=signals.observed_age_decile_bins,
        upstream_censored_cells=signals.upstream_censored_cells,
    )
