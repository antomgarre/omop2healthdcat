"""Tests for directory (Achilles CSV + pure ARES) and SQL (SQLite + DuckDB) extractors."""

import json
import os
import sqlite3
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pytest
from rdflib import Namespace
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError, OperationalError

from omop2healthdcat.compiler import compile_healthdcat_graph
from omop2healthdcat.extractors import extract_from_directory, extract_from_sql
from omop2healthdcat.extractors.sql import _SqlAdapter
from omop2healthdcat.models import GovernanceConfig, SdcConfig
from omop2healthdcat.validator import validate_healthdcat_graph


def test_extract_from_achilles_csv_directory_applies_sdc_and_dqd() -> None:
    demo_dir = Path(__file__).resolve().parent.parent / "examples" / "demo_ares_export"
    profile = extract_from_directory(demo_dir, SdcConfig())

    assert profile.cdm_source_name == "Hospital Universitario Demo OMOP CDM"
    assert profile.cdm_source_abbreviation == "HOSP_DEMO"
    assert profile.number_of_unique_individuals == 14200
    assert profile.number_of_records == 439000
    assert profile.min_typical_age == 19
    assert profile.max_typical_age == 84
    assert profile.temporal_start == date(2016, 3, 1)
    assert profile.temporal_end == date(2026, 10, 31)
    # device_exposure (count 4 and -5) must be suppressed and recorded in sdc_audit
    assert "device_exposure" not in profile.populated_tables
    assert profile.sdc_audit is not None
    assert profile.sdc_audit.suppressed_tables == ["device_exposure"]
    assert profile.sdc_audit.upstream_censored_cells == 1
    assert profile.sdc_audit.age_method == "achilles_103_entry_age_p10_p90"
    assert "condition_occurrence" in profile.populated_tables
    assert profile.dqd is not None and profile.dqd.pct_passed == 98.42
    assert any(u.endswith("/SNOMED-CT") for u in profile.coding_systems)
    assert any(u.endswith("/LOINC") for u in profile.coding_systems)
    assert any(u.endswith("/RXNORM") for u in profile.coding_systems)
    assert any(u.endswith("/ICD-10") for u in profile.coding_systems)


