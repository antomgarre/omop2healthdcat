"""Tests for directory (Achilles CSV + pure ARES) and SQL (SQLite + DuckDB) extractors."""

import json
import sqlite3
from datetime import date
from pathlib import Path

import duckdb

from omop2healthdcat.extractors import extract_from_directory, extract_from_sql
from omop2healthdcat.models import SdcConfig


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
    # device_exposure (count 4 and -5) must be suppressed from populated tables
    assert "device_exposure" not in profile.populated_tables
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
    assert profile.temporal_start == date(2018, 1, 1)
    assert profile.temporal_end == date(2025, 12, 31)
    assert profile.populated_tables == [
        "person",
        "observation_period",
        "condition_occurrence",
        "drug_exposure",
    ]
    assert profile.dqd is not None and profile.dqd.pct_passed == 95.0


def _seed_sql_tables(exec_fn) -> None:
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
        "CREATE TABLE achilles_results (analysis_id INTEGER, stratum_1 TEXT, count_value INTEGER)"
    )
    for row in [
        (1, "", 2540),
        (2, "8507", 1200),
        (111, "201904", 120),
        (112, "202606", 220),
        (400, "201826", 850),
        (401, "201826", 4300),
        (1800, "3004410", 600),
        (1801, "3004410", 9800),
        (2101, "999", 5),  # must be suppressed (< 10)
    ]:
        exec_fn(f"INSERT INTO achilles_results VALUES ({row[0]}, '{row[1]}', {row[2]})")

    exec_fn(
        "CREATE TABLE achilles_results_dist "
        "(analysis_id INTEGER, count_value INTEGER, p10_value DOUBLE, p90_value DOUBLE)"
    )
    exec_fn("INSERT INTO achilles_results_dist VALUES (103, 2540, 22.0, 81.0)")

    exec_fn("CREATE TABLE concept (concept_id INTEGER, vocabulary_id TEXT)")
    exec_fn("INSERT INTO concept VALUES (201826, 'SNOMED'), (3004410, 'LOINC')")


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
        assert profile.number_of_records == 14000
        assert profile.min_typical_age == 22
        assert profile.max_typical_age == 81
        assert "device_exposure" not in profile.populated_tables
        assert "condition_occurrence" in profile.populated_tables
        assert "measurement" in profile.populated_tables
        assert any(u.endswith("/SNOMED-CT") for u in profile.coding_systems)
        assert any(u.endswith("/LOINC") for u in profile.coding_systems)
