# `omop2healthdcat`

**Generate and validate EHDS `HealthDCAT-AP` Release 8 metadata automatically from OHDSI OMOP CDM v5.4, Achilles, Data Quality Dashboard (DQD), and ARES — with built-in Statistical Disclosure Control (SDC) and sub-second air-gapped SHACL validation.**

> Built for the **European Health Data Space (EHDS) Regulation (EU) 2025/327**, **HealthData@EU**, and national nodes such as **ENDS** (Spain) or **Health-RI**, bridging the OHDSI/OMOP clinical research ecosystem (`DARWIN EU`, `EHDEN`) with European metadata catalogues.

---

## Why `omop2healthdcat`?

Under the EHDS secondary-use framework (and Commission Implementing Regulation for `HealthDCAT-AP`), health data holders must publish machine-readable `HealthDCAT-AP` RDF metadata (`Turtle` / `JSON-LD`) describing their clinical datasets, variables (`csvw:TableGroup`), coding systems, population scales, and quality indicators.

Hospitals running **OMOP CDM v5.4** and **OHDSI Achilles / DQD / ARES** already compute nearly all quantitative and structural metadata needed — yet teams still transcribe it manually into portals and struggle with strict European SHACL rules.

`omop2healthdcat` automates that bridge safely through **3 decoupled layers**:

1. **Layer 1 — OMOP / Achilles / ARES Extractor + Privacy Filter (SDC):**
   - **Dual input mode:** Read-only SQL (`PostgreSQL`, `DuckDB`, `SQLite`) **or** static export folders (`achilles_results.csv`, `achilles_results_dist.csv`, `dq-result.json`, or native `OHDSI ARES` JSON/CSV exports) with zero direct clinical database access.
   - **Privacy-by-design (SDC):** Automatically suppresses small cells (`count < min_cell_count` or negative Achilles counts), rounds counts (`person_rounding`, `record_rounding`), uses `p10`/`p90` age percentiles instead of extreme min/max ages, and truncates observation boundaries to month/year.
   - Emits a clean, schema-agnostic `DatasetProfile` JSON intermediate representation.
2. **Layer 2 — Semantic Compiler (`HealthDCAT-AP Release 8`) + Air-Gapped SHACL Validator:**
   - Compiles `DatasetProfile` + a lightweight `governance.yaml` (HDAB, publisher, contact point, EHDS legal basis, access rights) into `Turtle`, `JSON-LD`, or `RDF/XML`.
   - Automatically generates the full `csvw:TableGroup` / `csvw:Table` / `csvw:Column` variable dictionary from the official `OMOP_CDMv5.4_Field_Level` specification strictly for populated tables.
   - Maps OMOP `vocabulary_id`s observed in Achilles (`SNOMED`, `LOINC`, `RxNorm`, `ATC`, `ICD10CM`, `UCUM`, `Orphanet`, etc.) to official EU `hdeu-dcat.data.health.europa.eu` Authority URIs.
   - Bundles the official `HealthDCAT-AP` Release 8 SHACL shapes (`NON_PUBLIC`, `RESTRICTED`, `PUBLIC`) and a compressed index of **15,447 EU SKOS concepts** for **~0.15 s 100% offline validation**.
3. **Layer 3 — Standard Outputs & Modular Ecosystem Publishers:**
   - Outputs standard `.ttl` / `.jsonld` / `.rdf` artifacts ready for `Piveau`, `FAIR Data Point`, or `HealthData@EU`.
   - *(Roadmap `v0.2.0`)* Optional decoupled publisher plugins for **Eclipse Dataspace Components (EDC)** Asset/Contract registration and `FAIR Data Point`.

---

## Quick Start

### Installation

```bash
pip install -e ".[dev]"
```

### 1. Run the Instant Synthetic Demo (Zero DB or Docker needed)

```bash
omop2healthdcat demo
```

This runs the full pipeline against a synthetic Spanish hospital OMOP/Achilles export in `omop2healthdcat_demo_out/`, demonstrating small-cell suppression (`device_exposure` suppressed at `count=4` and `-5`), count rounding, `p10/p90` age bounds (`19 - 84`), automatic `csvw:TableGroup` generation, and offline Release 8 SHACL verification (`0` violations).

### 2. Generate from an Achilles / ARES Export Folder (`--from-dir`)

```bash
omop2healthdcat generate \
  --from-dir ./examples/demo_ares_export \
  --governance ./examples/governance.hospital-es.yaml \
  --dump-profile ./out/profile.json \
  --output ./out/dataset.ttl
```

### 3. Generate from Read-Only SQL (`--db-url`)

Supports PostgreSQL (`postgresql+psycopg://...`), DuckDB (`duckdb:///path/to/omop.duckdb`), or SQLite (`sqlite:///path/to/eunomia.sqlite`):

```bash
omop2healthdcat generate \
  --db-url "postgresql://readonly_user:pass@db.hospital.internal:5432/omop" \
  --cdm-schema cdm \
  --results-schema results \
  --vocab-schema vocab \
  --dqd-json ./dq-result.json \
  --governance ./examples/governance.hospital-es.yaml \
  --output ./out/dataset.jsonld
```

### 4. Validate Any Existing `HealthDCAT-AP` RDF File Offline

```bash
omop2healthdcat validate ./out/dataset.ttl
```

Access level (`non-public`, `restricted`, or `public`) is auto-detected from `dct:accessRights`, or can be forced via `--access-level`.

---

## Development & Tests

```bash
ruff check src tests scripts
pytest -v
```

---

## License & Attribution

Released under the **Apache License 2.0** (see [LICENSE](LICENSE) and [NOTICE](NOTICE)).
Built upon official schemas from European Commission DG SANTE (`HealthDCAT-AP` Release 8, `CC-BY-4.0`) and OHDSI (`CommonDataModel` v5.4.0 & `Achilles`, `Apache-2.0`).
