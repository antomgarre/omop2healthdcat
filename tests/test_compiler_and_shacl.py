"""Tests for HealthDCAT-AP Release 8 RDF compiler and offline SHACL validation."""

from pathlib import Path

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import DCTERMS

from omop2healthdcat.compiler import compile_healthdcat_graph, serialize_graph
from omop2healthdcat.extractors import extract_from_directory
from omop2healthdcat.models import GovernanceConfig
from omop2healthdcat.report import render_audit_report_html, render_audit_report_markdown
from omop2healthdcat.validator import validate_healthdcat_graph

HEALTHDCATAP = Namespace("http://healthdataportal.eu/ns/health#")
VCARD = Namespace("http://www.w3.org/2006/vcard/ns#")
CSVW = Namespace("http://www.w3.org/ns/csvw#")


def _load_demo_inputs():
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

    # 4. Conditional rule pitfall test: hasStructuredData=true without hasVariables MUST fail!
    g_no_vars = compile_healthdcat_graph(profile, gov)
    g_no_vars.remove((ds_uri, HEALTHDCATAP.hasVariables, None))
    rep_vars = validate_healthdcat_graph(g_no_vars, access_level="non-public")
    assert len(rep_vars.violations) >= 1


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
