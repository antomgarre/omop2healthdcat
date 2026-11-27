"""Read-only SQL extractor supporting PostgreSQL, SQLite (SQLAlchemy), and DuckDB."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

import duckdb
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, Engine, make_url

from ..models import DatasetProfile, DqdSummary, SdcConfig
from ._common import (
    ACHILLES_NEEDED_ANALYSIS_IDS,
    AchillesSignals,
    accumulate_achilles_dist,
    accumulate_achilles_results,
    build_profile_from_signals,
    normalize_dict_keys,
    parse_dqd_payload,
    safe_int,
)

_SQL_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _validate_sql_identifier(name: str, param_name: str) -> str:
    """Validate SQL schema or table identifier strictly against injection/metacharacters."""
    cleaned = name.strip()
    if not _SQL_IDENT_RE.fullmatch(cleaned):
        raise ValueError(
            f"Invalid SQL identifier for '{param_name}': {name!r}. "
            "Only ASCII letters, digits, and underscores are permitted."
        )
    return cleaned


def _qualify(table: str, schema: str | None) -> str:
    safe_tbl = _validate_sql_identifier(table, "table")
    if schema is None:
        return safe_tbl
    safe_schema = _validate_sql_identifier(schema, "schema")
    return f"{safe_schema}.{safe_tbl}"


def _is_duckdb_url(db_url: str) -> bool:
    return db_url.startswith("duckdb://") or db_url.endswith((".duckdb", ".ddb"))


def _resolve_duckdb_path(db_url: str) -> str:
    if db_url.startswith("duckdb:///"):
        return db_url[len("duckdb:///") :]
    if db_url.startswith("duckdb://"):
        return db_url[len("duckdb://") :]
    return db_url


class _SqlAdapter:
    """Read-only query wrapper enforcing session-level read-only access where supported."""

    def __init__(self, db_url: str) -> None:
        self._is_duckdb = _is_duckdb_url(db_url)
        self._duck_conn: Any = None
        self._engine: Engine | None = None
        self._sa_conn: Connection | None = None
        if self._is_duckdb:
            self._duck_conn = duckdb.connect(_resolve_duckdb_path(db_url), read_only=True)
            return
        parsed_url = make_url(db_url)
        backend = parsed_url.get_backend_name()

        if (
            backend == "sqlite"
            and parsed_url.database
            and parsed_url.database != ":memory:"
            and not parsed_url.database.startswith("file:")
            and parsed_url.query.get("uri") != "true"
        ):
            ro_uri = f"{Path(parsed_url.database).resolve().as_uri()}?mode=ro"
            self._engine = create_engine(
                "sqlite://",
                creator=lambda: sqlite3.connect(ro_uri, uri=True),
            )
            self._sa_conn = self._engine.connect()
        elif backend == "postgresql":
            self._engine = create_engine(db_url)
            self._sa_conn = self._engine.connect().execution_options(postgresql_readonly=True)
        else:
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

    def query_first_dict(self, sql: str) -> dict[str, Any] | None:
        """Fetch at most one row using ANSI SQL without vendor-specific LIMIT/TOP/FETCH syntax."""
        if self._is_duckdb:
            assert self._duck_conn is not None
            cur = self._duck_conn.execute(sql)
            cols = [desc[0].lower() for desc in cur.description]
            row = cur.fetchone()
            return dict(zip(cols, row, strict=True)) if row is not None else None
        assert self._sa_conn is not None
        res = self._sa_conn.execute(text(sql))
        cols = [str(c).lower() for c in res.keys()]
        row = res.fetchone()
        res.close()
        return dict(zip(cols, row, strict=True)) if row is not None else None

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
    if cdm_schema is not None:
        cdm_schema = _validate_sql_identifier(cdm_schema, "cdm_schema")
    if results_schema is not None:
        results_schema = _validate_sql_identifier(results_schema, "results_schema")
    if vocab_schema is not None:
        vocab_schema = _validate_sql_identifier(vocab_schema, "vocab_schema")
    dqd_table = _validate_sql_identifier(dqd_table, "dqd_table")

    eff_results_schema = results_schema or cdm_schema
    eff_vocab_schema = vocab_schema or cdm_schema

    cdm_meta: dict[str, Any] = {}
    signals = AchillesSignals()
    vocab_ids: set[str] = set()
    extraction_warnings: list[str] = []
    dqd: DqdSummary | None = None

    if dqd_json_path and dqd_json_path.is_file():
        with dqd_json_path.open(encoding="utf-8") as fp:
            dqd = parse_dqd_payload(json.load(fp))

    id_list_sql = ", ".join(str(i) for i in sorted(ACHILLES_NEEDED_ANALYSIS_IDS))

    with _SqlAdapter(db_url) as db:
        cdm_src_tbl = _qualify("cdm_source", cdm_schema)
        try:
            first_src = db.query_first_dict(f"SELECT * FROM {cdm_src_tbl}")
            if first_src:
                cdm_meta = normalize_dict_keys(first_src)
        except Exception as exc:
            db.rollback_if_needed()
            cdm_meta = {}
            extraction_warnings.append(
                f"Optional table '{cdm_src_tbl}' could not be read ({type(exc).__name__}); "
                "using fallback source metadata."
            )

        ar_tbl = _qualify("achilles_results", eff_results_schema)
        try:
            ar_rows = db.query_dicts(
                f"SELECT analysis_id, stratum_1, stratum_3, count_value FROM {ar_tbl} "
                f"WHERE analysis_id IN ({id_list_sql})"
            )
        except Exception as exc:
            if "stratum_3" not in str(exc).lower():
                raise
            db.rollback_if_needed()
            extraction_warnings.append(
                f"Table '{ar_tbl}' lacks column 'stratum_3'; analysis 116 age deciles unavailable."
            )
            ar_rows = db.query_dicts(
                f"SELECT analysis_id, stratum_1, count_value FROM {ar_tbl} "
                f"WHERE analysis_id IN ({id_list_sql})"
            )

        accumulate_achilles_results(ar_rows, sdc_cfg, cdm_meta, signals)

        ard_tbl = _qualify("achilles_results_dist", eff_results_schema)
        try:
            dist_rows = db.query_dicts(
                f"SELECT analysis_id, count_value, p10_value, p90_value FROM {ard_tbl} "
                f"WHERE analysis_id = 103"
            )
            accumulate_achilles_dist(dist_rows, sdc_cfg, signals)
        except Exception as exc:
            db.rollback_if_needed()
            extraction_warnings.append(
                f"Optional table '{ard_tbl}' could not be read ({type(exc).__name__}); "
                "falling back to histogram/decile age analyses if available."
            )

        if signals.referenced_concept_ids:
            concept_tbl = _qualify("concept", eff_vocab_schema)
            id_chunks = sorted(signals.referenced_concept_ids)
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
                except Exception as exc:
                    db.rollback_if_needed()
                    extraction_warnings.append(
                        f"Optional vocabulary table '{concept_tbl}' could not be read "
                        f"({type(exc).__name__}); clinical coding systems could not be resolved "
                        "from concept IDs."
                    )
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
            except Exception as exc:
                db.rollback_if_needed()
                extraction_warnings.append(
                    f"Optional DQD table '{dqd_tbl}' not found or unreadable "
                    f"({type(exc).__name__}); skipping quality certificate metrics."
                )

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
        extraction_warnings=extraction_warnings,
    )
