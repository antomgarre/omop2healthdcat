"""Command-line interface for omop2healthdcat."""

from __future__ import annotations

import importlib.resources as pkg_resources
from pathlib import Path
from typing import Annotated, Literal, cast

import typer
import yaml
from pydantic import ValidationError
from rdflib import Graph
from rich.console import Console
from rich.table import Table

from . import __version__
from .compiler import compile_healthdcat_graph, serialize_graph
from .extractors import extract_from_directory, extract_from_sql
from .extractors._common import apply_governance_to_profile
from .models import DatasetProfile, GovernanceConfig
from .report import render_audit_report_html, render_audit_report_markdown
from .validator import AccessLevel, ValidationReport, validate_healthdcat_graph
from .vocab_explorer import list_schemes, search_concepts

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


def _write_dpo_report(
    report_path: Path,
    *,
    profile: DatasetProfile,
    gov: GovernanceConfig,
    validation_report: ValidationReport,
    triple_count: int,
) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    if report_path.suffix.lower() in {".html", ".htm"}:
        content = render_audit_report_html(profile, gov, validation_report, triple_count)
    else:
        content = render_audit_report_markdown(profile, gov, validation_report, triple_count)
    report_path.write_text(content, encoding="utf-8")


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"omop2healthdcat {__version__}")
        raise typer.Exit(code=0)


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            help="Show version and exit.",
            callback=_version_callback,
            is_eager=True,
        ),
    ] = False,
) -> None:
    """OMOP CDM / Achilles / ARES to EHDS HealthDCAT-AP Release 8 CLI."""
    _ = version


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
    report_path: Annotated[
        Path | None,
        typer.Option("--report", help="Write DPO privacy & SHACL audit report (.html or .md)."),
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

    try:
        gov = GovernanceConfig.from_yaml(governance)
    except (ValidationError, ValueError) as exc:
        err_console.print(f"[red]Invalid governance configuration ({governance}):[/red]\n{exc}")
        raise typer.Exit(code=2) from exc
    try:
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
        profile = apply_governance_to_profile(profile, gov)
    except (FileNotFoundError, ValueError) as exc:
        err_console.print(f"[red]Extraction error:[/red] {exc}")
        raise typer.Exit(code=2) from exc

    for warning_msg in profile.extraction_warnings:
        err_console.print(f"[yellow]Extraction note:[/yellow] {warning_msg}")

    if dump_profile is not None:
        dump_profile.parent.mkdir(parents=True, exist_ok=True)
        dump_profile.write_text(profile.model_dump_json(indent=2), encoding="utf-8")

    graph = compile_healthdcat_graph(profile, gov, include_catalog=include_catalog)

    validation_report = None
    if validate_output or report_path is not None:
        validation_report = validate_healthdcat_graph(graph)
        if validate_output:
            _print_validation_summary(
                f"SHACL ({validation_report.access_level})",
                len(validation_report.violations),
                len(validation_report.warnings),
                validation_report.elapsed_ms,
            )
            for v in validation_report.violations[:10]:
                err_console.print(f"  [red]VIOLATION[/red] [{v.path}]: {v.message}")

    if report_path is not None and validation_report is not None:
        _write_dpo_report(
            report_path,
            profile=profile,
            gov=gov,
            validation_report=validation_report,
            triple_count=len(graph),
        )
        console.print(f"Written DPO audit report to [bold]{report_path}[/bold]")

    if (
        validate_output
        and validation_report is not None
        and (
            not validation_report.conforms_mandatory
            or (fail_on_warnings and validation_report.warnings)
        )
    ):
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
def vocab(
    scheme: Annotated[
        str | None,
        typer.Argument(
            help="EU scheme name (e.g. healthcategories, publisher-type). Omit to list schemes."
        ),
    ] = None,
    search: Annotated[
        str | None,
        typer.Option("--search", "-s", help="Case-insensitive substring filter."),
    ] = None,
    limit: Annotated[
        int,
        typer.Option("--limit", "-n", min=1, max=200, help="Maximum matching concepts to show."),
    ] = 30,
) -> None:
    """Explore official EU HealthDCAT-AP SKOS controlled vocabularies offline."""
    if scheme is None and search is None:
        table = Table(title="Bundled EU HealthDCAT-AP SKOS Vocabularies (Offline)")
        table.add_column("Scheme", style="cyan")
        table.add_column("Concepts", justify="right", style="green")
        table.add_column("Description", style="white")
        for row in list_schemes():
            table.add_row(str(row["scheme"]), str(row["count"]), str(row["description"]))
        console.print(table)
        console.print(
            "Tip: run [bold]omop2healthdcat vocab healthcategories[/bold] or "
            "[bold]omop2healthdcat vocab -s hospital[/bold]"
        )
        return

    try:
        hits = search_concepts(scheme=scheme, query=search, limit=limit)
    except ValueError as exc:
        err_console.print(f"[red]Error:[/red] {exc}")
        raise typer.Exit(code=2) from exc

    title = f"EU SKOS Concepts ({scheme or 'all schemes'})"
    table = Table(title=title)
    table.add_column("Scheme", style="magenta", no_wrap=True)
    table.add_column("Code", style="cyan", no_wrap=True, overflow="fold")
    table.add_column("Label", style="white")
    table.add_column("URI", style="dim", overflow="fold")
    for h in hits:
        table.add_row(h["scheme"], h["code"], h["label"], h["uri"])
    console.print(table)


@app.command()
def init(
    output: Annotated[
        Path,
        typer.Option("--output", "-o", help="Destination YAML file path."),
    ] = Path("governance.yaml"),
    preset: Annotated[
        Literal["es", "eu"],
        typer.Option("--preset", help="Preset defaults: 'es' (ENDS Spain) or 'eu' (EU generic)."),
    ] = "es",
    hospital_name: Annotated[
        str | None,
        typer.Option("--hospital-name", help="Organization / data holder display name."),
    ] = None,
    country: Annotated[
        str | None,
        typer.Option("--country", help="EU country authority code (e.g. ESP, DEU, FRA)."),
    ] = None,
    language: Annotated[
        str | None,
        typer.Option("--language", help="EU language authority code (e.g. SPA, ENG)."),
    ] = None,
    access_rights: Annotated[
        Literal["NON_PUBLIC", "RESTRICTED", "PUBLIC"],
        typer.Option("--access-rights", help="Default EHDS dataset access level."),
    ] = "NON_PUBLIC",
    interactive: Annotated[
        bool,
        typer.Option("--interactive/--non-interactive", help="Prompt interactively for values."),
    ] = False,
    force: Annotated[
        bool,
        typer.Option("--force", help="Overwrite destination file if it already exists."),
    ] = False,
) -> None:
    """Create a validated HealthDCAT-AP governance.yaml configuration template."""
    if output.exists() and not force:
        err_console.print(f"[red]Error:[/red] {output} already exists. Use --force to overwrite.")
        raise typer.Exit(code=2)

    is_es = preset == "es"
    default_org = hospital_name or (
        "Hospital Universitario (Unidad OMOP)" if is_es else "University Hospital OMOP Node"
    )
    default_country = (country or ("ESP" if is_es else "DEU")).upper()
    default_lang_code = (language or ("SPA" if is_es else "ENG")).upper()
    default_lang_tag = "es" if default_lang_code == "SPA" else "en"
    default_email = "omop-data@hospital.example.org"
    default_url = "https://hospital.example.org/omop"
    default_hdab_name = (
        "Espacio Nacional de Datos de Salud (ENDS) - HDAB"
        if is_es
        else "National Health Data Access Body (HDAB)"
    )
    default_hdab_email = "hdab@salud-demo.example.es" if is_es else "hdab@health-demo.example.eu"
    default_hdab_url = (
        "https://hdab.salud-demo.example.es/" if is_es else "https://hdab.health-demo.example.eu/"
    )

    if interactive:
        default_org = typer.prompt("Hospital / Data Holder name", default=default_org)
        default_email = typer.prompt("Technical contact email", default=default_email)
        default_url = typer.prompt("Dataset landing page URL", default=default_url)
        default_country = typer.prompt("Country code (EU NAL)", default=default_country).upper()
        default_hdab_name = typer.prompt("HDAB authority name", default=default_hdab_name)
        default_hdab_email = typer.prompt("HDAB contact email", default=default_hdab_email)
        prompted_ar = (
            typer.prompt(
                "Access rights (NON_PUBLIC / RESTRICTED / PUBLIC)",
                default=access_rights,
            )
            .strip()
            .upper()
        )
        if prompted_ar not in {"NON_PUBLIC", "RESTRICTED", "PUBLIC"}:
            err_console.print(f"[red]Error:[/red] Invalid access_rights: {prompted_ar}")
            raise typer.Exit(code=2)
        access_rights = cast(Literal["NON_PUBLIC", "RESTRICTED", "PUBLIC"], prompted_ar)

    langs = ["SPA", "ENG"] if default_lang_code == "SPA" else [default_lang_code]
    payload: dict[str, object] = {
        "dataset_uri_base": "https://catalogo.hospital.example.es/omop"
        if is_es
        else "https://catalogue.hospital.example.eu/omop",
        "identifier_prefix": f"urn:omop:{default_country.lower()}",
        "default_lang": default_lang_tag,
        "access_rights": access_rights,
        "dataset_types": ["STATISTICAL"],
        "health_categories": ["EHRS"],
        "languages": langs,
        "spatial": [default_country],
        "applicable_legislation": ["http://data.europa.eu/eli/reg/2025/327/oj"],
        "health_themes": ["HEALTH_SYSTEMS"],
        "health_activities": ["HOSPITAL_RECORDS"],
        "accrual_periodicity": "MONTHLY",
        "temporal_resolution": "P1D",
        "publisher": {
            "name": default_org,
            "publisher_type": "inpatient-institute",
            "email": default_email,
            "contact_page": default_url,
        },
        "hdab": {
            "name": default_hdab_name,
            "publisher_type": "national-authority",
            "email": default_hdab_email,
            "contact_page": default_hdab_url,
        },
        "contact_point": {
            "fn": f"OMOP Data Office — {default_org}",
            "email": default_email,
            "url": default_url,
        },
        "purpose": (
            "Secondary-use observational clinical research under EHDS Regulation (EU) 2025/327."
        ),
        "legal_basis_description": (
            "Regulation (EU) 2025/327 (EHDS Chapter IV) and GDPR Art. 9(2)(j)."
        ),
        "landing_page": default_url,
        "distributions": [
            {
                "title": "Secure Processing Environment (SPE) Access",
                "description": "Federated OHDSI analysis execution subject to HDAB Data Permit.",
                "access_url": default_hdab_url,
                "format": "SQL",
                "availability": "AVAILABLE",
                "status": "COMPLETED",
                "license": "http://publications.europa.eu/resource/authority/licence/CC_BY_4_0",
                "rights_statement": "Access conditional on valid HDAB Data Permit.",
            }
        ],
        "sdc": {
            "min_cell_count": 10,
            "person_rounding": 100,
            "record_rounding": 1000,
            "age_lower_percentile": 0.10,
            "age_upper_percentile": 0.90,
            "age_basis": "entry",
            "temporal_granularity": "month",
        },
    }

    output.parent.mkdir(parents=True, exist_ok=True)
    header = (
        "# Generated by `omop2healthdcat init` — HealthDCAT-AP Release 8 governance template.\n"
        "# IMPORTANT: Review and adapt all values before publishing:\n"
        "#   - Replace `.example.es` / `.example.org` URIs with your institutional domains.\n"
        "#   - Mandatory fields: dataset_uri_base, health_categories, publisher.publisher_type,\n"
        "#     dataset_types (when access_rights=NON_PUBLIC), hdab, contact_point, distributions.\n"
        "#   - Optional fields (omit if unknown, never guess): health_themes, health_activities,\n"
        "#     accrual_periodicity, temporal_resolution, dataset_version, custodian.\n"
        "#   - Inspect valid EU codes offline via `omop2healthdcat vocab`.\n\n"
    )
    output.write_text(
        header + yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    # Self-check generated YAML against Pydantic schema
    GovernanceConfig.from_yaml(output)
    console.print(f"Created validated governance template at [bold]{output}[/bold]")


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
        profile = apply_governance_to_profile(
            extract_from_directory(demo_path / "ares_export", gov.sdc), gov
        )

    graph = compile_healthdcat_graph(profile, gov, include_catalog=False)
    report = validate_healthdcat_graph(graph)

    output_dir.mkdir(parents=True, exist_ok=True)
    profile_path = output_dir / "profile.json"
    ttl_path = output_dir / "dataset.ttl"
    jsonld_path = output_dir / "dataset.jsonld"
    html_rep_path = output_dir / "audit_report.html"
    md_rep_path = output_dir / "audit_report.md"

    profile_path.write_text(profile.model_dump_json(indent=2), encoding="utf-8")
    ttl_path.write_text(serialize_graph(graph, "ttl"), encoding="utf-8")
    jsonld_path.write_text(serialize_graph(graph, "jsonld"), encoding="utf-8")
    _write_dpo_report(
        html_rep_path, profile=profile, gov=gov, validation_report=report, triple_count=len(graph)
    )
    _write_dpo_report(
        md_rep_path, profile=profile, gov=gov, validation_report=report, triple_count=len(graph)
    )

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
        f"Outputs written to [bold]{output_dir}[/bold] "
        "(profile.json, dataset.ttl, dataset.jsonld, audit_report.html, audit_report.md)"
    )

    if not report.conforms_mandatory:
        raise typer.Exit(code=1)
