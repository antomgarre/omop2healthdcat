# `omop2healthdcat`

[![CI](https://github.com/antomgarre/omop2healthdcat/actions/workflows/ci.yml/badge.svg)](https://github.com/antomgarre/omop2healthdcat/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-green.svg)](LICENSE)
[![HealthDCAT-AP](https://img.shields.io/badge/HealthDCAT--AP-Release%208-003399.svg)](https://healthdcat-ap.github.io/)
[![OMOP CDM](https://img.shields.io/badge/OMOP%20CDM-v5.3%20%7C%20v5.4-orange.svg)](https://ohdsi.github.io/CommonDataModel/)

**Deterministic compiler and air-gapped SHACL validator that turns OHDSI OMOP CDM (`v5.3` & `v5.4`), Achilles, Data Quality Dashboard (DQD), and ARES aggregate outputs into EHDS `HealthDCAT-AP` Release 8 RDF metadata — with built-in Statistical Disclosure Control (SDC) and DPO sign-off audit reports.**

> Designed for the **European Health Data Space (EHDS) Regulation (EU) 2025/327**, **HealthData@EU**, and national health data nodes such as **ENDS** (Spain) or **Health-RI**, bridging the OHDSI/OMOP clinical research ecosystem (`DARWIN EU`, `EHDEN`) with European metadata catalogues.

---

## Why `omop2healthdcat`?

Under Chapter IV of the EHDS Regulation (EU) 2025/327, health data holders must publish machine-readable `HealthDCAT-AP` RDF metadata (`Turtle` / `JSON-LD`) describing their clinical datasets, variable schemas (`csvw:TableGroup`), coding systems, population scale, temporal coverage, and data quality indicators.

Hospitals and research networks running **OMOP CDM** and **OHDSI Achilles / DQD / ARES** already compute nearly all structural and quantitative metadata required — yet teams still face three recurring bottlenecks:

1. **Manual portal transcription** that drifts out of sync after every ETL refresh.
2. **Strict European SHACL validation rules** (19 EU Named Authority Lists, conditional cardinality constraints, and access-right profiles).
3. **Data Protection Officer (DPO) sign-off**, requiring formal proof that no patient-level rows, exact small-cell counts, or rare disease indicators are disclosed in public metadata.

`omop2healthdcat` automates that pipeline **100% deterministically** (pure Python, no LLMs at runtime, no patient-level queries, and no silent fallback defaults for optional descriptors).

---

## Architecture in 3 Decoupled Layers

```mermaid
flowchart LR
    A["OMOP + Achilles / DQD / ARES<br/>(Read-Only SQL or CSV/JSON Folder)"] --> B["Layer 1: Extractor + SDC Filter<br/>(Sanitized DatasetProfile + SdcAuditTrace)"]
    G["governance.yaml<br/>(Legal, HDAB & Access Metadata)"] --> C["Layer 2: HealthDCAT-AP R8 Compiler<br/>+ Air-Gapped SHACL Validator (~0.2 s)"]
    B --> C
    C --> D["Layer 3: Catalogue Deliverables<br/>(.ttl / .jsonld / .rdf + DPO Audit Report)"]
```

1. **Layer 1 — Read-Only OMOP / Achilles / ARES Extractor + SDC Filter:**
   - **SQL mode (`--db-url`):** Enforces session-level read-only access (`PostgreSQL` `READ ONLY` transactions, `SQLite` `?mode=ro` URIs, `DuckDB` `read_only=True`), strict SQL identifier validation, and ANSI-portable queries across multi-schema deployments (`--cdm-schema`, `--results-schema`, `--vocab-schema`).
   - **Directory mode (`--from-dir`):** Reads exported `achilles_results.csv`, `achilles_results_dist.csv`, `dq-result.json`, or native `OHDSI ARES` JSON/CSV folders with zero clinical database connectivity.
   - Emits an inspectable `DatasetProfile` JSON (`--dump-profile`) with a complete `SdcAuditTrace`.
2. **Layer 2 — Deterministic `HealthDCAT-AP` Release 8 Compiler + Air-Gapped SHACL Validator:**
   - Combines `DatasetProfile` + `governance.yaml` into `Turtle`, `JSON-LD`, or `RDF/XML`, supporting **multilingual `@es` / `@en` / EU literals** for national-to-EU federated catalogues.
   - Emits `csvw:TableGroup` / `csvw:Table` / `csvw:Column` structural variable dictionaries from official **OMOP CDM `v5.3` and `v5.4`** specifications strictly for non-suppressed populated tables.
   - Bundles the official DG SANTE `HealthDCAT-AP` Release 8 SHACL shapes (`NON_PUBLIC`, `RESTRICTED`, `PUBLIC`) and a deterministic index of **15,447 EU SKOS concepts** (verified via `SOURCES_LOCK.json`) for sub-second validation inside isolated hospital networks.
3. **Layer 3 — Catalogue Outputs & Self-Contained DPO Audit Reports:**
   - Outputs standard `.ttl`, `.jsonld`, or `.rdf` files validated against both offline `pySHACL` and the European Commission `HealthData@EU` Interoperability Test Bed (ITB) validator, alongside print-ready **HTML / Markdown DPO & Ethics Committee reports** (`--report`).

---

## Metadata Mapping & Governance Separation

`omop2healthdcat` never guesses optional semantic claims: every RDF statement comes either from an audited OMOP/Achilles aggregate or from an explicit field in `governance.yaml`.

| `HealthDCAT-AP` Property | Source | Privacy / Validation Rule |
| :--- | :--- | :--- |
| `dct:title`, `dct:description` | `cdm_source` or `governance.yaml` | Supports multilingual maps (`{"es": "...", "en": "..."}`) |
| `dct:issued`, `dct:modified`, `dcat:version` | `cdm_source` release dates / `dataset_version` | Never conflates OMOP CDM model version (`v5.4`) with dataset release |
| `healthdcatap:numberOfUniqueIndividuals` | Achilles `1` or ARES `person.json` | Suppressed if `< min_cell_count`; rounded to `person_rounding` |
| `healthdcatap:numberOfRecords` | Achilles `*01` (fallback `*30`) / ARES | Sums primary event domains only (excludes `drug_era` / `condition_era`); rounded to `record_rounding` |
| `healthdcatap:minTypicalAge`, `maxTypicalAge` | Achilles `103` / `101`, `116`, or override | Pure single-distribution `p10`–`p90` (`entry` default, or explicit `observed_person_years` / override) |
| `dct:temporal` (`startDate` / `endDate`) | Achilles `111`, `112` / ARES | Month/year counts `>= min_cell_count`, truncated to `month` or `year` bounds |
| `healthdcatap:hasCodingSystem` | Achilles `*00`, `*01`, `*25` + `concept` | Discovers standard (`SNOMED`, `LOINC`, `RxNorm`) and local source vocabularies (`ICD10ES`, `ICD10GM`, `CIM10`, `OPS`, `CCAM`, `ICD10PCS`) with per-concept `count >= min_cell_count` |
| `healthdcatap:hasVariables` (`csvw:TableGroup`) | Populated tables + OMOP `v5.3`/`v5.4` spec | Exposes column names/types/descriptions only (`0` patient rows); suppresses small-cell tables |
| `dqv:hasQualityAnnotation`, `dct:provenance` | `dq-result.json` or SQL `dqdashboard_results` | Attaches DQD pass-rate provenance and `dqv:QualityCertificate` when `analytics_url` is set |
| `healthCategory`, `hdab`, `publisher`, `accessRights`, `dcat:distribution` | `governance.yaml` | Enforces mandatory EHDS controlled vocabularies; optional fields (`healthTheme`, `healthActivity`, `accrualPeriodicity`) are omitted unless declared |

---

## Statistical Disclosure Control (SDC) Guarantees

- **Zero patient-level queries:** SQL mode only reads `cdm_source`, `achilles_results`, `achilles_results_dist`, `concept`, and `dqdashboard_results`. Clinical patient tables (`person`, `condition_occurrence`, `measurement`, etc.) are never queried.
- **Aggregate-before-suppress order:** Stratified record counts within a clinical domain are summed *before* applying `min_cell_count` at the table and dataset output boundaries (avoiding false suppression of tables composed of many low-frequency concepts), while **still gating individual `concept_id` vocabulary resolution by `>= min_cell_count`** so rare/orphan coding systems (`< 10` cases) never leak.
- **Explicit floor & censorship auditing:** `SdcAuditTrace` distinguishes normal rounding (`rounded`), elevation to the minimum rounding step (`rounded_up_to_floor`, e.g. `15 -> 100`), small-cell suppression (`suppressed_small_cell`), suppressed tables, and upstream pre-censored Achilles cells (`count_value < 0`, such as `-5`).

---

## Quick Start

### Installation

```bash
git clone https://github.com/antomgarre/omop2healthdcat.git
cd omop2healthdcat

# Standard installation (CSV/ARES folders, SQLite, DuckDB, offline SHACL, CLI)
pip install .

# With PostgreSQL driver support
pip install ".[postgres]"
```

### 1. Run the Instant Synthetic Demo (Zero DB or Docker Needed)

```bash
omop2healthdcat demo
```

Runs the full pipeline on a bundled synthetic hospital OMOP/Achilles export and writes `profile.json`, `dataset.ttl`, `dataset.jsonld`, `audit_report.html`, and `audit_report.md` into `./omop2healthdcat_demo_out/` (`0` mandatory SHACL violations).

### 2. Explore EU Controlled Vocabularies & Initialize `governance.yaml`

```bash
# List all 12 bundled EU SKOS authority schemes offline
omop2healthdcat vocab

# Search valid EHDS Art. 51 health categories or publisher organization types
omop2healthdcat vocab healthcategories
omop2healthdcat vocab publisher-type --search hospital
omop2healthdcat vocab coding-system

# Generate a commented, schema-validated governance.yaml template (add --interactive for prompts)
omop2healthdcat init -o governance.yaml --preset es
```

For national catalogues that federate into `HealthData@EU` (such as Spain's `ENDS`), `title`, `description`, `purpose`, and `population_coverage` in `governance.yaml` accept either a single string or a language map:

```yaml
title:
  es: "Cohorte Clínica OMOP — Hospital Universitario"
  en: "OMOP Clinical Cohort — University Hospital"
description:
  es: "Historia clínica electrónica armonizada a OMOP CDM v5.4 para uso secundario EHDS."
  en: "Electronic health records harmonized to OMOP CDM v5.4 for EHDS secondary use."
```

### 3. Generate from an Achilles / ARES Export Directory (`--from-dir`)

Ideal for air-gapped governance workflows where the data engineering team exports aggregate CSV/JSON files without granting SQL access:

```bash
omop2healthdcat generate \
  --from-dir ./examples/demo_ares_export \
  --governance ./examples/governance.hospital-es.yaml \
  --dump-profile ./out/profile.json \
  --report ./out/dpo_audit.html \
  --output ./out/dataset.ttl
```

### 4. Generate from Read-Only SQL (`--db-url`)

Supports PostgreSQL (`postgresql+psycopg://...`), DuckDB (`duckdb:///path/to/cdm.duckdb`), and SQLite (`sqlite:///path/to/eunomia.sqlite`):

```bash
omop2healthdcat generate \
  --db-url "postgresql+psycopg://readonly_user:pass@db.hospital.internal:5432/omop" \
  --cdm-schema cdm \
  --results-schema results \
  --vocab-schema vocab \
  --governance ./examples/governance.hospital-es.yaml \
  --report ./out/dpo_audit.html \
  --output ./out/dataset.jsonld
```

*(If `dqdashboard_results` is present in `--results-schema`, DQD metrics are extracted automatically; otherwise pass `--dqd-json ./dq-result.json`.)*

### 5. Run via Docker (Non-Root Container)

```bash
docker build -t omop2healthdcat:0.3.0 .

mkdir -p ./demo_out
docker run --rm --user "$(id -u):$(id -g)" \
  -v "$PWD/demo_out:/work/demo_out" \
  omop2healthdcat:0.3.0 demo -o /work/demo_out
```

### 6. Validate Any `HealthDCAT-AP` RDF File Offline

```bash
omop2healthdcat validate ./out/dataset.ttl
```

Access level (`non-public`, `restricted`, or `public`) is auto-detected from `dct:accessRights`, or can be set explicitly via `--access-level`. Add `--fail-on-warnings` for strict CI gating.

---

## Python Library API

All three layers can also be invoked directly from Python (PEP 561 typed):

```python
from pathlib import Path

from omop2healthdcat.compiler import compile_healthdcat_graph, serialize_graph
from omop2healthdcat.extractors import extract_from_directory
from omop2healthdcat.models import GovernanceConfig
from omop2healthdcat.validator import validate_healthdcat_graph

gov = GovernanceConfig.from_yaml(Path("examples/governance.hospital-es.yaml"))
profile = extract_from_directory(Path("examples/demo_ares_export"), gov.sdc)

graph = compile_healthdcat_graph(profile, gov)
report = validate_healthdcat_graph(graph)
assert report.conforms_mandatory

ttl_text = serialize_graph(graph, "ttl")
```

---

## CLI Subcommands Overview

| Command | Purpose |
| :--- | :--- |
| `omop2healthdcat demo` | Run an end-to-end synthetic hospital demo producing RDF, profile JSON, and DPO reports |
| `omop2healthdcat init` | Generate a validated `governance.yaml` template (`--preset es\|eu`, `--interactive`) |
| `omop2healthdcat vocab` | Browse and search all 12 bundled EU SKOS authority schemes offline |
| `omop2healthdcat generate` | Extract OMOP/Achilles metadata (`--from-dir` or `--db-url`), compile RDF, validate SHACL, and emit DPO reports |
| `omop2healthdcat validate` | Validate any `.ttl`, `.jsonld`, or `.rdf` file 100% offline against `HealthDCAT-AP` R8 SHACL |

See [docs/SHACL_COMPATIBILITY_NOTES.md](docs/SHACL_COMPATIBILITY_NOTES.md) for technical notes on upstream Release 8 SHACL quirks and `HealthData@EU` ITB validator compatibility, and [CHANGELOG.md](CHANGELOG.md) for version history.

---

## Development, Reproducible Resources & Verification

Bundled SHACL shapes (`HealthDataEU/HealthDCAT-AP` Release 8) and OMOP CDM `v5.3.2` / `v5.4.0` schemas are compiled deterministically and tracked with SHA-256 digests in [`src/omop2healthdcat/resources/SOURCES_LOCK.json`](src/omop2healthdcat/resources/SOURCES_LOCK.json).

```bash
pip install -e ".[postgres,dev]"

# Recompile bundled EU SKOS, SHACL, and OMOP schema resources from pinned upstream commits
python scripts/compile_resources.py

# Lint, type-check, and run the test suite
ruff format --check src tests scripts
ruff check src tests scripts
mypy src tests scripts
pytest -v
```

---

## License, Citation & Attribution

Released under the **Apache License 2.0** — see [LICENSE](LICENSE), [NOTICE](NOTICE), and [CITATION.cff](CITATION.cff).

Built upon official specifications and vocabularies from:
- **European Commission — DG SANTE:** `HealthDCAT-AP` Release 8 (`CC-BY-4.0`) and EU Publications Office Named Authority Lists.
- **OHDSI Community:** `OMOP Common Data Model` (`v5.3.2` & `v5.4.0`), `Achilles`, `DataQualityDashboard`, and `ARES` (`Apache-2.0`).
