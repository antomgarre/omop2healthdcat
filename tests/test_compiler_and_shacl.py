"""Tests for HealthDCAT-AP Release 8 RDF compiler and offline SHACL validation."""

import hashlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import DCAT, DCTERMS, PROV

from omop2healthdcat.compiler import compile_healthdcat_graph, serialize_graph
from omop2healthdcat.extractors import extract_from_directory
from omop2healthdcat.models import DatasetProfile, GovernanceConfig
from omop2healthdcat.report import render_audit_report_html, render_audit_report_markdown
from omop2healthdcat.validator import validate_healthdcat_graph

HEALTHDCATAP = Namespace("http://healthdataportal.eu/ns/health#")
DPV = Namespace("https://w3id.org/dpv#")
VCARD = Namespace("http://www.w3.org/2006/vcard/ns#")
CSVW = Namespace("http://www.w3.org/ns/csvw#")


def _load_demo_inputs() -> tuple[DatasetProfile, GovernanceConfig]:
    root = Path(__file__).resolve().parent.parent / "examples"
    gov = GovernanceConfig.from_yaml(root / "governance.hospital-es.yaml")
    profile = extract_from_directory(root / "demo_ares_export", gov.sdc)
    return profile, gov


def test_compiled_graphs_pass_offline_shacl_for_all_access_levels() -> None:
    profile, base_gov = _load_demo_inputs()

    for access_right, expected_mode in (
        ("NON_PUBLIC", "non-public"),
        ("RESTRICTED", "restricted"),
        ("PUBLIC", "public"),
    ):
        gov = base_gov.model_copy(update={"access_rights": access_right})
        graph = compile_healthdcat_graph(profile, gov, include_catalog=False)
        report = validate_healthdcat_graph(graph)
        assert report.access_level == expected_mode
        assert report.violations == [], (
            f"Unexpected violations for {access_right}: {report.violations}"
        )
        assert report.conforms_mandatory is True
        assert report.elapsed_ms < 2500.0


def test_catalog_wrapper_and_jsonld_roundtrip_pass_offline_shacl() -> None:
    profile, gov = _load_demo_inputs()
    graph = compile_healthdcat_graph(profile, gov, include_catalog=True)

    jsonld_text = serialize_graph(graph, "jsonld")
    reloaded = Graph().parse(data=jsonld_text, format="json-ld")
    report = validate_healthdcat_graph(reloaded)

    assert report.violations == []
    assert report.conforms_mandatory is True


def test_shacl_validator_catches_real_ehds_violations() -> None:
    profile, gov = _load_demo_inputs()

    # 1. Invalid coding system URI (not in EU coding-system NAL)
    g_bad_vocab = compile_healthdcat_graph(profile, gov)
    ds_uri = next(iter(g_bad_vocab.subjects(predicate=HEALTHDCATAP.hasCodingSystem)))
    g_bad_vocab.add(
        (ds_uri, HEALTHDCATAP.hasCodingSystem, URIRef("https://example.org/fake-vocab"))
    )
    rep_vocab = validate_healthdcat_graph(g_bad_vocab, access_level="non-public")
    assert len(rep_vocab.violations) >= 1

    # 2. Missing mandatory HDAB
    g_no_hdab = compile_healthdcat_graph(profile, gov)
    g_no_hdab.remove((ds_uri, HEALTHDCATAP.hdab, None))
    rep_hdab = validate_healthdcat_graph(g_no_hdab, access_level="non-public")
    assert len(rep_hdab.violations) >= 1

    # 3. vcard:hasEmail as Literal instead of mailto IRI
    g_bad_vcard = compile_healthdcat_graph(profile, gov)
    for cp in list(g_bad_vcard.subjects(predicate=VCARD.hasEmail)):
        g_bad_vcard.remove((cp, VCARD.hasEmail, None))
        g_bad_vcard.add((cp, VCARD.hasEmail, Literal("not-an-iri@hospital.es")))
    rep_vcard = validate_healthdcat_graph(g_bad_vcard, access_level="non-public")
    assert len(rep_vcard.violations) >= 1

    # 4. Conditional rule pitfall test: hasStructuredData=true without hasVariables MUST fail
    #    with a SINGLE clean violation carrying DG SANTE's official message (no sh:node duplicate).
    g_no_vars = compile_healthdcat_graph(profile, gov)
    g_no_vars.remove((ds_uri, HEALTHDCATAP.hasVariables, None))
    rep_vars = validate_healthdcat_graph(g_no_vars, access_level="non-public")
    assert len(rep_vars.violations) == 1
    assert "hasVariables" in rep_vars.violations[0].message


