# Changelog

All notable changes to `omop2healthdcat` are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.0] - 2026-11-27

### Breaking Changes (Semantic Rigor & Zero Invented Metadata)
- **`GovernanceConfig` mandatory vs. optional separation:** `health_categories` and `publisher.publisher_type` are now explicitly required without silent fallback defaults; `dataset_types` is required when `access_rights == "NON_PUBLIC"`. Optional descriptors (`health_themes`, `health_activities`, `accrual_periodicity`, `temporal_resolution`, `dataset_version`, `catalog_publisher_type`, `DistributionConfig.{format,status,license}`) default to `None` / `[]` and are never synthesized unless configured.
- **`dcat:version` decoupling:** Never emits `OMOP-CDM-{cdm_version}` as the dataset release version; uses explicit `dataset_version` or ISO `cdm_release_date` / `source_release_date` when available.
- **Typical age statistical estimators (`SdcConfig.age_basis`):** Removed the invalid cross-distribution percentile sum `p10(103) + p90(105)`. Added `age_basis: Literal["entry", "observed_person_years"] = "entry"` with pure single-distribution estimators (`achilles_103_entry_age_p10_p90`, `achilles_101_entry_histogram_p10_p90`, `achilles_116_person_year_decile_p10_p90`) plus optional `min_typical_age_override` / `max_typical_age_override` in `GovernanceConfig`.

### Added
- **Multilingual metadata (`LocalizedText`):** `title`, `description`, `purpose`, and `population_coverage` in `GovernanceConfig` accept either a string or a `dict[str, str]` language map (e.g. `@es` and `@en` simultaneously for federated national-to-EU catalogues).
- **Source clinical vocabulary discovery:** Extracts OHDSI Achilles source-concept analyses (`225, 325, 425, 525, 625, 725, 825, 1325, 1425, 1825, 2125`) and fallback unstratified domain totals (`230..2130`), expanding `OMOP_VOCAB_TO_EU_CODE` across all 32 official EU `coding-system` concepts (`ICD-10-NAT`, `PROC-CODES-NAT`, `OPS`, `ORDO`, `ICF`, `ICHI`, `EDQM`, `DICOM-CT`, `EMDN`, `GMDN`, `NPU`, `WHODRUG`, etc.).
- **SDC floor & censorship auditing:** `SdcAuditTrace` records `rounded_up_to_floor` when counts between `min_cell_count` and `rounding_step` are elevated to the minimum rounding floor, as well as `upstream_censored_cells` for negative Achilles cells (`-5`).
- **Reproducible upstream lockfile:** `scripts/compile_resources.py` fetches pinned upstream HealthDCAT-AP Release 8 (`cd7841fc`) and OHDSI CDM (`v5.4.0`, `v5.3.2`) sources, synchronizes `examples/` with bundled package fixtures, and verifies SHA-256 digests in `SOURCES_LOCK.json`.
- **Static typing, PostgreSQL CI, Docker, and citation:** Added PEP 561 `py.typed` + `mypy` (`pydantic.mypy`), PostgreSQL 16 read-only multi-schema CI job, scheduled non-blocking EU ITB conformance workflow, multi-stage non-root `Dockerfile`, and `CITATION.cff`.

### Fixed & Hardened
- **Aggregate-before-suppress SDC order:** Domain event counts are summed prior to applying `min_cell_count` at table/dataset output boundaries while keeping per-concept `min_cell_count` gating on vocabulary inference.
- **SQL security & portability:** Added strict regex validation on SQL schema/table identifiers, session-level read-only enforcement (`postgresql_readonly=True`, SQLite `?mode=ro`, DuckDB `read_only=True`), ANSI `fetchone()` instead of vendor-specific `LIMIT 1`, non-silent error propagation on `achilles_results`, and structured `DatasetProfile.extraction_warnings`.
- **Directory vocabulary filtering:** `concept.csv` is now consulted strictly for concept IDs referenced in clinical analyses (`>= min_cell_count`), preventing unreferenced Athena vocabulary dumps from inflating `hasCodingSystem`.
- **Single-violation SHACL normalization:** Unpathed `[ sh:or (...) ]` constraints in Release 8 `:Dataset_Shape` are promoted to sibling `sh:NodeShape`s inheriting `sh:targetClass`, eliminating duplicate `sh:node` wrapper violations in `pySHACL`.
- **RFC 2606 example hygiene:** Replaced real government domains in demo/init templates with reserved `.example.es` / `.example.eu` / `.example.org` URIs.

## [0.2.0] - 2026-11-24

### Added
- Support for OMOP CDM `v5.3` alongside `v5.4` CSVW variable schemas, SQL `dqdashboard_results` extraction, DPO HTML/Markdown privacy & SHACL audit reports, and `vocab` / `init` CLI subcommands.
- Partitioned DPO audit report warnings into actionable dataset recommendations vs. upstream EU Publications Office `:Location_Shape` notes, plus GitHub Actions CI across Python `3.11`–`3.14` and Release 8 SHACL compatibility documentation.

## [0.1.0] - 2026-11-24

### Added
- Initial three-layer architecture: OMOP/Achilles/ARES directory & SQL extractors with SDC privacy primitives, HealthDCAT-AP Release 8 RDF compiler with OMOP CDM `v5.3`/`v5.4` CSVW variable dictionaries, offline air-gapped SHACL validator (`eu_skos_index.json.gz`), HTML/Markdown DPO audit reports, and Typer CLI (`demo`, `init`, `vocab`, `generate`, `validate`).
