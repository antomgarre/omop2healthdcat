"""End-to-end CLI tests using Typer CliRunner."""

import sqlite3
from pathlib import Path

from typer.testing import CliRunner

from omop2healthdcat.cli import app
from tests.test_extractors import _seed_sql_tables

runner = CliRunner()


def test_cli_demo_and_validate(tmp_path: Path) -> None:
    out_dir = tmp_path / "demo_out"
    res = runner.invoke(app, ["demo", "--output-dir", str(out_dir)])
    assert res.exit_code == 0, res.output
    assert (out_dir / "profile.json").is_file()
    assert (out_dir / "dataset.ttl").is_file()
    assert (out_dir / "dataset.jsonld").is_file()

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
    res_sql = runner.invoke(
        app,
        [
            "generate",
            "--db-url",
            f"sqlite:///{sqlite_path}",
            "--governance",
            str(root / "governance.hospital-es.yaml"),
            "--output",
            str(jsonld_out),
        ],
    )
    assert res_sql.exit_code == 0, res_sql.output
    assert jsonld_out.is_file()