def test_omop_v53_csvw_schema_selection_and_dpo_audit_reports() -> None:
    profile, gov = _load_demo_inputs()
    prof_v53 = profile.model_copy(update={"cdm_version": "5.3.1"})
    graph_v53 = compile_healthdcat_graph(prof_v53, gov)
    tg_title = str(
        next(
            graph_v53.objects(
                predicate=DCTERMS.title, subject=next(graph_v53.subjects(predicate=CSVW.table))
            )
        )
    )
    assert "OMOP CDM v5.3 Variables" in tg_title

    rep = validate_healthdcat_graph(graph_v53)
    assert rep.violations == []

    md_report = render_audit_report_markdown(prof_v53, gov, rep, len(graph_v53))
    html_report = render_audit_report_html(prof_v53, gov, rep, len(graph_v53))
    for doc in (md_report, html_report):
        assert "device_exposure" in doc
        assert "14200" in doc
        assert "14237" not in doc  # raw unrounded count must never leak!
        assert "PASS" in doc
        assert "Dataset Optional Recommendations" in doc
        assert "No Hospital Action Required" in doc
        assert "peer-reviewed publications" in doc
        assert "country/ESP" in doc


def test_zero_invented_defaults_and_mandatory_governance_validation() -> None:
    profile, _ = _load_demo_inputs()
    minimal_base = {
        "dataset_uri_base": "https://hospital.example.org/omop",
        "access_rights": "NON_PUBLIC",
        "dataset_types": ["STATISTICAL"],
        "health_categories": ["EHRS"],
        "publisher": {
            "name": "Minimal Hospital",
            "publisher_type": "inpatient-institute",
            "email": "data@hospital.example.org",
        },
        "hdab": {
            "name": "Minimal HDAB",
            "email": "hdab@authority.example.org",
        },
        "contact_point": {
            "fn": "Minimal Contact",
            "email": "contact@hospital.example.org",
        },
        "distributions": [
            {
                "title": "SPE Endpoint",
                "description": "Access via SPE.",
                "access_url": "https://hdab.authority.example.org/request",
            }
        ],
    }

    # Missing health_categories -> ValidationError
    with pytest.raises(ValidationError):
        GovernanceConfig.model_validate({**minimal_base, "health_categories": []})

    # Missing publisher.publisher_type -> ValidationError
    with pytest.raises(ValidationError):
        GovernanceConfig.model_validate(
            {
                **minimal_base,
                "publisher": {"name": "Minimal Hospital", "email": "data@hospital.example.org"},
            }
        )

    # Missing dataset_types on NON_PUBLIC -> ValidationError
    with pytest.raises(ValidationError):
        GovernanceConfig.model_validate({**minimal_base, "dataset_types": []})

    # Minimal valid config emits ZERO invented optional claims and still passes mandatory SHACL
    gov = GovernanceConfig.model_validate(minimal_base)
    prof_no_dates = profile.model_copy(
        update={"source_release_date": None, "cdm_release_date": None}
    )
    graph = compile_healthdcat_graph(prof_no_dates, gov, include_catalog=True)
    rep = validate_healthdcat_graph(graph)
    assert rep.violations == []

    assert list(graph.triples((None, HEALTHDCATAP.healthTheme, None))) == []
    assert list(graph.triples((None, DCTERMS.accrualPeriodicity, None))) == []
    assert list(graph.triples((None, DCAT.temporalResolution, None))) == []
    assert list(graph.triples((None, PROV.wasGeneratedBy, None))) == []
    assert list(graph.triples((None, URIRef(f"{DCAT}version"), None))) == []
    ttl = serialize_graph(graph, "ttl")
    assert "HOSPITAL_RECORDS" not in ttl
    assert "NationalAuthority" not in ttl
    assert "OMOP-CDM-5.4" not in ttl


