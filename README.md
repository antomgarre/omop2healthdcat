# `omop2healthdcat`

**Generate and validate EHDS `HealthDCAT-AP` Release 8 metadata automatically from OHDSI OMOP CDM (`v5.3` & `v5.4`), Achilles, Data Quality Dashboard (DQD), and ARES — with built-in Statistical Disclosure Control (SDC), DPO sign-off audit reports, and sub-second air-gapped SHACL validation.**

> Built for the **European Health Data Space (EHDS) Regulation (EU) 2025/327**, **HealthData@EU**, and national nodes such as **ENDS** (Spain) or **Health-RI**, bridging the OHDSI/OMOP clinical research ecosystem (`DARWIN EU`, `EHDEN`) with European metadata catalogues.

---

## Why `omop2healthdcat`?

Under the EHDS secondary-use framework (and Commission Implementing Regulation for `HealthDCAT-AP`), health data holders must publish machine-readable `HealthDCAT-AP` RDF metadata (`Turtle` / `JSON-LD`) describing their clinical datasets, variables (`csvw:TableGroup`), coding systems, population scales, and quality indicators.

Hospitals running **OMOP CDM (`v5.3` / `v5.4`)** and **OHDSI Achilles / DQD / ARES** already compute nearly all quantitative and structural metadata needed — yet teams still transcribe it manually into portals, struggle with strict European SHACL rules, and lack privacy audit trails for their Data Protection Officer (DPO).

`omop2healthdcat` automates that bridge safely through **3 decoupled layers**:

1. **Layer 1 — OMOP / Achilles / ARES Extractor + Privacy Filter (SDC):**
   - **Dual input mode:** Read-only SQL (`PostgreSQL`, `DuckDB`, `SQLite`, including automatic detection of `dqdashboard_results` tables) **or** static export folders (`achilles_results.csv`, `achilles_results_dist.csv`, `dq-result.json`, or native `OHDSI ARES` JSON/CSV exports) with zero direct clinical database access.
   - **Privacy-by-design (SDC):** Automatically suppresses small cells (`count < min_cell_count` or negative Achilles counts), rounds counts (`person_rounding`, `record_rounding`), computes safe `p10`/`p90` age bounds (including longitudinal follow-up estimation for birth cohorts such as Synthea/Eunomia), and truncates observation boundaries to month/year.
   - Emits a clean, non-disclosive `DatasetProfile` JSON with an explicit `SdcAuditTrace`.
2. **Layer 2 — Semantic Compiler (`HealthDCAT-AP Release 8`) + Air-Gapped SHACL Validator + DPO Report:**
   - Compiles `DatasetProfile` + a lightweight `governance.yaml` into `Turtle`, `JSON-LD`, or `RDF/XML`.
   - Automatically generates `csvw:TableGroup` / `csvw:Table` / `csvw:Column` variable dictionaries matching **both `OMOP CDM v5.3` and `v5.4`** strictly for populated tables.
   - Maps OMOP `vocabulary_id`s observed in Achilles (`SNOMED`, `LOINC`, `RxNorm`, `ATC`, `ICD10CM`, `UCUM`, `Orphanet`, etc.) to official EU `hdeu-dcat.data.health.europa.eu` Authority URIs.
   - Bundles the official `HealthDCAT-AP` Release 8 SHACL shapes (`NON_PUBLIC`, `RESTRICTED`, `PUBLIC`) and a compressed index of **15,447 EU SKOS concepts** for **~0.2 s 100% offline validation**.
   - Generates self-contained **DPO / Ethics sign-off audit reports** (`--report audit_report.html` or `.md`).
3. **Layer 3 — Standard Outputs & Modular Ecosystem Integration:**
   - Outputs standard `.ttl` / `.jsonld` / `.rdf` artifacts ready for `Piveau`, `FAIR Data Point`, `HealthData@EU`, or downstream dataspace connector tools (such as Eclipse EDC).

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

This runs the full pipeline against a synthetic Spanish hospital OMOP/Achilles export in `omop2healthdcat_demo_out/`, producing `profile.json`, `dataset.ttl`, `dataset.jsonld`, `audit_report.html`, and `audit_report.md` with offline Release 8 SHACL verification (`0` violations).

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

Supports PostgreSQL (`postgresql+psycopg://...`), DuckDB (`duckdb:///path/to/omop.duckdb`), or SQLite (`sqlite:///path/to/eunomia.sqlite`):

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

*(If `dqdashboard_results` exists in `--results-schema`, DQD pass-rate metrics are extracted automatically; otherwise pass `--dqd-json ./dq-result.json`.)*

### 5. Validate Any Existing `HealthDCAT-AP` RDF File Offline

```bash
omop2healthdcat validate ./out/dataset.ttl
```

Access level (`non-public`, `restricted`, or `public`) is auto-detected from `dct:accessRights`, or can be forced via `--access-level`.

See [docs/SHACL_COMPATIBILITY_NOTES.md](docs/SHACL_COMPATIBILITY_NOTES.md) for technical notes on Release 8 SHACL and EU ITB validator compatibility.

---

## Development & Tests

```bash
ruff check src tests scripts
pytest -v
```

---

## License & Attribution

Released under the **Apache License 2.0** (see [LICENSE](LICENSE) and [NOTICE](NOTICE)).
Built upon official schemas from European Commission DG SANTE (`HealthDCAT-AP` Release 8, `CC-BY-4.0`) and OHDSI (`CommonDataModel` v5.3.2 & v5.4.0, `Achilles`, `Apache-2.0`).
