# Upstream Issue Draft for `HealthDataEU/HealthDCAT-AP`

Ready-to-submit bug report for <https://code.europa.eu/HealthDataEU/HealthDCAT-AP/-/issues> (verified against Release 8, commit `cd7841f`).

---

**Title:** `Release 8 SHACL: sh:property without sh:path on :Dataset_Shape fails strict W3C SHACL validators (e.g., pySHACL)`

## Summary

In HealthDCAT-AP Release 8, `:Dataset_Shape` defines the conditional constraint linking `healthdcatap:hasStructuredData` and `healthdcatap:hasVariables` as an unnamed `[ sh:or ( ... ) ]` blank node attached via **`sh:property`** without an `sh:path` predicate.

Under W3C SHACL §2.3 (*Property Shapes*), every shape linked via `sh:property` must have exactly one value for `sh:path`. Strict W3C SHACL engines such as `pySHACL` reject the Release 8 shapes graph with `ReportableRuntimeError` before validation can run.

## Affected Files (Release 8)

- `public/releases/release-8/html/shacl/HealthDCAT-AP_validator/config/rdf-validator/ehds/shapes/public-shapes.ttl` (lines 267–294)
- `public/releases/release-8/html/shacl/HealthDCAT-AP_validator/config/rdf-validator/ehds/shapes/restricted-shapes.ttl` (lines 261–288)
- `public/releases/release-8/html/shacl/HealthDCAT-AP_validator/config/rdf-validator/ehds/shapes/non-public-shapes.ttl` (lines 285–312)

Current Turtle snippet in `:Dataset_Shape`:

```turtle
    ], [
        sh:or (
            [
                sh:property [
                    sh:path healthdcatap:hasStructuredData ;
                    sh:hasValue true ;
                ] ;
                sh:property [
                    sh:minCount 1 ;
                    sh:path healthdcatap:hasVariables ;
                ]
            ]
            ...
        ) ;
        sh:severity sh:Violation ;
        sh:message "If healthdcatap:hasStructuredData is true, the dataset must include at least one healthdcatap:hasVariables."
    ];
```

## Expected Behavior / Suggested Fix

Attach the `[ sh:or ( ... ) ]` node constraint via **`sh:node`** (or wrap each `:Dataset_Shape` disjunctive constraint in a named `sh:NodeShape` referenced with `sh:node`) instead of `sh:property`:

```turtle
:Dataset_Shape
    sh:node [
        sh:or (
            ...
        ) ;
        sh:severity sh:Violation ;
        sh:message "If healthdcatap:hasStructuredData is true, the dataset must include at least one healthdcatap:hasVariables." ;
    ] ;
```

This preserves identical conditional semantics across both Apache Jena / ITB validators and W3C-strict engines like `pySHACL`.

---

## Secondary UX Note: `dct:spatial` Country Concepts and `:Location_Shape` Warnings

In the bundled DCAT-AP files (`catalogue/range.ttl`, lines 91–94 and 225–228), `dct:spatial` requires `sh:class dct:Location` (`sh:severity sh:Violation`). However, the official European Publications Office NAL in `catalogue/countries.rdf` only types country URIs (`http://publications.europa.eu/resource/authority/country/*`) as `skos:Concept` and does not include `dcat:bbox` or `dcat:centroid` geometry triples.

When a data holder includes `rdf:type dct:Location` on an official EU country URI (e.g. `country/ESP`) to satisfy `range.ttl`, `catalogue/shapes_recommended.ttl` (`:Location_Shape`, lines 321–333) emits two `sh:Warning` notices (`dcat:bbox` and `dcat:centroid`) targeting the EU authority URI itself, which data holders cannot resolve without minting non-authoritative triples on EU Publications Office IRIs. Exempting authority URIs or documenting this in validator guidance would avoid confusion for hospital DPOs.