def test_demo_fixtures_rfc2606_hygiene_and_sources_lock_parity() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    examples_dir = repo_root / "examples"
    res_dir = repo_root / "src" / "omop2healthdcat" / "resources"

    # 1. Governance & ARES demo fixtures stay synchronized
    ex_gov = (examples_dir / "governance.hospital-es.yaml").read_bytes()
    res_gov = (res_dir / "demo" / "governance.yaml").read_bytes()
    assert ex_gov == res_gov
    assert b"gob.es" not in ex_gov

    ex_files = {
        p.name: p.read_bytes() for p in (examples_dir / "demo_ares_export").iterdir() if p.is_file()
    }
    res_files = {
        p.name: p.read_bytes() for p in (res_dir / "demo" / "ares_export").iterdir() if p.is_file()
    }
    assert ex_files == res_files

    # 2. compile_resources.py has no developer-local paths and SOURCES_LOCK.json matches SHA-256
    compiler_script = (repo_root / "scripts" / "compile_resources.py").read_text(encoding="utf-8")
    assert "/home/" not in compiler_script

    lock_path = res_dir / "SOURCES_LOCK.json"
    assert lock_path.is_file()
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    recorded = lock["compiled_artifacts_sha256"]
    actual = {
        p.relative_to(res_dir).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(res_dir.rglob("*"))
        if p.is_file() and p.name != "SOURCES_LOCK.json"
    }
    assert recorded == actual


def test_multilingual_titles_descriptions_purpose_and_population_coverage() -> None:
    profile, base_gov = _load_demo_inputs()
    gov = base_gov.model_copy(
        update={
            "title": {
                "es": "Cohorte Clínica OMOP Hospital Demo",
                "en": "Demo Hospital OMOP Clinical Cohort",
            },
            "description": {
                "es": "Conjunto de datos clínicos observacionales estandarizado a OMOP CDM v5.4.",
                "en": "Observational clinical dataset standardized to OMOP CDM v5.4.",
            },
            "purpose": {
                "es": "Investigación clínica observacional bajo el Reglamento EHDS.",
                "en": "Observational clinical research under the EHDS Regulation.",
            },
            "population_coverage": {
                "es": "Población atendida en el área sanitaria metropolitana.",
                "en": "Catchment population of the metropolitan health area.",
            },
        }
    )

    graph = compile_healthdcat_graph(profile, gov, include_catalog=False)
    rep = validate_healthdcat_graph(graph)
    assert rep.violations == []

    ds_uri = next(iter(graph.subjects(predicate=HEALTHDCATAP.hdab)))
    titles = {(lit.language, str(lit)) for lit in graph.objects(ds_uri, DCTERMS.title)}  # type: ignore[attr-defined]
    assert titles == {
        ("es", "Cohorte Clínica OMOP Hospital Demo"),
        ("en", "Demo Hospital OMOP Clinical Cohort"),
    }
    pop_cov = {
        (lit.language, str(lit))  # type: ignore[attr-defined]
        for lit in graph.objects(ds_uri, HEALTHDCATAP.populationCoverage)
    }
    assert ("es", "Población atendida en el área sanitaria metropolitana.") in pop_cov
    assert ("en", "Catchment population of the metropolitan health area.") in pop_cov

    purp_uri = next(iter(graph.objects(ds_uri, DPV.hasPurpose)))
    purp_descs = {(lit.language, str(lit)) for lit in graph.objects(purp_uri, DCTERMS.description)}  # type: ignore[attr-defined]
    assert len(purp_descs) == 2

    md_report = render_audit_report_markdown(profile, gov, rep, len(graph))
    assert "Cohorte Clínica OMOP Hospital Demo" in md_report
