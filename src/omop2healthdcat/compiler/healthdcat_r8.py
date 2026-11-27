"""RDF compiler producing HealthDCAT-AP Release 8 compliant Turtle/JSON-LD/RDF-XML."""

from __future__ import annotations

import re
from typing import Literal

from rdflib import BNode, Graph, Namespace, URIRef
from rdflib import Literal as RdfLiteral
from rdflib.namespace import DCAT, DCTERMS, FOAF, PROV, RDF, RDFS, SKOS, XSD

from ..extractors._common import apply_governance_to_profile
from ..models import (
    AgentConfig,
    DatasetProfile,
    GovernanceConfig,
    LocalizedText,
    resolve_primary_text,
)
from .csvw import add_omop_csvw_variables

ADMS = Namespace("http://www.w3.org/ns/adms#")
CSVW = Namespace("http://www.w3.org/ns/csvw#")
CV = Namespace("http://data.europa.eu/m8g/")
DCATAP = Namespace("http://data.europa.eu/r5r/")
DPV = Namespace("https://w3id.org/dpv#")
DQV = Namespace("http://www.w3.org/ns/dqv#")
ELI = Namespace("http://data.europa.eu/eli/ontology#")
GEODCATAP = Namespace("http://data.europa.eu/930/")
HEALTHDCATAP = Namespace("http://healthdataportal.eu/ns/health#")
OA = Namespace("http://www.w3.org/ns/oa#")
VCARD = Namespace("http://www.w3.org/2006/vcard/ns#")

EU_AUTH_BASE = "http://publications.europa.eu/resource/authority"
HDEU_AUTH_BASE = "https://hdeu-dcat.data.health.europa.eu/resource/authority"
OMOP_STANDARD_URI = URIRef(f"{HDEU_AUTH_BASE}/standard/OMOP-CDM")
HEAL_THEME_URI = URIRef(f"{EU_AUTH_BASE}/data-theme/HEAL")
ADMS_PUB_BASE = "http://purl.org/adms/publishertype"
ADMS_LIC_BASE = "http://purl.org/adms/licencetype"


def _add_license(graph: Graph, dist_uri: URIRef, lic_str: str) -> None:
    """Attach dct:license with an explicit ADMS LicenceType to avoid SHACL warnings."""
    lic_uri = URIRef(lic_str)
    graph.add((dist_uri, DCTERMS.license, lic_uri))
    graph.add((lic_uri, RDF.type, DCTERMS.LicenseDocument))
    upper = lic_str.upper()
    if "CC_BY" in upper or "CC-BY" in upper:
        lic_type = URIRef(f"{ADMS_LIC_BASE}/Attribution")
    elif "CC0" in upper or "PUBLICDOMAIN" in upper:
        lic_type = URIRef(f"{ADMS_LIC_BASE}/PublicDomain")
    else:
        lic_type = URIRef(f"{ADMS_LIC_BASE}/OtherRestrictiveClauses")
    graph.add((lic_uri, DCTERMS.type, lic_type))


def _resolve_uri(value: str, base_prefix: str) -> URIRef:
    val = value.strip()
    if val.startswith(("http://", "https://", "urn:")):
        return URIRef(val)
    return URIRef(f"{base_prefix.rstrip('/')}/{val.lstrip('/')}")


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip().lower()).strip("-")
    return slug or "dataset"


def _add_localized_literals(
    graph: Graph,
    subj: URIRef | BNode,
    pred: URIRef,
    value: LocalizedText,
    default_lang: str,
) -> None:
    """Emit either a single `@default_lang` literal or one `rdf:langString` per language tag."""
    if isinstance(value, str):
        graph.add((subj, pred, RdfLiteral(value, lang=default_lang)))
        return
    for lang_tag, text_val in value.items():
        graph.add((subj, pred, RdfLiteral(text_val, lang=lang_tag.strip())))


