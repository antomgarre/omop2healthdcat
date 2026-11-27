"""Self-contained DPO / Ethics Committee Privacy & SHACL Audit Report generator."""

from __future__ import annotations

import html
from datetime import UTC, datetime

from .compiler.csvw import get_omop_table_column_counts, resolve_omop_schema_family
from .extractors._common import apply_governance_to_profile
from .models import (
    CountStatus,
    DatasetProfile,
    GovernanceConfig,
    SdcAuditTrace,
    resolve_primary_text,
)
from .validator import ValidationIssue, ValidationReport

_UPSTREAM_EU_PREFIXES = (
    "http://publications.europa.eu/resource/authority/",
    "https://hdeu-dcat.data.health.europa.eu/resource/authority/",
)

_DATASET_WARNING_HINTS: dict[str, str] = {
    "http://www.w3.org/ns/dqv#hasQualityAnnotation": (
        "Run OHDSI Data Quality Dashboard (dqdashboard_results table or --dqd-json) "
        "to attach quality metrics."
    ),
    "http://purl.org/dc/terms/isReferencedBy": (
        "Optional: add DOIs or URLs of peer-reviewed publications describing this cohort."
    ),
    "http://purl.org/dc/terms/relation": (
        "Optional: link related datasets, umbrella cohorts, or companion studies."
    ),
    "http://purl.org/dc/terms/source": (
        "Optional: reference upstream source registries or federated sub-cohorts if applicable."
    ),
    "http://www.w3.org/ns/adms#sample": (
        "Optional: configure sample_url in governance.yaml to link a synthetic OMOP sample."
    ),
    "http://healthdataportal.eu/ns/health#analytics": (
        "Optional: configure analytics_url in governance.yaml to expose an OHDSI ARES/Achilles endpoint."
    ),
    "http://xmlns.com/foaf/0.1/page": (
        "Optional: add documentation_urls in governance.yaml or CDM_SOURCE documentation URI."
    ),
    "http://www.w3.org/ns/dcat#landingPage": (
        "Optional: set landing_page in governance.yaml for the institutional dataset portal."
    ),
}


def _partition_warnings(
    warnings: list[ValidationIssue],
) -> tuple[list[ValidationIssue], list[ValidationIssue]]:
    """Split SHACL warnings into dataset-level recommendations vs. upstream EU authority notes."""
    dataset_warnings: list[ValidationIssue] = []
    upstream_warnings: list[ValidationIssue] = []
    for w in warnings:
        if w.focus_node.startswith(_UPSTREAM_EU_PREFIXES):
            upstream_warnings.append(w)
        else:
            dataset_warnings.append(w)
    return dataset_warnings, upstream_warnings


def _audit_trace(profile: DatasetProfile, gov: GovernanceConfig) -> SdcAuditTrace:
    if profile.sdc_audit is not None:
        return profile.sdc_audit
    return SdcAuditTrace(
        min_cell_count=gov.sdc.min_cell_count,
        person_rounding=gov.sdc.person_rounding,
        record_rounding=gov.sdc.record_rounding,
    )


def _format_coding_codes(coding_systems: list[str]) -> str:
    if not coding_systems:
        return "None"
    return ", ".join(uri.rsplit("/", 1)[-1] for uri in coding_systems)


def _format_rounding_status(step: int, status: CountStatus) -> str:
    if status == "rounded_up_to_floor":
        return f"Step `{step}` (`rounded_up_to_floor` — elevated to minimum step floor)"
    return f"Step `{step}` (`{status}`)"


