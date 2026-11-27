# HealthDCAT-AP Release 8 SHACL Compatibility Notes

Technical notes on upstream quirks in the official European Commission DG SANTE **HealthDCAT-AP Release 8** (`cd7841f`) SHACL shapes and `HealthData@EU` Interoperability Test Bed (ITB) validator, and how `omop2healthdcat` handles them cleanly while staying 100% compliant.

---

## 1. Unpathed `sh:property [ sh:or (...) ]` on `:Dataset_Shape`

- **Upstream specification files:** `shapes/public-shapes.ttl` (line 267), `shapes/restricted-shapes.ttl` (line 261), and `shapes/non-public-shapes.ttl` (line 285).
- **Root cause:** `:Dataset_Shape` attaches an unnamed `[ sh:or ( ... ) ]` conditional constraint (`healthdcatap:hasStructuredData` / `healthdcatap:hasVariables`) using `sh:property` without an `sh:path` predicate. Apache Jena accepts this construct, whereas W3C-strict SHACL §2.3 engines such as `pySHACL` raise `ReportableRuntimeError` before validation starts.
- **Upstream status:** Reported in [HealthDataEU/HealthDCAT-AP#43](https://code.europa.eu/healthdataeu/healthdcat-ap/-/issues/43) (closed `2026-11-13` for Release 9).
- **How `omop2healthdcat` handles it:** `_load_shacl_graph()` in [`src/omop2healthdcat/validator/shacl.py`](../src/omop2healthdcat/validator/shacl.py#L77-L92) promotes any `(s, sh:property, o)` blank node lacking `sh:path` to a sibling `sh:NodeShape` inheriting `s`'s `sh:targetClass`, preserving DG SANTE's exact `sh:message` as a single clean violation without emitting a duplicate `sh:node` wrapper error.

---

## 2. `dcat:Catalog rdfs:subClassOf dcat:Dataset` Inheritance (`w3c/dx-dcat#136`)

- **Root cause:** The `HealthData@EU` ITB validator imports W3C `dcat2.ttl` (line 178), which declares `dcat:Catalog rdfs:subClassOf dcat:Dataset`. Because SHACL evaluates `sh:targetClass dcat:Dataset` shapes over subclasses under RDFS inference, submitting a `dcat:Catalog` resource to the official Release 8 validator causes mandatory dataset rules (`healthdcatap:hdab`, `healthdcatap:healthCategory`, `dcat:distribution`, etc.) to fail on the catalog node itself.
- **Upstream status:** Tracked at [w3c/dx-dcat#136](https://github.com/w3c/dx-dcat/issues/136); the HealthDCAT-AP team confirmed a temporary workaround will ship in **HealthDCAT-AP Release 9** (see [MinimumViableHealthDataspacev2#884](https://github.com/ma3u/MinimumViableHealthDataspacev2/issues/884)).
- **How `omop2healthdcat` handles it:**
  - `compile_healthdcat_graph()` defaults to standalone `dcat:Dataset` output (`include_catalog=False`), verified `SUCCESS` (`0` errors) against both offline `pySHACL` and the live `HealthData@EU` ITB validator API.
  - `validate_healthdcat_graph()` runs `pySHACL` with `inference="none"` ([`src/omop2healthdcat/validator/shacl.py`](../src/omop2healthdcat/validator/shacl.py#L158-L163)) and excludes child `sh:detail` nodes under `sh:Warning` parent shapes such as `Catalog_ShapeCV` -> `:CorporateBodyRestriction` ([`src/omop2healthdcat/validator/shacl.py`](../src/omop2healthdcat/validator/shacl.py#L123-L130)).

---

## 3. Air-Gapped EU SKOS Concept Resolution (`eu_skos_index.json.gz`)

- **Root cause:** Loading all 19 raw EU Named Authority List (NAL) and DG SANTE RDF files totals ~478k triples, causing naive in-memory `pySHACL` runs to exceed 15 minutes.
- **How `omop2healthdcat` handles it:** `_augment_with_referenced_skos()` in [`src/omop2healthdcat/validator/shacl.py`](../src/omop2healthdcat/validator/shacl.py#L93-L115) enriches the working validation graph only with `rdf:type`, `skos:inScheme`, and `skos:prefLabel` triples for the EU SKOS IRIs actually referenced in the dataset, completing full Release 8 offline validation in ~0.2 seconds.

---

## 4. Upstream EU `country/*` `:Location_Shape` Warnings

- **Root cause:** DCAT-AP `catalogue/range.ttl` (lines 91–94 and 225–228) requires `dct:spatial` values to carry `sh:class dct:Location`, whereas EU Publications Office `country/*` concepts do not publish `dcat:bbox` / `dcat:centroid` triples. Consequently, `:Location_Shape` in `catalogue/shapes_recommended.ttl` (lines 321–333) emits two `sh:Warning` notices (`dcat:bbox` and `dcat:centroid`) targeting the EU authority IRI itself (e.g., `country/ESP`).
- **How `omop2healthdcat` handles it:** `_partition_warnings()` in [`src/omop2healthdcat/report.py`](../src/omop2healthdcat/report.py#L46-L57) separates upstream EU authority notes from actionable dataset-level recommendations in both HTML and Markdown DPO audit reports so hospital DPOs know not to alter official EU IRIs.
