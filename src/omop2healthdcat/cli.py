"""Command-line interface for omop2healthdcat."""

from __future__ import annotations

import importlib.resources as pkg_resources
from pathlib import Path
from typing import Annotated, Literal

import typer
from rdflib import Graph
from rich.console import Console
from rich.table import Table

from . import __version__
from .compiler import compile_healthdcat_graph, serialize_graph
from .extractors import extract_from_directory, extract_from_sql
from .models import GovernanceConfig
from .validator import AccessLevel, validate_healthdcat_graph

app = typer.Typer(
    name="omop2healthdcat",
    help="Generate and validate EHDS HealthDCAT-AP R8 metadata from OMOP CDM / Achilles / ARES.",
    no_args_is_help=True,
)
console = Console()
err_console = Console(stderr=True)

OutputFormat = Literal["ttl", "jsonld", "xml"]


def _infer_format(output_path: Path, explicit: OutputFormat | None) -> OutputFormat:
    if explicit is not None:
        return explicit
    suffix = output_path.suffix.lower()
    if suffix in {".jsonld", ".json"}:
        return "jsonld"
    if suffix in {".rdf", ".xml"}:
        return "xml"
    return "ttl"


def _infer_rdflib_input_format(rdf_path: Path) -> str:
    suffix = rdf_path.suffix.lower()
    if suffix in {".jsonld", ".json"}:
        return "json-ld"
    if suffix in {".rdf", ".xml"}:
        return "xml"
    return "turtle"


def _print_validation_summary(
    report_title: str, violations_count: int, warnings_count: int, elapsed_ms: float
) -> None:
    status = (
        "[bold green]PASS[/bold green]" if violations_count == 0 else "[bold red]FAIL[/bold red]"
    )
    console.print(
        f"{status} {report_title} | Violations: [bold]{violations_count}[/bold] | "
        f"Warnings: {warnings_count} | Time: {elapsed_ms:.1f} ms"
    )


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option("--version", "-V", help="Show version and exit.", is_eager=True),
    ] = False,
) -> None:
    if version:
        typer.echo(f"omop2healthdcat {__version__}")
        raise typer.Exit(code=0)


@app.command()
def generate(
    governance: Annotated[
        Path,
        typer.Option(
            "--governance", "-g", exists=True, dir_okay=False, help="Governance YAML config."
        ),
    ],
    output: Annotated[
        Path,
        typer.Option("--output", "-o", help="Output RDF path (.ttl, .jsonld, .rdf)."),
    ] = Path("dataset.ttl"),
    from_dir: Annotated[
        Path | None,
        typer.Option("--from-dir", help="Path to Achilles CSV and/or ARES export directory."),
    ] = None,
    db_url: Annotated[
        str | None,
        typer.Option("--db-url", help="Read-only SQL URL (postgresql://, sqlite:///, duckdb:///)."),
    ] = None,
    dqd_json: Annotated[
        Path | None,
        typer.Option("--dqd-json", help="Optional DQD dq-result.json file when using --db-url."),
    ] = None,
    cdm_schema: Annotated[str | None, typer.Option("--cdm-schema", help="OMOP CDM schema.")] = None,
    results_schema: Annotated[
        str | None, typer.Option("--results-schema", help="Achilles results schema.")
    ] = None,
    vocab_schema: Annotated[
        str | None, typer.Option("--vocab-schema", help="OMOP vocabulary schema.")
    ] = None,
    fmt: Annotated[
        OutputFormat | None,
        typer.Option("--format", "-f", help="Output RDF format: ttl, jsonld, xml."),
    ] = None,
    include_catalog: Annotated[
        bool,
        typer.Option(
            "--include-catalog/--no-include-catalog", help="Wrap Dataset in dcat:Catalog."
        ),
    ] = False,
    dump_profile: Annotated[
        Path | None,
        typer.Option("--dump-profile", help="Write Layer-1 sanitized DatasetProfile JSON."),
    ] = None,
    validate_output: Annotated[
        bool,
        typer.Option("--validate/--no-validate", help="Run offline HealthDCAT-AP R8 SHACL check."),
    ] = True,
    fail_on_warnings: Annotated[
        bool,
        typer.Option("--fail-on-warnings", help="Exit non-zero if SHACL warnings exist."),
    ] = False,
) -> None:
    """Extract OMOP metadata with SDC privacy and compile validated HealthDCAT-AP Release 8 RDF."""
    if bool(from_dir) == bool(db_url):
        err_console.print("[red]Error:[/red] Provide exactly one of --from-dir or --db-url.")
        raise typer.Exit(code=2)

    gov = GovernanceConfig.from_yaml(governance)
    if from_dir is not None:
        profile = extract_from_directory(from_dir, gov.sdc)
    else:
        assert db_url is not None
        profile = extract_from_sql(
            db_url,
            gov.sdc,
            cdm_schema=cdm_schema,
            results_schema=results_schema,
            vocab_schema=vocab_schema,
            dqd_json_path=dqd_json,
        )

    if dump_profile is not None:
        dump_profile.parent.mkdir(parents=True, exist_ok=True)
        dump_profile.write_text(profile.model_dump_json(indent=2), encoding="utf-8")

    graph = compile_healthdcat_graph(profile, gov, include_catalog=include_catalog)

    if validate_output:
        report = validate_healthdcat_graph(graph)
        _print_validation_summary(
            f"SHACL ({report.access_level})",
            len(report.violations),
            len(report.warnings),
            report.elapsed_ms,
        )
        for v in report.violations[:10]:
            err_console.print(f"  [red]VIOLATION[/red] [{v.path}]: {v.message}")
        if not report.conforms_mandatory or (fail_on_warnings and report.warnings):
            raise typer.Exit(code=1)

    eff_fmt = _infer_format(output, fmt)
    rendered = serialize_graph(graph, eff_fmt)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(rendered, encoding="utf-8")
    console.print(f"Written {eff_fmt.upper()} to [bold]{output}[/bold] ({len(graph)} triples)")