def render_audit_report_markdown(
    profile: DatasetProfile,
    gov: GovernanceConfig,
    validation: ValidationReport,
    triple_count: int,
) -> str:
    """Render a clear, non-disclosive Markdown audit report for DPO sign-off."""
    profile = apply_governance_to_profile(profile, gov)
    display_title = resolve_primary_text(
        gov.title, gov.default_lang, fallback=profile.cdm_source_name
    )
    audit = _audit_trace(profile, gov)
    schema_family = resolve_omop_schema_family(profile.cdm_version)
    table_cols = get_omop_table_column_counts(profile.populated_tables, profile.cdm_version)
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    verdict = "PASS" if validation.conforms_mandatory else "FAIL"
    dataset_warnings, upstream_warnings = _partition_warnings(validation.warnings)

    lines: list[str] = [
        f"# EHDS / HealthDCAT-AP Release 8 Audit Report: {display_title}",
        "",
        f"- **Generated:** {generated_at}",
        f"- **Compliance Verdict:** **{verdict}** (`HealthData@EU` Release 8 — `{validation.access_level}`)",
        f"- **Mandatory SHACL Violations:** `{len(validation.violations)}`",
        (
            "- **Optional SHACL Recommendations (Warnings):** "
            f"`{len(dataset_warnings)}` dataset-level, `{len(upstream_warnings)}` "
            "upstream EU authority notes (no hospital action required)"
        ),
        f"- **Validation Time / RDF Size:** `{validation.elapsed_ms:.1f} ms` / `{triple_count} triples`",
        "",
        "## 1. Privacy & Statistical Disclosure Control (SDC) Attestation",
        "",
        "> **Zero patient-level records are exported.** All quantitative descriptors are derived "
        "exclusively from pre-aggregated OMOP/Achilles statistics and sanitized under the "
        "following Statistical Disclosure Control (SDC) policy:",
        "",
        "| Control | Applied Policy / Outcome |",
        "| :--- | :--- |",
        f"| Small-cell suppression threshold (`min_cell_count`) | `< {audit.min_cell_count}` individuals/records suppressed |",
        f"| Individual count rounding (`person_rounding`) | {_format_rounding_status(audit.person_rounding, audit.individuals_status)} |",
        f"| Record count rounding (`record_rounding`) | {_format_rounding_status(audit.record_rounding, audit.records_status)} |",
        f"| Typical age protection (`minTypicalAge` / `maxTypicalAge`) | `{audit.age_method}` (extreme min/max ages suppressed) |",
        f"| Temporal coverage generalization | Truncated to `{audit.temporal_truncation}` boundaries |",
        f"| Suppressed OMOP tables (`< min_cell_count` or `-5`) | {', '.join(audit.suppressed_tables) if audit.suppressed_tables else 'None'} |",
        f"| Upstream pre-censored Achilles cells (`< 0`) | `{audit.upstream_censored_cells}` cells excluded from numeric sums |",
        "",
        "## 2. External Metadata Disclosure Summary",
        "",
        "| HealthDCAT-AP Field | Published Value |",
        "| :--- | :--- |",
        f"| Dataset Title (`dct:title`) | {display_title} |",
        f"| Access Rights (`dct:accessRights`) | `{gov.access_rights}` |",
        f"| OMOP CDM / Vocabulary | `v{profile.cdm_version}` (CSVW schema `v{schema_family}`) / `{profile.vocabulary_version or 'N/A'}` |",
        f"| Applicable Legislation | {', '.join(gov.applicable_legislation)} |",
        f"| Health Categories (Art. 51 EHDS) | {', '.join(gov.health_categories)} |",
        f"| Publisher (`dct:publisher`) | {gov.publisher.name} ({gov.publisher.publisher_type}) |",
        f"| Custodian (`geodcatap:custodian`) | {gov.custodian.name if gov.custodian else 'N/A'} |",
        f"| HDAB (`healthdcatap:hdab`) | {gov.hdab.name} |",
        f"| Technical Contact (`dcat:contactPoint`) | {gov.contact_point.fn} ({gov.contact_point.email or gov.contact_point.url}) |",
        f"| Unique Individuals (`numberOfUniqueIndividuals`) | `{profile.number_of_unique_individuals if profile.number_of_unique_individuals is not None else 'Suppressed / N/A'}` |",
        f"| Clinical Records (`numberOfRecords`) | `{profile.number_of_records if profile.number_of_records is not None else 'Suppressed / N/A'}` |",
        f"| Typical Age Span (`minTypicalAge`..`maxTypicalAge`) | `{profile.min_typical_age}` .. `{profile.max_typical_age}` |",
        f"| Temporal Coverage (`dct:temporal`) | `{profile.temporal_start}` .. `{profile.temporal_end}` |",
        f"| EU Coding Systems (`hasCodingSystem`) | {_format_coding_codes(profile.coding_systems)} |",
        "| Data Quality Dashboard (`dqv:hasQualityAnnotation`) | "
        + (
            f"{profile.dqd.pct_passed}% pass ({profile.dqd.passed_checks}/{profile.dqd.total_checks} checks)"
            if profile.dqd and profile.dqd.pct_passed is not None
            else "Not provided"
        )
        + " |",
        "",
        "## 3. Exposed Structural Schema (`csvw:TableGroup` — Zero Patient Rows)",
        "",
        "| OMOP Table | Documented Columns |",
        "| :--- | :---: |",
    ]
    if table_cols:
        for tbl, ncols in table_cols.items():
            lines.append(f"| `{tbl}` | {ncols} |")
    else:
        lines.append("| *(none)* | 0 |")

    if profile.extraction_warnings:
        lines.extend(["", "### Extraction Notes", ""])
        for note in profile.extraction_warnings:
            lines.append(f"- {note}")

    lines.extend(["", "## 4. SHACL Validation Details", ""])
    if validation.violations:
        lines.append("### Mandatory Violations (`sh:Violation`)")
        for v in validation.violations:
            lines.append(f"- `{v.focus_node}` [`{v.path}`]: {v.message}")
    else:
        lines.append(
            "- **Mandatory Rules:** `0` violations — ready for EHDS / HDAB catalogue submission."
        )

    if dataset_warnings:
        lines.extend(
            [
                "",
                f"### Dataset Optional Recommendations (`sh:Warning`, {len(dataset_warnings)})",
            ]
        )
        for w in dataset_warnings:
            hint = _DATASET_WARNING_HINTS.get(w.path or "")
            hint_suffix = f" — *{hint}*" if hint else ""
            lines.append(f"- `{w.focus_node}` [`{w.path}`]: {w.message}{hint_suffix}")

    if upstream_warnings:
        lines.extend(
            [
                "",
                (
                    "### Upstream EU Authority Vocabulary Notes "
                    f"(No Hospital Action Required, {len(upstream_warnings)})"
                ),
                "",
                "> Official European Publications Office SKOS concepts (such as `country/ESP` "
                "typed as `dct:Location` under DCAT-AP `dct:spatial` range rules) omit "
                "`dcat:bbox` / `dcat:centroid` geometry triples in upstream DCAT-AP "
                "`:Location_Shape` (`catalogue/shapes_recommended.ttl`). Do **not** alter official "
                "EU authority URIs.",
                "",
            ]
        )
        for w in upstream_warnings:
            lines.append(f"- `{w.focus_node}` [`{w.path}`]: {w.message}")

    return "\n".join(lines) + "\n"