def _add_health_agent(graph: Graph, node_uri: URIRef, agent: AgentConfig, lang: str) -> None:
    """Emit a foaf:Agent conforming to HealthAgent_Shape / HealthPublisherAgent_Shape."""
    graph.add((node_uri, RDF.type, FOAF.Agent))
    graph.add((node_uri, FOAF.name, RdfLiteral(agent.name, lang=lang)))
    if agent.publisher_type and agent.publisher_type.strip():
        pub_type_uri = _resolve_uri(agent.publisher_type, f"{HDEU_AUTH_BASE}/publisher-type")
        graph.add((node_uri, DCTERMS.type, pub_type_uri))
    if agent.description:
        graph.add((node_uri, DCTERMS.description, RdfLiteral(agent.description, lang=lang)))

    cp_uri = URIRef(f"{node_uri}/contact-point")
    graph.add((node_uri, CV.contactPoint, cp_uri))
    graph.add((cp_uri, RDF.type, CV.ContactPoint))
    if agent.email:
        # HealthDCAT-AP ContactPoint_Shape requires cv:email as a Literal (NOT mailto IRI)
        clean_email = agent.email.removeprefix("mailto:")
        graph.add((cp_uri, CV.email, RdfLiteral(clean_email)))
    if agent.contact_page:
        graph.add((cp_uri, CV.contactPage, URIRef(agent.contact_page)))


