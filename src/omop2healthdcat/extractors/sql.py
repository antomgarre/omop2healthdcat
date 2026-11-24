"""Read-only SQL extractor supporting PostgreSQL, SQLite (SQLAlchemy), and DuckDB."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import duckdb
from sqlalchemy import create_engine, text

from ..models import DatasetProfile, DqdSummary, SdcConfig
from ._common import (
    AUXILIARY_TABLE_ANALYSES,
    DOMAIN_PERSON_ANALYSES,
    DOMAIN_RECORD_ANALYSES,
    build_profile_from_signals,
    normalize_dict_keys,
    parse_dqd_payload,
    safe_float,
    safe_int,
    table_for_analysis,
)


def _qualify(table: str, schema: str | None) -> str:
    return f"{schema}.{table}" if schema else table


def _is_duckdb_url(db_url: str) -> bool:
    return db_url.startswith("duckdb://") or db_url.endswith((".duckdb", ".ddb"))


def _resolve_duckdb_path(db_url: str) -> str:
    if db_url.startswith("duckdb:///"):
        return db_url[len("duckdb:///") :]
    if db_url.startswith("duckdb://"):
        return db_url[len("duckdb://") :]
    return db_url


class _SqlAdapter:
    """Thin read-only query wrapper normalizing DuckDB and SQLAlchemy backends."""

    def __init__(self, db_url: str) -> None:
        self._is_duckdb = _is_duckdb_url(db_url)
        if self._is_duckdb:
            self._duck_conn = duckdb.connect(_resolve_duckdb_path(db_url), read_only=True)
            self._engine = None
            self._sa_conn = None
        else:
            self._duck_conn = None
            self._engine = create_engine(db_url)
            self._sa_conn = self._engine.connect()

    def query_dicts(self, sql: str) -> list[dict[str, Any]]:
        if self._is_duckdb:
            assert self._duck_conn is not None
            cur = self._duck_conn.execute(sql)
            cols = [desc[0].lower() for desc in cur.description]
            return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]
        assert self._sa_conn is not None
        res = self._sa_conn.execute(text(sql))
        cols = [str(c).lower() for c in res.keys()]  # SQLAlchemy Result.keys(), not a dict
        return [dict(zip(cols, row, strict=True)) for row in res.fetchall()]

    def rollback_if_needed(self) -> None:
        """Reset aborted transaction state on PostgreSQL after optional table probing."""
        if self._sa_conn is not None:
            try:
                self._sa_conn.rollback()
            except Exception:
                pass

    def close(self) -> None:
        if self._duck_conn is not None:
            self._duck_conn.close()
        if self._sa_conn is not None:
            self._sa_conn.close()
        if self._engine is not None:
            self._engine.dispose()

    def __enter__(self) -> _SqlAdapter:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def extract_from_sql(
    db_url: str,
    sdc: SdcConfig | None = None,
    *,
    cdm_schema: str | None = None,
    results_schema: str | None = None,
    vocab_schema: str | None = None,
    dqd_json_path: Path | None = None,
    dqd_table: str = "dqdashboard_results",
) -> DatasetProfile:
    """Extract a privacy-safe DatasetProfile via read-only SQL queries on OMOP + Achilles."""
    sdc_cfg = sdc or SdcConfig()
    eff_results_schema = results_schema or cdm_schema
    eff_vocab_schema = vocab_schema or cdm_schema

    cdm_meta: dict[str, Any] = {}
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
    vocab_ids: set[str] = set()
    dqd: DqdSummary | None = None

    if dqd_json_path and dqd_json_path.is_file():
        with dqd_json_path.open(encoding="utf-8") as fp:
            dqd = parse_dqd_payload(json.load(fp))

    needed_ids = (
        {0, 1, 2, 4, 101, 111, 112, 116}
        | set(DOMAIN_RECORD_ANALYSES)
        | set(DOMAIN_PERSON_ANALYSES)
        | set(AUXILIARY_TABLE_ANALYSES)
    )
    id_list_sql = ", ".join(str(i) for i in sorted(needed_ids))

    with _SqlAdapter(db_url) as db:
        cdm_src_tbl = _qualify("cdm_source", cdm_schema)
        try:
            src_rows = db.query_dicts(f"SELECT * FROM {cdm_src_tbl} LIMIT 1")
            if src_rows:
                cdm_meta = normalize_dict_keys(src_rows[0])
        except Exception:
            db.rollback_if_needed()
            cdm_meta = {}

        ar_tbl = _qualify("achilles_results", eff_results_schema)
        try:
            ar_rows = db.query_dicts(
                f"SELECT analysis_id, stratum_1, stratum_3, count_value FROM {ar_tbl} "
                f"WHERE analysis_id IN ({id_list_sql})"
            )
        except Exception:
            db.rollback_if_needed()
            # Backward-compatible query for minimal tables missing stratum_3
            ar_rows = db.query_dicts(
                f"SELECT analysis_id, stratum_1, count_value FROM {ar_tbl} "
                f"WHERE analysis_id IN ({id_list_sql})"
            )

        for row in ar_rows:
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
            elif aid == 2 and s1 and s1 != "0":
                has_gender = True
            elif aid == 4 and s1 and s1 != "0":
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

        ard_tbl = _qualify("achilles_results_dist", eff_results_schema)
        try:
            dist_rows = db.query_dicts(
                f"SELECT analysis_id, count_value, p10_value, p90_value FROM {ard_tbl} "
                f"WHERE analysis_id IN (103, 105)"
            )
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
        except Exception:
            db.rollback_if_needed()

        if referenced_concept_ids:
            concept_tbl = _qualify("concept", eff_vocab_schema)
            id_chunks = sorted(referenced_concept_ids)
            for i in range(0, len(id_chunks), 500):
                chunk_sql = ", ".join(str(c) for c in id_chunks[i : i + 500])
                try:
                    c_rows = db.query_dicts(
                        f"SELECT DISTINCT vocabulary_id FROM {concept_tbl} "
                        f"WHERE concept_id IN ({chunk_sql})"
                    )
                    for r in c_rows:
                        if r.get("vocabulary_id"):
                            vocab_ids.add(str(r["vocabulary_id"]).strip())
                except Exception:
                    db.rollback_if_needed()
                    break

        if dqd is None:
            dqd_tbl = _qualify(dqd_table, eff_results_schema)
            try:
                dq_rows = db.query_dicts(
                    f"SELECT COUNT(*) AS total_checks, "
                    f"SUM(CASE WHEN failed = 1 THEN 1 ELSE 0 END) AS failed_checks, "
                    f"SUM(CASE WHEN not_applicable = 1 THEN 1 ELSE 0 END) AS na_checks "
                    f"FROM {dqd_tbl}"
                )
                if dq_rows:
                    total = safe_int(dq_rows[0].get("total_checks")) or 0
                    failed = safe_int(dq_rows[0].get("failed_checks")) or 0
                    na = safe_int(dq_rows[0].get("na_checks")) or 0
                    if total > 0:
                        passed = max(0, total - failed - na)
                        denom = max(1, total - na)
                        dqd = DqdSummary(
                            pct_passed=round(100.0 * passed / denom, 2),
                            total_checks=total,
                            passed_checks=passed,
                            failed_checks=failed,
                        )
            except Exception:
                db.rollback_if_needed()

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