def render_audit_report_html(
    profile: DatasetProfile,
    gov: GovernanceConfig,
    validation: ValidationReport,
    triple_count: int,
) -> str:
    """Render a self-contained print-ready HTML audit report for DPO / Ethics review."""
    esc = html.escape
    profile = apply_governance_to_profile(profile, gov)
    display_title = resolve_primary_text(
        gov.title, gov.default_lang, fallback=profile.cdm_source_name
    )
    audit = _audit_trace(profile, gov)
    schema_family = resolve_omop_schema_family(profile.cdm_version)
    table_cols = get_omop_table_column_counts(profile.populated_tables, profile.cdm_version)
    generated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    is_pass = validation.conforms_mandatory
    badge_bg = "#14532d" if is_pass else "#7f1d1d"
    badge_txt = (
        "PASS — 0 Mandatory Violations"
        if is_pass
        else f"FAIL — {len(validation.violations)} Violations"
    )

    suppressed_html = (
        ", ".join(f"<code>{esc(t)}</code>" for t in audit.suppressed_tables)
        if audit.suppressed_tables
        else "<em>None</em>"
    )
    dqd_str = (
        f"{profile.dqd.pct_passed}% passed ({profile.dqd.passed_checks}/{profile.dqd.total_checks})"
        if profile.dqd and profile.dqd.pct_passed is not None
        else "Not provided"
    )

    table_rows_html = (
        "".join(
            f"<tr><td><code>{esc(tbl)}</code></td><td>{ncols}</td></tr>"
            for tbl, ncols in table_cols.items()
        )
        or "<tr><td colspan='2'><em>No OMOP tables exposed</em></td></tr>"
    )

    if validation.violations:
        viol_items = "".join(
            f"<li><code>{esc(v.focus_node)}</code> [<code>{esc(v.path or '')}</code>]: {esc(v.message)}</li>"
            for v in validation.violations
        )
        viol_html = f"<ul class='warn-list'>{viol_items}</ul>"
    else:
        viol_html = "<p class='ok-note'>0 mandatory SHACL violations detected against HealthDCAT-AP Release 8.</p>"

    dataset_warnings, upstream_warnings = _partition_warnings(validation.warnings)

    ds_warn_parts: list[str] = []
    for w in dataset_warnings:
        hint = _DATASET_WARNING_HINTS.get(w.path or "")
        hint_html = f" <em>&mdash; {esc(hint)}</em>" if hint else ""
        ds_warn_parts.append(
            f"<li><code>{esc(w.focus_node)}</code> [<code>{esc(w.path or '')}</code>]: "
            f"{esc(w.message)}{hint_html}</li>"
        )
    ds_warn_html = (
        f"<ul>{''.join(ds_warn_parts)}</ul>"
        if ds_warn_parts
        else "<p><em>No dataset-level optional warnings.</em></p>"
    )

    upstream_warn_section = ""
    if upstream_warnings:
        up_items = "".join(
            f"<li><code>{esc(w.focus_node)}</code> [<code>{esc(w.path or '')}</code>]: {esc(w.message)}</li>"
            for w in upstream_warnings
        )
        upstream_warn_section = f"""
  <details>
    <summary>Upstream EU Authority Notes &mdash; No Hospital Action Required (<code>sh:Warning</code>: {len(upstream_warnings)})</summary>
    <p class="muted-note">Official European Publications Office SKOS concepts (such as <code>country/ESP</code> typed as <code>dct:Location</code> under DCAT-AP <code>dct:spatial</code> range rules) omit <code>dcat:bbox</code> and <code>dcat:centroid</code> geometry triples in upstream DCAT-AP <code>:Location_Shape</code>. Do <strong>not</strong> alter official EU authority URIs.</p>
    <ul>{up_items}</ul>
  </details>"""

    ind_status_note = (
        " &mdash; elevated to minimum step floor"
        if audit.individuals_status == "rounded_up_to_floor"
        else ""
    )
    rec_status_note = (
        " &mdash; elevated to minimum step floor"
        if audit.records_status == "rounded_up_to_floor"
        else ""
    )
    extraction_notes_html = (
        "<h3>Extraction Notes</h3><ul>"
        + "".join(f"<li>{esc(note)}</li>" for note in profile.extraction_warnings)
        + "</ul>"
        if profile.extraction_warnings
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>EHDS DPO Audit Report — {esc(display_title)}</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; color: #1e293b; max-width: 960px; margin: 2rem auto; padding: 0 1.25rem; line-height: 1.5; }}
    header {{ border-bottom: 2px solid #cbd5e1; padding-bottom: 1rem; margin-bottom: 1.5rem; display: flex; justify-content: space-between; align-items: flex-start; gap: 1rem; }}
    h1 {{ margin: 0 0 0.25rem 0; font-size: 1.4rem; }}
    h2 {{ margin-top: 1.75rem; font-size: 1.1rem; color: #0f172a; border-left: 4px solid #2563eb; padding-left: 0.6rem; }}
    .badge {{ background: {badge_bg}; color: #fff; padding: 0.4rem 0.8rem; border-radius: 6px; font-weight: 600; font-size: 0.9rem; white-space: nowrap; }}
    .attestation {{ background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 8px; padding: 0.9rem 1rem; margin: 1rem 0; }}
    table {{ width: 100%; border-collapse: collapse; margin: 0.75rem 0 1.25rem 0; font-size: 0.92rem; }}
    th, td {{ border: 1px solid #cbd5e1; padding: 0.45rem 0.65rem; text-align: left; vertical-align: top; }}
    th {{ background: #f8fafc; font-weight: 600; width: 34%; }}
    code {{ background: #f1f5f9; padding: 0.1rem 0.3rem; border-radius: 4px; font-size: 0.88em; }}
    .ok-note {{ color: #14532d; font-weight: 600; }}
    .warn-list {{ color: #7f1d1d; }}
    .muted-note {{ color: #475569; font-size: 0.9rem; margin: 0.4rem 0; }}
    details {{ margin: 0.6rem 0; }}
    footer {{ margin-top: 2rem; font-size: 0.82rem; color: #64748b; border-top: 1px solid #e2e8f0; padding-top: 0.75rem; }}
    @media print {{ body {{ margin: 0.5cm; }} }}
  </style>
</head>
<body>
  <header>
    <div>
      <h1>EHDS / HealthDCAT-AP Release 8 DPO Audit Report</h1>
      <div><strong>{esc(display_title)}</strong> &middot; Profile: <code>{esc(validation.access_level)}</code> &middot; {esc(generated_at)}</div>
    </div>
    <div class="badge">{esc(badge_txt)}</div>
  </header>

  <div class="attestation">
    <strong>Zero Patient-Level Data Exported:</strong> Metadata is compiled strictly from aggregate OHDSI Achilles/DQD summaries and OMOP schema definitions, sanitized with Statistical Disclosure Control (SDC). Validated offline in <code>{validation.elapsed_ms:.1f} ms</code> ({triple_count} RDF triples).
  </div>

  <h2>1. Statistical Disclosure Control (SDC) Policy</h2>
  <table>
    <tr><th>Small-cell suppression threshold</th><td>&lt; {audit.min_cell_count} individuals or records</td></tr>
    <tr><th>Individual count rounding</th><td>Nearest {audit.person_rounding} (<code>{esc(audit.individuals_status)}</code>{ind_status_note})</td></tr>
    <tr><th>Record count rounding</th><td>Nearest {audit.record_rounding} (<code>{esc(audit.records_status)}</code>{rec_status_note})</td></tr>
    <tr><th>Typical age bounds</th><td><code>{esc(audit.age_method)}</code> (extreme min/max ages suppressed)</td></tr>
    <tr><th>Temporal coverage</th><td>Truncated to <code>{esc(audit.temporal_truncation)}</code></td></tr>
    <tr><th>Suppressed small-cell tables</th><td>{suppressed_html}</td></tr>
    <tr><th>Upstream pre-censored Achilles cells (&lt; 0)</th><td><code>{audit.upstream_censored_cells}</code> cells excluded from numeric sums</td></tr>
  </table>

  <h2>2. Published Metadata Summary</h2>
  <table>
    <tr><th>Access Rights</th><td><code>{esc(gov.access_rights)}</code></td></tr>
    <tr><th>OMOP CDM / Vocabulary</th><td>v{esc(profile.cdm_version)} (CSVW v{esc(schema_family)}) / {esc(profile.vocabulary_version or "N/A")}</td></tr>
    <tr><th>Applicable Legislation</th><td>{esc(", ".join(gov.applicable_legislation))}</td></tr>
    <tr><th>Health Categories (EHDS Art. 51)</th><td>{esc(", ".join(gov.health_categories))}</td></tr>
    <tr><th>Publisher</th><td>{esc(gov.publisher.name)} (<code>{esc(gov.publisher.publisher_type or "")}</code>)</td></tr>
    <tr><th>Custodian</th><td>{esc(gov.custodian.name) if gov.custodian else "N/A"}</td></tr>
    <tr><th>HDAB</th><td>{esc(gov.hdab.name)}</td></tr>
    <tr><th>Contact Point</th><td>{esc(gov.contact_point.fn)} ({esc(gov.contact_point.email or gov.contact_point.url or "")})</td></tr>
    <tr><th>Unique Individuals (Sanitized)</th><td><code>{esc(str(profile.number_of_unique_individuals))}</code></td></tr>
    <tr><th>Clinical Records (Sanitized)</th><td><code>{esc(str(profile.number_of_records))}</code></td></tr>
    <tr><th>Typical Age Span</th><td>{esc(str(profile.min_typical_age))} &ndash; {esc(str(profile.max_typical_age))} years</td></tr>
    <tr><th>Temporal Coverage</th><td>{esc(str(profile.temporal_start))} .. {esc(str(profile.temporal_end))}</td></tr>
    <tr><th>EU Coding Systems</th><td>{esc(_format_coding_codes(profile.coding_systems))}</td></tr>
    <tr><th>Data Quality Dashboard</th><td>{esc(dqd_str)}</td></tr>
  </table>

  <h2>3. Exposed Variable Dictionary (<code>csvw:TableGroup</code>)</h2>
  <table>
    <tr><th>OMOP Table</th><th>Documented Columns</th></tr>
    {table_rows_html}
  </table>
  {extraction_notes_html}

  <h2>4. SHACL Validation Details</h2>
  {viol_html}
  <details>
    <summary>Dataset Optional Recommendations (<code>sh:Warning</code>: {len(dataset_warnings)})</summary>
    {ds_warn_html}
  </details>{upstream_warn_section}

  <footer>Generated by <code>omop2healthdcat</code> against European Commission HealthDCAT-AP Release 8 SHACL rules.</footer>
</body>
</html>
"""
