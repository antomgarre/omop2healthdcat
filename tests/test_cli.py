"""End-to-end CLI tests using Typer CliRunner."""

import sqlite3
from pathlib import Path

from typer.testing import CliRunner

from omop2healthdcat.cli import app
from tests.test_extractors import _seed_sql_tables

runner = CliRunner()


def test_cli_demo_and_validate(tmp_path: Path) -> None:
    ver_res = runner.invoke(app, ["--version"])
    assert ver_res.exit_code == 0, ver_res.output
    assert "omop2healthdcat 0.3.0" in ver_res.output

    out_dir = tmp_path / "demo_out"
    res = runner.invoke(app, ["demo", "--output-dir", str(out_dir)])
    assert res.exit_code == 0, res.output
    assert (out_dir / "profile.json").is_file()
    assert (out_dir / "dataset.ttl").is_file()
    assert (out_dir / "dataset.jsonld").is_file()
    assert (out_dir / "audit_report.html").is_file()
    assert (out_dir / "audit_report.md").is_file()

    val_res = runner.invoke(app, ["validate", str(out_dir / "dataset.ttl")])
    assert val_res.exit_code == 0, val_res.output
    assert "PASS" in val_res.output


def test_cli_generate_from_dir_and_sql(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parent.parent / "examples"
    ttl_out = tmp_path / "from_dir.ttl"
    prof_out = tmp_path / "profile.json"
    res_dir = runner.invoke(
        app,
        [
            "generate",
            "--from-dir",
            str(root / "demo_ares_export"),
            "--governance",
            str(root / "governance.hospital-es.yaml"),
            "--dump-profile",
            str(prof_out),
            "--output",
            str(ttl_out),
        ],
    )
    assert res_dir.exit_code == 0, res_dir.output
    assert ttl_out.is_file() and prof_out.is_file()

    sqlite_path = tmp_path / "cli_omop.sqlite"
    with sqlite3.connect(sqlite_path) as conn:
        _seed_sql_tables(conn.execute)
        conn.commit()

    jsonld_out = tmp_path / "from_sql.jsonld"
    rep_out = tmp_path / "dpo_report.html"
    res_sql = runner.invoke(
        app,
        [
            "generate",
            "--db-url",
            f"sqlite:///{sqlite_path}",
            "--governance",
            str(root / "governance.hospital-es.yaml"),
            "--report",
            str(rep_out),
            "--output",
            str(jsonld_out),
        ],
    )
    assert res_sql.exit_code == 0, res_sql.output
    assert jsonld_out.is_file()
    assert rep_out.is_file() and "Zero Patient-Level Data Exported" in rep_out.read_text(
        encoding="utf-8"
    )


def test_cli_vocab_and_init(tmp_path: Path) -> None:
    res_list = runner.invoke(app, ["vocab"])
    assert res_list.exit_code == 0, res_list.output
    assert "healthcategories" in res_list.output

    res_search = runner.invoke(app, ["vocab", "publisher-type", "--search", "hospital"])
    assert res_search.exit_code == 0, res_search.output
    assert "inpatient-institute" in res_search.output.replace("\n", "")

    gov_out = tmp_path / "generated_gov.yaml"
    res_init = runner.invoke(
        app,
        [
            "init",
            "--output",
            str(gov_out),
            "--preset",
            "es",
            "--hospital-name",
            "Hospital Clínico Test",
        ],
    )
    assert res_init.exit_code == 0, res_init.output
    assert gov_out.is_file()
    gov_text = gov_out.read_text(encoding="utf-8")
    assert "Hospital Clínico Test" in gov_text
    assert "gob.es" not in gov_text

    # Incomplete governance YAML (missing mandatory health_categories) must exit cleanly with code 2
    bad_gov = tmp_path / "bad_gov.yaml"
    bad_gov.write_text('dataset_uri_base: "https://example.org/omop"\n', encoding="utf-8")
    res_bad = runner.invoke(
        app,
        [
            "generate",
            "--from-dir",
            str(Path(__file__).resolve().parent.parent / "examples" / "demo_ares_export"),
            "--governance",
            str(bad_gov),
        ],
    )
    assert res_bad.exit_code == 2
    assert "Invalid governance configuration" in res_bad.output