def compile_healthdcat_graph(
    profile: DatasetProfile,
    gov: GovernanceConfig,
    *,
    include_catalog: bool = False,
) -> Graph:
    """Compile a Layer-1 DatasetProfile + GovernanceConfig into HealthDCAT-AP Release 8 RDF."""
    profile = apply_governance_to_profile(profile, gov)
    g = Graph()
    base = gov.dataset_uri_base.rstrip("/")
    slug = _slugify(profile.cdm_source_abbreviation or profile.cdm_source_name)
    dataset_base = f"{base}/{slug}"
    dataset_uri = URIRef(dataset_base)

    # Bind crisp readable prefixes
    for prefix, ns in (
        ("adms", ADMS),
        ("csvw", CSVW),
        ("cv", CV),
        ("dcat", DCAT),
        ("dcatap", DCATAP),
        ("dct", DCTERMS),
        ("dpv", DPV),
        ("dqv", DQV),
        ("eli", ELI),
        ("foaf", FOAF),
        ("geodcatap", GEODCATAP),
        ("healthdcatap", HEALTHDCATAP),
        ("oa", OA),
        ("prov", PROV),
        ("rdfs", RDFS),
        ("skos", SKOS),
        ("vcard", VCARD),
        ("xsd", XSD),
        ("omop", Namespace(f"{dataset_base}/")),
    ):
        g.bind(prefix, ns)

    lang = gov.default_lang

    # Optional dcat:Catalog wrapper with a dedicated foaf:Agent (avoids ADMS vs EHDS clash)
    if include_catalog:
        catalog_uri = URIRef(f"{base}/catalog")
        cat_pub_uri = URIRef(f"{base}/catalog-publisher")
        g.add((catalog_uri, RDF.type, DCAT.Catalog))
        g.add(
            (
                catalog_uri,
                DCTERMS.title,
                RdfLiteral(f"{gov.publisher.name} — OMOP Health Catalogue", lang=lang),
            )
        )
        g.add(
            (
                catalog_uri,
                DCTERMS.description,
                RdfLiteral(
                    "HealthDCAT-AP Release 8 catalogue automatically generated from OMOP CDM.",
                    lang=lang,
                ),
            )
        )
        g.add((catalog_uri, DCTERMS.publisher, cat_pub_uri))
        g.add((cat_pub_uri, RDF.type, FOAF.Agent))
        g.add((cat_pub_uri, FOAF.name, RdfLiteral(gov.publisher.name, lang=lang)))
        if gov.catalog_publisher_type:
            g.add(
                (
                    cat_pub_uri,
                    DCTERMS.type,
                    _resolve_uri(gov.catalog_publisher_type, ADMS_PUB_BASE),
                )
            )
        g.add((catalog_uri, DCAT.themeTaxonomy, URIRef(f"{EU_AUTH_BASE}/data-theme")))
        for leg in gov.applicable_legislation:
            leg_uri = URIRef(leg)
            g.add((catalog_uri, DCATAP.applicableLegislation, leg_uri))
            g.add((leg_uri, RDF.type, ELI.LegalResource))
        for lg in gov.languages:
            lg_uri = _resolve_uri(lg, f"{EU_AUTH_BASE}/language")
            g.add((catalog_uri, DCTERMS.language, lg_uri))
            g.add((lg_uri, RDF.type, DCTERMS.LinguisticSystem))
        for sp in gov.spatial:
            sp_uri = _resolve_uri(sp, f"{EU_AUTH_BASE}/country")
            g.add((catalog_uri, DCTERMS.spatial, sp_uri))
            g.add((sp_uri, RDF.type, DCTERMS.Location))
        g.add((catalog_uri, DCAT.dataset, dataset_uri))

    # Core dcat:Dataset
    g.add((dataset_uri, RDF.type, DCAT.Dataset))
    if gov.title is not None:
        _add_localized_literals(g, dataset_uri, DCTERMS.title, gov.title, lang)
    else:
        g.add((dataset_uri, DCTERMS.title, RdfLiteral(profile.cdm_source_name, lang=lang)))

    if gov.description is not None:
        _add_localized_literals(g, dataset_uri, DCTERMS.description, gov.description, lang)
    else:
        description = profile.source_description or (
            f"Observational clinical dataset standardized to OHDSI OMOP CDM v{profile.cdm_version}"
            + (f" ({profile.vocabulary_version})" if profile.vocabulary_version else "")
            + "."
        )
        g.add((dataset_uri, DCTERMS.description, RdfLiteral(description, lang=lang)))

    release_tag = (
        gov.dataset_version
        or (profile.cdm_release_date.isoformat() if profile.cdm_release_date else None)
        or (profile.source_release_date.isoformat() if profile.source_release_date else "current")
    )
    identifier = f"{gov.identifier_prefix.rstrip(':')}:{slug}:{release_tag}"
    g.add((dataset_uri, DCTERMS.identifier, RdfLiteral(identifier)))

    access_uri = URIRef(f"{EU_AUTH_BASE}/access-right/{gov.access_rights}")
    g.add((dataset_uri, DCTERMS.accessRights, access_uri))
    g.add((access_uri, RDF.type, DCTERMS.RightsStatement))

    for leg in gov.applicable_legislation:
        leg_uri = URIRef(leg)
        g.add((dataset_uri, DCATAP.applicableLegislation, leg_uri))
        g.add((leg_uri, RDF.type, ELI.LegalResource))

    for dt in dict.fromkeys(gov.dataset_types):
        g.add((dataset_uri, DCTERMS.type, _resolve_uri(dt, f"{EU_AUTH_BASE}/dataset-type")))

    g.add((dataset_uri, DCTERMS.conformsTo, OMOP_STANDARD_URI))
    g.add((OMOP_STANDARD_URI, RDF.type, DCTERMS.Standard))

    g.add((dataset_uri, DCAT.theme, HEAL_THEME_URI))
    for cat in gov.health_categories:
        g.add(
            (
                dataset_uri,
                HEALTHDCATAP.healthCategory,
                _resolve_uri(cat, f"{HDEU_AUTH_BASE}/healthcategories"),
            )
        )
    for theme in gov.health_themes:
        g.add(
            (
                dataset_uri,
                HEALTHDCATAP.healthTheme,
                _resolve_uri(theme, f"{HDEU_AUTH_BASE}/health-theme"),
            )
        )

    for lg in gov.languages:
        lg_uri = _resolve_uri(lg, f"{EU_AUTH_BASE}/language")
        g.add((dataset_uri, DCTERMS.language, lg_uri))
        g.add((lg_uri, RDF.type, DCTERMS.LinguisticSystem))

    for sp in gov.spatial:
        sp_uri = _resolve_uri(sp, f"{EU_AUTH_BASE}/country")
        g.add((dataset_uri, DCTERMS.spatial, sp_uri))
        g.add((sp_uri, RDF.type, DCTERMS.Location))

    if gov.accrual_periodicity:
        freq_uri = _resolve_uri(gov.accrual_periodicity, f"{EU_AUTH_BASE}/frequency")
        g.add((dataset_uri, DCTERMS.accrualPeriodicity, freq_uri))
        g.add((freq_uri, RDF.type, DCTERMS.Frequency))

    # Agents: publisher, optional custodian, mandatory hdab
    pub_uri = URIRef(f"{dataset_base}/publisher")
    _add_health_agent(g, pub_uri, gov.publisher, lang)
    g.add((dataset_uri, DCTERMS.publisher, pub_uri))

    if gov.custodian:
        cust_uri = URIRef(f"{dataset_base}/custodian")
        _add_health_agent(g, cust_uri, gov.custodian, lang)
        g.add((dataset_uri, GEODCATAP.custodian, cust_uri))

    hdab_uri = URIRef(f"{dataset_base}/hdab")
    _add_health_agent(g, hdab_uri, gov.hdab, lang)
    g.add((dataset_uri, HEALTHDCATAP.hdab, hdab_uri))

    # Technical Contact Point: vcard:Kind (email MUST be mailto: IRI)
    vcard_uri = URIRef(f"{dataset_base}/contact-point")
    g.add((dataset_uri, DCAT.contactPoint, vcard_uri))
    g.add((vcard_uri, RDF.type, VCARD.Kind))
    g.add((vcard_uri, VCARD.fn, RdfLiteral(gov.contact_point.fn, lang=lang)))
    if gov.contact_point.email:
        raw_mail = gov.contact_point.email
        mail_uri = URIRef(raw_mail if raw_mail.startswith("mailto:") else f"mailto:{raw_mail}")
        g.add((vcard_uri, VCARD.hasEmail, mail_uri))
    if gov.contact_point.url:
        g.add((vcard_uri, VCARD.hasURL, URIRef(gov.contact_point.url)))

    # Dates & dataset release version (never conflate OMOP CDM model version with dataset version)
    if profile.source_release_date:
        g.add(
            (
                dataset_uri,
                DCTERMS.issued,
                RdfLiteral(profile.source_release_date.isoformat(), datatype=XSD.date),
            )
        )
    if profile.cdm_release_date:
        g.add(
            (
                dataset_uri,
                DCTERMS.modified,
                RdfLiteral(profile.cdm_release_date.isoformat(), datatype=XSD.date),
            )
        )
    eff_dataset_version = gov.dataset_version or (
        profile.cdm_release_date.isoformat()
        if profile.cdm_release_date
        else (profile.source_release_date.isoformat() if profile.source_release_date else None)
    )
    if eff_dataset_version:
        g.add((dataset_uri, URIRef(f"{DCAT}version"), RdfLiteral(eff_dataset_version)))

    # Coding systems (extracted + optional explicit governance additions) & vocabulary version
    all_coding_uris = [URIRef(cs) for cs in profile.coding_systems]
    for extra_cs in gov.extra_coding_systems:
        all_coding_uris.append(_resolve_uri(extra_cs, f"{HDEU_AUTH_BASE}/coding-system"))
    for cs_uri in dict.fromkeys(all_coding_uris):
        g.add((dataset_uri, HEALTHDCATAP.hasCodingSystem, cs_uri))
        g.add((cs_uri, RDF.type, DCTERMS.Standard))
    if profile.vocabulary_version:
        g.add((dataset_uri, HEALTHDCATAP.hasCodeValues, RdfLiteral(profile.vocabulary_version)))

    # Keywords (deduplicated preserving order)
    keywords = list(dict.fromkeys(["OMOP CDM", "OHDSI", *profile.clinical_domains, *gov.keywords]))
    for kw in keywords:
        g.add((dataset_uri, DCAT.keyword, RdfLiteral(kw, lang="en")))

    # Provenance (combines ETL reference, OMOP/vocab versions, DQD pass rate, governance note)
    prov_parts: list[str] = [f"Harmonized to OHDSI OMOP CDM v{profile.cdm_version}"]
    if profile.vocabulary_version:
        prov_parts.append(f"standardized vocabularies {profile.vocabulary_version}")
    if profile.cdm_etl_reference:
        prov_parts.append(f"ETL reference: {profile.cdm_etl_reference}")
    if profile.dqd and profile.dqd.pct_passed is not None:
        prov_parts.append(f"DataQualityDashboard pass rate: {profile.dqd.pct_passed}%")
    if gov.provenance_note:
        prov_parts.append(gov.provenance_note)
    prov_uri = URIRef(f"{dataset_base}/provenance")
    g.add((dataset_uri, DCTERMS.provenance, prov_uri))
    g.add((prov_uri, RDF.type, DCTERMS.ProvenanceStatement))
    g.add((prov_uri, RDFS.label, RdfLiteral("; ".join(prov_parts) + ".", lang=lang)))

    # Landing page & documentation URLs
    if gov.landing_page:
        lp_uri = URIRef(gov.landing_page)
        g.add((dataset_uri, DCAT.landingPage, lp_uri))
        g.add((lp_uri, RDF.type, FOAF.Document))
    doc_urls = list(dict.fromkeys(gov.documentation_urls))
    if profile.source_documentation_reference and profile.source_documentation_reference.startswith(
        ("http://", "https://")
    ):
        doc_urls.append(profile.source_documentation_reference)
    for doc_url in dict.fromkeys(doc_urls):
        d_uri = URIRef(doc_url)
        g.add((dataset_uri, FOAF.page, d_uri))
        g.add((d_uri, RDF.type, FOAF.Document))

    for ref_url in dict.fromkeys(gov.is_referenced_by):
        g.add((dataset_uri, DCTERMS.isReferencedBy, URIRef(ref_url)))

    for rel_url in dict.fromkeys(gov.relations):
        g.add((dataset_uri, DCTERMS.relation, URIRef(rel_url)))

    # DPV privacy & legal metadata
    if gov.purpose:
        purp_uri = URIRef(f"{dataset_base}/purpose")
        g.add((dataset_uri, DPV.hasPurpose, purp_uri))
        g.add((purp_uri, RDF.type, DPV.Purpose))
        _add_localized_literals(g, purp_uri, DCTERMS.description, gov.purpose, lang)

    if gov.legal_basis_description:
        lb_uri = BNode()
        g.add((dataset_uri, DPV.hasLegalBasis, lb_uri))
        g.add((lb_uri, RDF.type, DPV.LegalBasis))
        g.add((lb_uri, DCTERMS.description, RdfLiteral(gov.legal_basis_description, lang=lang)))

    for pd in profile.personal_data_types:
        pd_uri = URIRef(pd)
        g.add((dataset_uri, DPV.hasPersonalData, pd_uri))
        g.add((pd_uri, RDF.type, DPV.PersonalData))

    if gov.population_coverage:
        _add_localized_literals(
            g, dataset_uri, HEALTHDCATAP.populationCoverage, gov.population_coverage, lang
        )

    # Privacy-sanitized Achilles quantitative counts & typical age bounds
    if profile.number_of_unique_individuals is not None:
        g.add(
            (
                dataset_uri,
                HEALTHDCATAP.numberOfUniqueIndividuals,
                RdfLiteral(profile.number_of_unique_individuals, datatype=XSD.nonNegativeInteger),
            )
        )
    if profile.number_of_records is not None:
        g.add(
            (
                dataset_uri,
                HEALTHDCATAP.numberOfRecords,
                RdfLiteral(profile.number_of_records, datatype=XSD.nonNegativeInteger),
            )
        )
    if profile.min_typical_age is not None:
        g.add(
            (
                dataset_uri,
                HEALTHDCATAP.minTypicalAge,
                RdfLiteral(profile.min_typical_age, datatype=XSD.nonNegativeInteger),
            )
        )
    if profile.max_typical_age is not None:
        g.add(
            (
                dataset_uri,
                HEALTHDCATAP.maxTypicalAge,
                RdfLiteral(profile.max_typical_age, datatype=XSD.nonNegativeInteger),
            )
        )

    if profile.temporal_start or profile.temporal_end:
        t_node = BNode()
        g.add((dataset_uri, DCTERMS.temporal, t_node))
        g.add((t_node, RDF.type, DCTERMS.PeriodOfTime))
        if profile.temporal_start:
            g.add(
                (
                    t_node,
                    DCAT.startDate,
                    RdfLiteral(profile.temporal_start.isoformat(), datatype=XSD.date),
                )
            )
        if profile.temporal_end:
            g.add(
                (
                    t_node,
                    DCAT.endDate,
                    RdfLiteral(profile.temporal_end.isoformat(), datatype=XSD.date),
                )
            )
        if gov.temporal_resolution:
            g.add(
                (
                    dataset_uri,
                    DCAT.temporalResolution,
                    RdfLiteral(gov.temporal_resolution, datatype=XSD.duration),
                )
            )

    if gov.retention_start or gov.retention_end:
        ret_node = BNode()
        g.add((dataset_uri, HEALTHDCATAP.retentionPeriod, ret_node))
        g.add((ret_node, RDF.type, DCTERMS.PeriodOfTime))
        if gov.retention_start:
            g.add(
                (
                    ret_node,
                    DCAT.startDate,
                    RdfLiteral(gov.retention_start.isoformat(), datatype=XSD.date),
                )
            )
        if gov.retention_end:
            g.add(
                (
                    ret_node,
                    DCAT.endDate,
                    RdfLiteral(gov.retention_end.isoformat(), datatype=XSD.date),
                )
            )

    # CSVW Variables TableGroup from OMOP v5.3 / v5.4 populated tables
    primary_title = resolve_primary_text(gov.title, lang, fallback=profile.cdm_source_name)
    tg_uri = add_omop_csvw_variables(
        g,
        dataset_base,
        profile.populated_tables,
        primary_title,
        lang=lang,
        cdm_version=profile.cdm_version,
    )
    if tg_uri is not None:
        g.add((dataset_uri, HEALTHDCATAP.hasStructuredData, RdfLiteral(True, datatype=XSD.boolean)))
        g.add((dataset_uri, HEALTHDCATAP.hasVariables, tg_uri))
    else:
        g.add(
            (dataset_uri, HEALTHDCATAP.hasStructuredData, RdfLiteral(False, datatype=XSD.boolean))
        )

    # Distributions (HDAB / SPE / EDC endpoints)
    for idx, dist in enumerate(gov.distributions, start=1):
        d_uri = URIRef(f"{dataset_base}/distribution-{idx}")
        g.add((dataset_uri, DCAT.distribution, d_uri))
        g.add((d_uri, RDF.type, DCAT.Distribution))
        g.add((d_uri, DCTERMS.title, RdfLiteral(dist.title, lang=lang)))
        g.add((d_uri, DCTERMS.description, RdfLiteral(dist.description, lang=lang)))
        g.add((d_uri, DCAT.accessURL, URIRef(dist.access_url)))

        for leg in gov.applicable_legislation:
            g.add((d_uri, DCATAP.applicableLegislation, URIRef(leg)))

        if dist.format:
            fmt_uri = _resolve_uri(dist.format, f"{EU_AUTH_BASE}/file-type")
            g.add((d_uri, DCTERMS["format"], fmt_uri))
            g.add((fmt_uri, RDF.type, DCTERMS.MediaTypeOrExtent))

        if dist.availability:
            avail_uri = _resolve_uri(dist.availability, f"{EU_AUTH_BASE}/planned-availability")
            g.add((d_uri, DCATAP.availability, avail_uri))

        if dist.status:
            status_uri = _resolve_uri(dist.status, f"{EU_AUTH_BASE}/distribution-status")
            g.add((d_uri, ADMS.status, status_uri))

        if dist.license:
            _add_license(g, d_uri, dist.license)

        if dist.rights_statement:
            r_node = BNode()
            g.add((d_uri, DCTERMS.rights, r_node))
            g.add((r_node, RDF.type, DCTERMS.RightsStatement))
            g.add((r_node, RDFS.label, RdfLiteral(dist.rights_statement, lang=lang)))

    # Optional ARES / Achilles analytics distribution & DQD quality certificate
    if gov.analytics_url:
        a_uri = URIRef(f"{dataset_base}/analytics")
        g.add((dataset_uri, HEALTHDCATAP.analytics, a_uri))
        g.add((a_uri, RDF.type, DCAT.Distribution))
        g.add(
            (
                a_uri,
                DCTERMS.title,
                RdfLiteral("OHDSI Achilles / ARES Aggregated Summary", lang="en"),
            )
        )
        g.add(
            (
                a_uri,
                DCTERMS.description,
                RdfLiteral(
                    "Privacy-suppressed aggregate characterization and data quality metrics.",
                    lang="en",
                ),
            )
        )
        g.add((a_uri, DCAT.accessURL, URIRef(gov.analytics_url)))
        for leg in gov.applicable_legislation:
            g.add((a_uri, DCATAP.applicableLegislation, URIRef(leg)))
        if gov.analytics_url.lower().endswith(".json"):
            json_fmt = URIRef(f"{EU_AUTH_BASE}/file-type/JSON")
            g.add((a_uri, DCTERMS["format"], json_fmt))
            g.add((json_fmt, RDF.type, DCTERMS.MediaTypeOrExtent))

    if gov.sample_url:
        s_uri = URIRef(f"{dataset_base}/sample")
        g.add((dataset_uri, ADMS.sample, s_uri))
        g.add((s_uri, RDF.type, DCAT.Distribution))
        g.add((s_uri, DCTERMS.title, RdfLiteral("Synthetic OMOP Sample Distribution", lang="en")))
        g.add(
            (
                s_uri,
                DCTERMS.description,
                RdfLiteral(
                    "Synthetic structural OMOP CDM sample with zero real patient records.",
                    lang="en",
                ),
            )
        )
        g.add((s_uri, DCAT.accessURL, URIRef(gov.sample_url)))
        for leg in gov.applicable_legislation:
            g.add((s_uri, DCATAP.applicableLegislation, URIRef(leg)))
        if gov.sample_url.lower().endswith(".parquet"):
            parquet_fmt = URIRef(f"{EU_AUTH_BASE}/file-type/PARQUET")
            g.add((s_uri, DCTERMS["format"], parquet_fmt))
            g.add((parquet_fmt, RDF.type, DCTERMS.MediaTypeOrExtent))

    if profile.dqd and (gov.analytics_url or profile.dqd.report_url):
        qa_node = BNode()
        g.add((dataset_uri, DQV.hasQualityAnnotation, qa_node))
        g.add((qa_node, RDF.type, DQV.QualityCertificate))
        g.add((qa_node, OA.motivatedBy, DQV.qualityAssessment))
        g.add((qa_node, OA.hasTarget, dataset_uri))
        body_url = profile.dqd.report_url or gov.analytics_url
        assert body_url is not None
        g.add((qa_node, OA.hasBody, URIRef(body_url)))

    # Provenance generation activity (emitted strictly when health_activities are declared)
    if gov.health_activities:
        act_uri = URIRef(f"{dataset_base}/generation-activity")
        g.add((dataset_uri, PROV.wasGeneratedBy, act_uri))
        g.add((act_uri, RDF.type, PROV.Activity))
        g.add(
            (
                act_uri,
                RDFS.label,
                RdfLiteral(f"ETL harmonization into OMOP CDM v{profile.cdm_version}", lang="en"),
            )
        )
        for ha in dict.fromkeys(gov.health_activities):
            g.add((act_uri, DCTERMS.type, _resolve_uri(ha, f"{HDEU_AUTH_BASE}/health-activity")))

    return g


def serialize_graph(graph: Graph, fmt: Literal["ttl", "jsonld", "xml"]) -> str:
    """Serialize an rdflib Graph into Turtle, JSON-LD, or RDF/XML."""
    rdflib_fmt = {"ttl": "turtle", "jsonld": "json-ld", "xml": "xml"}[fmt]
    return graph.serialize(format=rdflib_fmt)