@app.command()
def validate(
    rdf_file: Annotated[
        Path,
        typer.Argument(
            exists=True, dir_okay=False, help="RDF file (.ttl, .jsonld, .rdf) to validate."
        ),
    ],
    access_level: Annotated[
        AccessLevel | None,
        typer.Option(
            "--access-level", "-a", help="non-public, restricted, or public (auto if omitted)."
        ),
    ] = None,
    fail_on_warnings: Annotated[
        bool,
        typer.Option("--fail-on-warnings", help="Exit non-zero when SHACL warnings are present."),
    ] = False,
) -> None:
    """Validate an RDF file 100% offline against HealthDCAT-AP Release 8 SHACL rules."""
    g = Graph()
    g.parse(rdf_file, format=_infer_rdflib_input_format(rdf_file))
    report = validate_healthdcat_graph(g, access_level=access_level)

    _print_validation_summary(
        f"{rdf_file.name} ({report.access_level})",
        len(report.violations),
        len(report.warnings),
        report.elapsed_ms,
    )
    for v in report.violations[:20]:
        err_console.print(f"  [red]VIOLATION[/red] {v.focus_node} [{v.path}]: {v.message}")
    if fail_on_warnings:
        for w in report.warnings[:10]:
            console.print(f"  [yellow]WARNING[/yellow] {w.focus_node} [{w.path}]: {w.message}")

    if not report.conforms_mandatory or (fail_on_warnings and report.warnings):
        raise typer.Exit(code=1)


@app.command()
def demo(
    output_dir: Annotated[
        Path,
        typer.Option("--output-dir", "-o", help="Directory where demo outputs will be saved."),
    ] = Path("omop2healthdcat_demo_out"),
) -> None:
    """Run an instant synthetic OMOP -> HealthDCAT-AP R8 demo with offline SHACL validation."""
    demo_root = pkg_resources.files("omop2healthdcat").joinpath("resources/demo")
    with pkg_resources.as_file(demo_root) as demo_path:
        gov = GovernanceConfig.from_yaml(demo_path / "governance.yaml")
        profile = extract_from_directory(demo_path / "ares_export", gov.sdc)

    graph = compile_healthdcat_graph(profile, gov, include_catalog=False)
    report = validate_healthdcat_graph(graph)

    output_dir.mkdir(parents=True, exist_ok=True)
    profile_path = output_dir / "profile.json"
    ttl_path = output_dir / "dataset.ttl"
    jsonld_path = output_dir / "dataset.jsonld"

    profile_path.write_text(profile.model_dump_json(indent=2), encoding="utf-8")
    ttl_path.write_text(serialize_graph(graph, "ttl"), encoding="utf-8")
    jsonld_path.write_text(serialize_graph(graph, "jsonld"), encoding="utf-8")

    table = Table(title="omop2healthdcat Demo Summary (SDC + HealthDCAT-AP R8)")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="white")
    table.add_row("Source Name", profile.cdm_source_name)
    table.add_row("Unique Individuals (SDC rounded)", str(profile.number_of_unique_individuals))
    table.add_row("Clinical Records (SDC rounded)", str(profile.number_of_records))
    table.add_row(
        "Typical Age (p10 - p90)", f"{profile.min_typical_age} - {profile.max_typical_age}"
    )
    table.add_row(
        "Temporal Coverage (month truncated)", f"{profile.temporal_start} .. {profile.temporal_end}"
    )
    table.add_row("Populated OMOP Tables (CSVW)", ", ".join(profile.populated_tables))
    table.add_row("Coding Systems (EU NAL)", str(len(profile.coding_systems)))
    table.add_row("RDF Triples Generated", str(len(graph)))
    shacl_summary = (
        f"{'PASS' if report.conforms_mandatory else 'FAIL'} "
        f"({len(report.violations)} violations, {len(report.warnings)} warnings, "
        f"{report.elapsed_ms:.1f} ms)"
    )
    table.add_row("Offline SHACL Validation", shacl_summary)
    console.print(table)
    console.print(
        f"Outputs written to [bold]{output_dir}[/bold] (profile.json, dataset.ttl, dataset.jsonld)"
    )

    if not report.conforms_mandatory:
        raise typer.Exit(code=1)