def test_extract_from_pure_ohdsi_ares_directory(tmp_path: Path) -> None:
    (tmp_path / "cdmsource.csv").write_text(
        "CDM_SOURCE_NAME,CDM_SOURCE_ABBREVIATION,CDM_RELEASE_DATE,CDM_VERSION,VOCABULARY_VERSION\n"
        '"ARES Test Hospital","ARES_TEST","2026-09-01","v5.4","v5.0"\n',
        encoding="utf-8",
    )
    (tmp_path / "person.json").write_text(
        json.dumps(
            {
                "SUMMARY": [{"ATTRIBUTE_NAME": "Number of persons", "ATTRIBUTE_VALUE": "5240"}],
                "GENDER_DATA": [{"CONCEPT_NAME": "FEMALE", "COUNT_VALUE": 2700}],
                "RACE_DATA": [{"CONCEPT_NAME": "White", "COUNT_VALUE": 4100}],
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "observationperiod.json").write_text(
        json.dumps(
            {
                "AGE_AT_FIRST_OBSERVATION": [
                    {"INTERVAL_INDEX": 10, "COUNT_VALUE": 500},
                    {"INTERVAL_INDEX": 40, "COUNT_VALUE": 3500},
                    {"INTERVAL_INDEX": 80, "COUNT_VALUE": 1240},
                ],
                "OBSERVED_BY_MONTH": [
                    {"MONTH_YEAR": 201801, "COUNT_VALUE": 300},
                    {"MONTH_YEAR": 202512, "COUNT_VALUE": 900},
                ],
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "records-by-domain.csv").write_text(
        "domain,count_records\ncondition_occurrence,12300\ndrug_exposure,24500\n",
        encoding="utf-8",
    )
    (tmp_path / "dq-result.json").write_text(
        json.dumps(
            {"overview": {"count_total": 100, "count_passed": 95, "count_overall_failed": 5}}
        ),
        encoding="utf-8",
    )

    profile = extract_from_directory(tmp_path, SdcConfig())
    assert profile.number_of_unique_individuals == 5200
    assert profile.number_of_records == 37000
    assert profile.min_typical_age == 40
    assert profile.max_typical_age == 80
    assert profile.sdc_audit is not None
    assert profile.sdc_audit.age_method == "achilles_101_entry_histogram_p10_p90"
    assert profile.temporal_start == date(2018, 1, 1)
    assert profile.temporal_end == date(2025, 12, 31)
    assert profile.populated_tables == [
        "person",
        "observation_period",
        "condition_occurrence",
        "drug_exposure",
    ]
    assert profile.dqd is not None and profile.dqd.pct_passed == 95.0


def test_directory_extractor_ignores_unreferenced_concepts_and_small_vocab_counts(
    tmp_path: Path,
) -> None:
    (tmp_path / "cdmsource.csv").write_text(
        "CDM_SOURCE_NAME,CDM_SOURCE_ABBREVIATION,CDM_VERSION\n"
        '"Filtered Vocab Node","FV_NODE","5.4"\n',
        encoding="utf-8",
    )
    (tmp_path / "person.json").write_text(
        json.dumps(
            {"SUMMARY": [{"ATTRIBUTE_NAME": "Number of persons", "ATTRIBUTE_VALUE": "800"}]}
        ),
        encoding="utf-8",
    )
    # Full Athena concept.csv dump in an ARES folder without achilles_results concept references
    # must NOT advertise unreferenced vocabularies like MEDDRA or MESH.
    (tmp_path / "concept.csv").write_text(
        "concept_id,vocabulary_id\n111,MedDRA\n222,MeSH\n333,LOINC\n",
        encoding="utf-8",
    )
    # vocabularies.csv with counts must suppress < min_cell_count (10)
    (tmp_path / "vocabularies.csv").write_text(
        "vocabulary_id,record_count\nSNOMED,450\nOrphanet,3\n",
        encoding="utf-8",
    )

    profile = extract_from_directory(tmp_path, SdcConfig(min_cell_count=10))
    codes = {u.rsplit("/", 1)[-1] for u in profile.coding_systems}
    assert codes == {"OHDSI-VOCAB", "SNOMED-CT"}


def test_aggregate_before_sdc_suppression_and_source_concept_vocabularies(tmp_path: Path) -> None:
    (tmp_path / "cdm_source.csv").write_text(
        "cdm_source_name,cdm_source_abbreviation,cdm_version\n"
        '"Aggregate First Node","AGG_NODE","5.4"\n',
        encoding="utf-8",
    )
    # 10 distinct condition concepts with 4 records each -> domain sum = 40 (>= 10):
    #   - condition_occurrence MUST be populated and its 40 records counted (elevated to floor 1000)
    #   - individual rare concept vocabularies with count=4 (< 10) MUST NOT leak (Orphanet hidden)
    #   - source concept analysis 425 with count=25 (>= 10) MUST discover ICD10ES -> ICD-10-NAT
    #   - fallback total analysis 1830 (measurement=120) works when 1801 is absent
    rows = [
        "analysis_id,stratum_1,stratum_3,count_value",
        "1,,,15",
        *[f"401,{9000 + i},,4" for i in range(10)],
        "425,70001,,25",
        "1830,,,120",
        "2101,80001,,-5",
    ]
    (tmp_path / "achilles_results.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    concept_rows = [
        "concept_id,vocabulary_id",
        *[f"{9000 + i},Orphanet" for i in range(10)],
        "70001,ICD10ES",
    ]
    (tmp_path / "concept.csv").write_text("\n".join(concept_rows) + "\n", encoding="utf-8")

    profile = extract_from_directory(tmp_path, SdcConfig(min_cell_count=10))
    assert profile.number_of_unique_individuals == 100
    # 40 (condition_occurrence) + 120 (measurement via 1830) = 160 -> elevated to floor 1000
    assert profile.number_of_records == 1000
    assert profile.sdc_audit is not None
    assert profile.sdc_audit.individuals_status == "rounded_up_to_floor"
    assert profile.sdc_audit.records_status == "rounded_up_to_floor"
    assert profile.sdc_audit.upstream_censored_cells == 1
    assert "condition_occurrence" in profile.populated_tables
    assert "measurement" in profile.populated_tables
    assert "device_exposure" in profile.sdc_audit.suppressed_tables

    codes = {u.rsplit("/", 1)[-1] for u in profile.coding_systems}
    assert "ICD-10-NAT" in codes
    assert "ORPHACODE" not in codes  # rare (< 10) concept vocabulary must NOT leak!


def _seed_sql_tables(exec_fn: Callable[[str], Any]) -> None:
    exec_fn(
        "CREATE TABLE cdm_source ("
        "cdm_source_name TEXT, cdm_source_abbreviation TEXT, cdm_holder TEXT, "
        "source_description TEXT, cdm_etl_reference TEXT, source_documentation_reference TEXT, "
        "source_release_date TEXT, cdm_release_date TEXT, cdm_version TEXT, "
        "vocabulary_version TEXT)"
    )
    exec_fn(
        "INSERT INTO cdm_source VALUES ('SQL OMOP Node', 'SQL_NODE', 'Hospital SQL', "
        "'Synthetic SQL CDM', 'https://etl.example.org', 'https://docs.example.org', "
        "'2026-05-01', '2026-06-01', '5.4', 'v5.0 2026-04')"
    )
    exec_fn(
        "CREATE TABLE achilles_results "
        "(analysis_id INTEGER, stratum_1 TEXT, stratum_3 TEXT, count_value INTEGER)"
    )
    for row in [
        (1, "", "", 2540),
        (2, "8507", "", 1200),
        (111, "201904", "", 120),
        (112, "202606", "", 220),
        (400, "201826", "", 850),
        (401, "201826", "", 4300),
        (425, "45500001", "", 640),  # source concept (ICD10PCS -> PROC-CODES-NAT)
        (501, "0", "", 45),
        (901, "1503297", "", 1100),  # drug_era: must NOT double-count into number_of_records
        (1001, "201826", "", 2200),  # condition_era: must NOT double-count into number_of_records
        (1800, "3004410", "", 600),
        (1801, "3004410", "", 9800),
        (2101, "999", "", 5),  # must be suppressed (< 10)
    ]:
        exec_fn(f"INSERT INTO achilles_results VALUES ({row[0]}, '{row[1]}', '{row[2]}', {row[3]})")

    exec_fn(
        "CREATE TABLE achilles_results_dist "
        "(analysis_id INTEGER, count_value INTEGER, p10_value DOUBLE, p90_value DOUBLE)"
    )
    exec_fn("INSERT INTO achilles_results_dist VALUES (103, 2540, 22.0, 81.0)")

    exec_fn("CREATE TABLE concept (concept_id INTEGER, vocabulary_id TEXT)")
    exec_fn(
        "INSERT INTO concept VALUES (201826, 'SNOMED'), (3004410, 'LOINC'), (45500001, 'ICD10PCS')"
    )

    exec_fn(
        "CREATE TABLE dqdashboard_results (check_name TEXT, failed INTEGER, not_applicable INTEGER)"
    )
    exec_fn(
        "INSERT INTO dqdashboard_results VALUES "
        "('c1', 0, 0), ('c2', 0, 0), ('c3', 0, 0), ('c4', 1, 0), ('c5', 0, 1)"
    )


def test_extract_from_sqlite_and_duckdb(tmp_path: Path) -> None:
    sqlite_path = tmp_path / "omop.sqlite"
    with sqlite3.connect(sqlite_path) as conn:
        _seed_sql_tables(conn.execute)
        conn.commit()

    duck_path = tmp_path / "omop.duckdb"
    dconn = duckdb.connect(str(duck_path))
    try:
        _seed_sql_tables(dconn.execute)
    finally:
        dconn.close()

    for url in (f"sqlite:///{sqlite_path}", f"duckdb:///{duck_path}"):
        profile = extract_from_sql(url, SdcConfig())
        assert profile.cdm_source_abbreviation == "SQL_NODE"
        assert profile.number_of_unique_individuals == 2500
        # 4300 + 45 + 9800 + 5 = 14150 -> rounds to 14000 (eras excluded)
        assert profile.number_of_records == 14000
        assert profile.min_typical_age == 22
        assert profile.max_typical_age == 81
        assert "device_exposure" not in profile.populated_tables
        assert profile.sdc_audit is not None
        assert profile.sdc_audit.suppressed_tables == ["device_exposure"]
        assert profile.extraction_warnings == []
        for expected_tbl in (
            "condition_occurrence",
            "measurement",
            "death",
            "condition_era",
            "drug_era",
        ):
            assert expected_tbl in profile.populated_tables
        assert profile.dqd is not None and profile.dqd.pct_passed == 75.0
        assert any(u.endswith("/SNOMED-CT") for u in profile.coding_systems)
        assert any(u.endswith("/LOINC") for u in profile.coding_systems)
        assert any(u.endswith("/PROC-CODES-NAT") for u in profile.coding_systems)


def test_age_basis_entry_vs_observed_person_years_and_governance_override(tmp_path: Path) -> None:
    sqlite_path = tmp_path / "longitudinal_cohort.sqlite"
    with sqlite3.connect(sqlite_path) as conn:
        conn.execute("CREATE TABLE cdm_source (cdm_source_name TEXT, cdm_version TEXT)")
        conn.execute("INSERT INTO cdm_source VALUES ('Synthea Birth Cohort', 'v5.3.1')")
        conn.execute(
            "CREATE TABLE achilles_results "
            "(analysis_id INTEGER, stratum_1 TEXT, stratum_3 TEXT, count_value INTEGER)"
        )
        conn.execute("INSERT INTO achilles_results VALUES (1, '', '', 500)")
        conn.execute("INSERT INTO achilles_results VALUES (116, '2015', '1', 200)")
        conn.execute("INSERT INTO achilles_results VALUES (116, '2015', '6', 200)")
        conn.execute("INSERT INTO achilles_results VALUES (116, '2015', '7', 100)")
        conn.execute(
            "CREATE TABLE achilles_results_dist "
            "(analysis_id INTEGER, count_value INTEGER, p10_value DOUBLE, p90_value DOUBLE)"
        )
        # Entry age is 0..0 (birth cohort); analysis 105 is ignored (no invalid percentile sum!)
        conn.execute("INSERT INTO achilles_results_dist VALUES (103, 500, 0.0, 0.0)")
        conn.execute("INSERT INTO achilles_results_dist VALUES (105, 500, 2800.0, 25893.0)")
        conn.commit()

    # 1. Default age_basis="entry" reports exact entry-age p10/p90 from analysis 103
    prof_entry = extract_from_sql(f"sqlite:///{sqlite_path}", SdcConfig())
    assert prof_entry.min_typical_age == 0
    assert prof_entry.max_typical_age == 0
    assert prof_entry.sdc_audit is not None
    assert prof_entry.sdc_audit.age_method == "achilles_103_entry_age_p10_p90"

    # 2. Explicit age_basis="observed_person_years" computes p10/p90 strictly from 116 deciles
    prof_py = extract_from_sql(
        f"sqlite:///{sqlite_path}",
        SdcConfig(age_basis="observed_person_years"),
    )
    assert prof_py.min_typical_age == 10
    assert prof_py.max_typical_age == 79
    assert prof_py.sdc_audit is not None
    assert prof_py.sdc_audit.age_method == "achilles_116_person_year_decile_p10_p90"

    # 3. Governance typical-age overrides take precedence cleanly in RDF compilation
    gov_path = Path(__file__).resolve().parent.parent / "examples" / "governance.hospital-es.yaml"
    gov = GovernanceConfig.from_yaml(gov_path).model_copy(
        update={"min_typical_age_override": 18, "max_typical_age_override": 85}
    )
    graph = compile_healthdcat_graph(prof_entry, gov)
    rep = validate_healthdcat_graph(graph)
    assert rep.violations == []
    healthdcatap = Namespace("http://healthdataportal.eu/ns/health#")
    assert int(str(next(graph.objects(None, healthdcatap.minTypicalAge)))) == 18
    assert int(str(next(graph.objects(None, healthdcatap.maxTypicalAge)))) == 85


def test_sql_identifier_validation_readonly_session_and_optional_warnings(tmp_path: Path) -> None:
    sqlite_path = tmp_path / "minimal_achilles.sqlite"
    with sqlite3.connect(sqlite_path) as conn:
        # Minimal DB with ONLY achilles_results (no stratum_3, no cdm_source, no dist, no dqd)
        conn.execute(
            "CREATE TABLE achilles_results "
            "(analysis_id INTEGER, stratum_1 TEXT, count_value INTEGER)"
        )
        conn.execute("INSERT INTO achilles_results VALUES (0, 'Minimal SQL Source', 1)")
        conn.execute("INSERT INTO achilles_results VALUES (1, '', 320)")
        conn.commit()

    url = f"sqlite:///{sqlite_path}"

    # 1. SQL injection / invalid identifier characters in schema or dqd_table are rejected
    with pytest.raises(ValueError, match="Invalid SQL identifier"):
        extract_from_sql(url, cdm_schema="cdm; DROP TABLE achilles_results--")
    with pytest.raises(ValueError, match="Invalid SQL identifier"):
        extract_from_sql(url, dqd_table="dqd WHERE 1=1--")

    # 2. _SqlAdapter opens SQLite file strictly in read-only mode (writes fail at DB engine level)
    with _SqlAdapter(url) as db:
        assert db._sa_conn is not None
        with pytest.raises(OperationalError):
            db._sa_conn.execute(text("INSERT INTO achilles_results VALUES (1, '', 999)"))

    # 3. Missing optional tables & missing stratum_3 emit structured extraction_warnings
    profile = extract_from_sql(url, SdcConfig())
    assert profile.cdm_source_name == "Minimal SQL Source"
    assert profile.number_of_unique_individuals == 300
    assert len(profile.extraction_warnings) >= 3
    assert any("cdm_source" in w for w in profile.extraction_warnings)
    assert any("stratum_3" in w for w in profile.extraction_warnings)
    assert any("achilles_results_dist" in w for w in profile.extraction_warnings)

    # 4. Missing mandatory achilles_results table MUST raise (never swallowed silently)
    empty_sqlite = tmp_path / "empty.sqlite"
    with sqlite3.connect(empty_sqlite) as conn:
        conn.execute("CREATE TABLE unrelated (id INTEGER)")
        conn.commit()
    with pytest.raises(OperationalError):
        extract_from_sql(f"sqlite:///{empty_sqlite}", SdcConfig())


def test_postgres_multischema_and_readonly_enforcement() -> None:
    pg_url = os.environ.get("OMOP2HEALTHDCAT_TEST_PG_URL")
    if not pg_url:
        pytest.skip("Set OMOP2HEALTHDCAT_TEST_PG_URL to run PostgreSQL integration test.")

    admin_engine = create_engine(pg_url)
    with admin_engine.begin() as conn:
        for sch in ("omop_test_cdm", "omop_test_results", "omop_test_vocab"):
            conn.execute(text(f"DROP SCHEMA IF EXISTS {sch} CASCADE"))
            conn.execute(text(f"CREATE SCHEMA {sch}"))

        conn.execute(
            text(
                "CREATE TABLE omop_test_cdm.cdm_source ("
                "cdm_source_name TEXT, cdm_source_abbreviation TEXT, "
                "cdm_version TEXT, vocabulary_version TEXT)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO omop_test_cdm.cdm_source VALUES "
                "('PostgreSQL Multi-Schema OMOP', 'PG_NODE', '5.4', 'v5.0 2026')"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE omop_test_results.achilles_results ("
                "analysis_id INTEGER, stratum_1 TEXT, stratum_3 TEXT, count_value BIGINT)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO omop_test_results.achilles_results VALUES "
                "(1, '', '', 1840), "
                "(111, '202001', '', 95), "
                "(112, '202611', '', 140), "
                "(401, '201826', '', 6200), "
                "(425, '70001', '', 310), "
                "(2101, '999', '', -5)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE omop_test_results.achilles_results_dist ("
                "analysis_id INTEGER, count_value BIGINT, "
                "p10_value DOUBLE PRECISION, p90_value DOUBLE PRECISION)"
            )
        )
        conn.execute(
            text("INSERT INTO omop_test_results.achilles_results_dist VALUES (103, 1840, 24, 79)")
        )
        conn.execute(
            text("CREATE TABLE omop_test_vocab.concept (concept_id INTEGER, vocabulary_id TEXT)")
        )
        conn.execute(
            text(
                "INSERT INTO omop_test_vocab.concept VALUES (201826, 'SNOMED'), (70001, 'ICD10ES')"
            )
        )
    admin_engine.dispose()

    try:
        # 1. Verify PostgreSQL session-level READ ONLY enforcement blocks any write attempt
        with _SqlAdapter(pg_url) as ro_db:
            assert ro_db._sa_conn is not None
            with pytest.raises(DBAPIError):
                ro_db._sa_conn.execute(text("CREATE TABLE omop_test_cdm.illegal_write (id INT)"))

        # 2. Verify multi-schema read-only extraction + SHACL conformance
        profile = extract_from_sql(
            pg_url,
            SdcConfig(),
            cdm_schema="omop_test_cdm",
            results_schema="omop_test_results",
            vocab_schema="omop_test_vocab",
        )
        assert profile.cdm_source_abbreviation == "PG_NODE"
        assert profile.number_of_unique_individuals == 1800
        assert profile.number_of_records == 6000
        assert profile.min_typical_age == 24
        assert profile.max_typical_age == 79
        assert profile.sdc_audit is not None
        assert profile.sdc_audit.upstream_censored_cells == 1
        assert "device_exposure" in profile.sdc_audit.suppressed_tables
        codes = {u.rsplit("/", 1)[-1] for u in profile.coding_systems}
        assert {"OHDSI-VOCAB", "SNOMED-CT", "ICD-10-NAT"} <= codes

        gov_path = (
            Path(__file__).resolve().parent.parent / "examples" / "governance.hospital-es.yaml"
        )
        gov = GovernanceConfig.from_yaml(gov_path)
        graph = compile_healthdcat_graph(profile, gov)
        rep = validate_healthdcat_graph(graph)
        assert rep.violations == []
    finally:
        cleanup_engine = create_engine(pg_url)
        with cleanup_engine.begin() as conn:
            for sch in ("omop_test_cdm", "omop_test_results", "omop_test_vocab"):
                conn.execute(text(f"DROP SCHEMA IF EXISTS {sch} CASCADE"))
        cleanup_engine.dispose()
