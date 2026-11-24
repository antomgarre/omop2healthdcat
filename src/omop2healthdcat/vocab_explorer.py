"""Offline EU HealthDCAT-AP SKOS controlled-vocabulary lookup and search."""

from __future__ import annotations

from .validator.shacl import _load_eu_skos_index

SCHEME_URIS: dict[str, tuple[str, str]] = {
    "healthcategories": (
        "https://hdeu-dcat.data.health.europa.eu/resource/authority/healthcategories",
        "EHDS Art. 51 secondary-use health categories (EHRS, HRAD, MRMR...)",
    ),
    "publisher-type": (
        "https://hdeu-dcat.data.health.europa.eu/resource/authority/publisher-type",
        "EHDS publisher / custodian / HDAB organization types",
    ),
    "health-theme": (
        "https://hdeu-dcat.data.health.europa.eu/resource/authority/health-theme",
        "Disease & health domain themes (CANCER_DISEASE, HEALTH_SYSTEMS...)",
    ),
    "coding-system": (
        "https://hdeu-dcat.data.health.europa.eu/resource/authority/coding-system",
        "Clinical terminologies (SNOMED-CT, LOINC, RXNORM, ICD-10, OHDSI-VOCAB...)",
    ),
    "standard": (
        "https://hdeu-dcat.data.health.europa.eu/resource/authority/standard",
        "Health data & metadata standards (OMOP-CDM, FHIR, BEACON, MIABIS...)",
    ),
    "health-activity": (
        "https://hdeu-dcat.data.health.europa.eu/resource/authority/health-activity",
        "Data generation activities (HOSPITAL_RECORDS, CLINICAL_TRIAL...)",
    ),
    "access-right": (
        "http://publications.europa.eu/resource/authority/access-right",
        "EU access rights (NON_PUBLIC, RESTRICTED, PUBLIC)",
    ),
    "frequency": (
        "http://publications.europa.eu/resource/authority/frequency",
        "Accrual periodicity / update frequencies (MONTHLY, WEEKLY, ANNUAL...)",
    ),
    "dataset-type": (
        "http://publications.europa.eu/resource/authority/dataset-type",
        "EU dataset types (STATISTICAL, SYNTHETIC_DATA...)",
    ),
    "file-type": (
        "http://publications.europa.eu/resource/authority/file-type",
        "EU distribution formats (SQL, JSON, PARQUET, CSV, HTML...)",
    ),
    "country": (
        "http://publications.europa.eu/resource/authority/country",
        "EU Publications Office country authority list (ESP, DEU, FRA...)",
    ),
    "language": (
        "http://publications.europa.eu/resource/authority/language",
        "EU Publications Office language authority list (SPA, ENG, DEU...)",
    ),
}

_URI_TO_SHORT_SCHEME = {uri: short for short, (uri, _) in SCHEME_URIS.items()}


def list_schemes() -> list[dict[str, object]]:
    """Return metadata and concept counts for all 12 supported EU SKOS schemes."""
    idx = _load_eu_skos_index()
    counts: dict[str, int] = {short: 0 for short in SCHEME_URIS}
    for meta in idx.values():
        for sch in meta.get("schemes", []):  # type: ignore[union-attr]
            short = _URI_TO_SHORT_SCHEME.get(str(sch))
            if short:
                counts[short] += 1

    return [
        {
            "scheme": short,
            "count": counts[short],
            "uri": uri,
            "description": desc,
        }
        for short, (uri, desc) in SCHEME_URIS.items()
    ]


def search_concepts(
    scheme: str | None = None,
    query: str | None = None,
    limit: int = 30,
) -> list[dict[str, str]]:
    """Search bundled EU SKOS concepts by scheme short name and/or substring query."""
    if scheme is not None and scheme not in SCHEME_URIS:
        valid = ", ".join(sorted(SCHEME_URIS))
        raise ValueError(f"Unknown scheme '{scheme}'. Choose one of: {valid}")

    target_scheme_uri = SCHEME_URIS[scheme][0] if scheme else None
    q_norm = query.strip().lower() if query else None
    idx = _load_eu_skos_index()

    matches: list[dict[str, str]] = []
    for uri, meta in idx.items():
        schemes = [str(s) for s in meta.get("schemes", [])]  # type: ignore[union-attr]
        if target_scheme_uri is not None:
            if target_scheme_uri not in schemes:
                continue
            matched_scheme = scheme or ""
        else:
            matched_short = next(
                (_URI_TO_SHORT_SCHEME[s] for s in schemes if s in _URI_TO_SHORT_SCHEME),
                None,
            )
            if matched_short is None:
                continue
            matched_scheme = matched_short

        label = str(meta.get("label") or "")
        code = uri.rsplit("/", 1)[-1]
        if q_norm and (
            q_norm not in code.lower() and q_norm not in label.lower() and q_norm not in uri.lower()
        ):
            continue

        matches.append(
            {
                "scheme": matched_scheme,
                "code": code,
                "label": label,
                "uri": uri,
            }
        )

    matches.sort(key=lambda item: (item["scheme"], item["code"]))
    return matches[:limit]
