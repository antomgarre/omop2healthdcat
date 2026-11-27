# `omop2healthdcat`

**Generate and validate EHDS `HealthDCAT-AP` Release 8 metadata automatically from OHDSI OMOP CDM (`v5.3` & `v5.4`), Achilles, Data Quality Dashboard (DQD), and ARES — with built-in Statistical Disclosure Control (SDC), DPO sign-off audit reports, and sub-second air-gapped SHACL validation.**

> Built for the **European Health Data Space (EHDS) Regulation (EU) 2025/327**, **HealthData@EU**, and national nodes such as **ENDS** (Spain) or **Health-RI**, bridging the OHDSI/OMOP clinical research ecosystem (`DARWIN EU`, `EHDEN`) with European metadata catalogues.

---

## Core Design Principles

- **Zero Hallucinated Metadata:** Only emits quantitative or semantic claims backed directly by OMOP/Achilles aggregates or explicitly declared in `governance.yaml`. Optional `HealthDCAT-AP` descriptors are never guessed.
- **Privacy-by-Design (SDC):** Aggregates domain records prior to output-level small-cell suppression (`min_cell_count`), gates concept/vocabulary inference per cell (`>= min_cell_count`), rounds counts (`person_rounding`, `record_rounding` with explicit `rounded_up_to_floor` audit status), computes pure single-distribution `p10`/`p90` typical age bounds (`entry` via `103`/`101` or `observed_person_years` via `116`), and generalizes temporal bounds to month or year.
- **Air-Gapped Sub-Second SHACL Validation:** Bundles official `HealthDCAT-AP` Release 8 SHACL shapes (`NON_PUBLIC`, `RESTRICTED`, `PUBLIC`) and a deterministic index of **15,447 EU SKOS concepts** (`SOURCES_LOCK.json` verified) for ~0.2 s offline validation inside hospital firewalls.

---

## Architecture in 3 Decoupled Layers

1. **Layer 1 — Read-Only OMOP / Achilles / ARES Extractor + SDC Filter:**
   - **SQL mode (`--db-url`):** Enforces session-level read-only access (`postgresql_readonly=True`, SQLite `?mode=ro`, DuckDB `read_only=True`), strict SQL identifier validation, and ANSI-portable queries across multi-schema deployments (`--cdm-schema`, `--results-schema`, `--vocab-schema`).
   - **Directory mode (`--from-dir`):** Reads `achilles_results.csv`, `achilles_results_dist.csv`, `dq-result.json`, or native `OHDSI ARES` JSON/CSV folders with zero clinical database connectivity.
   - Discovers both standardized OMOP vocabularies (`SNOMED`, `LOINC`, `RxNorm`, `ATC`, `UCUM`) and local hospital source coding systems (`*_source_concept_id` analyses `*25`, e.g. `ICD10ES`, `ICD10GM`, `CIM10`, `OPS`, `CCAM`, `ICD10PCS`).
2. **Layer 2 — `HealthDCAT-AP` Release 8 Compiler + Offline SHACL Validator + DPO Report:**
   - Compiles `DatasetProfile` + `governance.yaml` into `Turtle`, `JSON-LD`, or `RDF/XML`, supporting **multilingual `@es` / `@en` / EU literals** on `title`, `description`, `purpose`, and `population_coverage`.
   - Emits `csvw:TableGroup` / `csvw:Table` / `csvw:Column` dictionaries matching **`OMOP CDM v5.3` and `v5.4`** strictly for non-suppressed populated tables.
   - Generates self-contained **DPO / Ethics Committee audit reports** (`--report dpo_audit.html` or `.md`).
3. **Layer 3 — Standard Catalogue & Dataspace Outputs:**
   - Produces clean `.ttl` / `.jsonld` / `.rdf` artifacts ready for `HealthData@EU`, `Piveau`, `FAIR Data Point`, or Eclipse EDC dataspace connectors.

---

## Quick Start

### Installation

```bash
pip install -e ".[dev]"
# Optional: enable PostgreSQL read-only SQL extraction
pip install -e ".[postgres,dev]"
```

### 1. Run the Instant Synthetic Demo (Zero DB or Docker needed)

```bash
omop2healthdcat demo
```

Runs the end-to-end pipeline on a synthetic hospital OMOP/Achilles export in `omop2healthdcat_demo_out/` (`profile.json`, `dataset.ttl`, `dataset.jsonld`, `audit_report.html`, `audit_report.md`) with `0` mandatory SHACL violations.

### 2. Explore EU Controlled Vocabularies & Generate `governance.yaml`

```bash
# List all 12 bundled EU SKOS authority lists offline
omop2healthdcat vocab

# Search valid publisher types or EHDS Art. 51 health categories
omop2healthdcat vocab healthcategories
omop2healthdcat vocab publisher-type --search hospital

# Create a validated governance.yaml template (add --interactive for guided prompts)
omop2healthdcat init -o governance.yaml --preset es
```

### 3. Generate from an Achilles / ARES Export Folder (`--from-dir`)

```bash
omop2healthdcat generate \
  --from-dir ./examples/demo_ares_export \
  --governance ./examples/governance.hospital-es.yaml \
  --dump-profile ./out/profile.json \
  --report ./out/dpo_audit.html \
  --output ./out/dataset.ttl
```

### 4. Generate from Read-Only SQL (`--db-url`)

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

### 5. Run via Docker (e.g. alongside OHDSI Broadsea)

```bash
docker build -t omop2healthdcat:0.3.0 .
docker run --rm -v "$PWD:/work" omop2healthdcat:0.3.0 demo -o /work/demo_out
```

### 6. Validate Any Existing `HealthDCAT-AP` RDF File Offline

```bash
omop2healthdcat validate ./out/dataset.ttl
```

See [docs/SHACL_COMPATIBILITY_NOTES.md](docs/SHACL_COMPATIBILITY_NOTES.md) for technical notes on Release 8 SHACL and EU ITB validator compatibility, and [CHANGELOG.md](CHANGELOG.md) for release history.

---

## Development & Verification

```bash
ruff format --check src tests scripts
ruff check src tests scripts
mypy src tests scripts
pytest -v
```

---

## License & Attribution

Released under the **Apache License 2.0** (see [LICENSE](LICENSE), [NOTICE](NOTICE), and [CITATION.cff](CITATION.cff)).
Built upon official schemas from European Commission DG SANTE (`HealthDCAT-AP` Release 8, `CC-BY-4.0`) and OHDSI (`CommonDataModel` v5.3.2 & v5.4.0, `Achilles`, `Apache-2.0`).
