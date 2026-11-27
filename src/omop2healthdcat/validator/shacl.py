"""Offline air-gapped SHACL validator for HealthDCAT-AP Release 8."""

from __future__ import annotations

import gzip
import importlib.resources as pkg_resources
import json
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal, TypedDict, cast

from pyshacl import validate
from rdflib import Graph, URIRef
from rdflib import Literal as RdfLiteral
from rdflib.namespace import DCTERMS, RDF, SH, SKOS

AccessLevel = Literal["non-public", "restricted", "public"]


class SkosConceptEntry(TypedDict):
    """Typed structure of each entry in `resources/eu_skos_index.json.gz`."""

    types: list[str]
    schemes: list[str]
    label: str


@dataclass(frozen=True)
class ValidationIssue:
    """Single SHACL Violation or Warning item."""

    severity: str
    focus_node: str
    path: str | None
    value: str | None
    message: str


@dataclass(frozen=True)
class ValidationReport:
    """Structured result returned by offline HealthDCAT-AP SHACL validation."""

    access_level: AccessLevel
    conforms_mandatory: bool
    violations: list[ValidationIssue]
    warnings: list[ValidationIssue]
    elapsed_ms: float


@lru_cache(maxsize=1)
def _load_eu_skos_index() -> dict[str, SkosConceptEntry]:
    res = pkg_resources.files("omop2healthdcat").joinpath("resources/eu_skos_index.json.gz")
    with res.open("rb") as raw_fp, gzip.open(raw_fp, "rt", encoding="utf-8") as fp:
        return cast(dict[str, SkosConceptEntry], json.load(fp))


@lru_cache(maxsize=3)
def _load_shacl_graph(access_level: AccessLevel) -> Graph:
    """Load Release 8 SHACL shapes and normalize DG SANTE blank-node sh:property quirks."""
    base = pkg_resources.files("omop2healthdcat").joinpath("resources/shacl/release-8")
    rel_files = [
        "shapes/graph-guard.ttl",
        "deprecated/deprecateduris.ttl",
        "ranges/range.ttl",
        f"shapes/{access_level}-shapes.ttl",
        "controlled-vocabularies/mdr-vocabularies.shape.ttl",
        f"recommended/{access_level}-shapes_recommended.ttl",
        "catalogue/shapes.ttl",
        "catalogue/range.ttl",
        "catalogue/shapes_recommended.ttl",
    ]
    shacl_g = Graph()
    for rel in rel_files:
        shacl_g.parse(data=base.joinpath(rel).read_text(encoding="utf-8"), format="turtle")

    # DG SANTE Release 8 attaches [ sh:or (...) ] directly under sh:property without sh:path.
    # Promoting that blank node to a sibling sh:NodeShape inheriting the parent's sh:target*
    # preserves the exact official sh:message without emitting a duplicate sh:node wrapper error.
    target_preds = (SH.targetClass, SH.targetNode, SH.targetSubjectsOf, SH.targetObjectsOf)
    for subj, _, obj in list(shacl_g.triples((None, SH.property, None))):
        if (obj, SH.path, None) not in shacl_g:
            shacl_g.remove((subj, SH.property, obj))
            inherited_targets = [
                (tp, tv) for tp in target_preds for tv in shacl_g.objects(subj, tp)
            ]
            if inherited_targets:
                shacl_g.add((obj, RDF.type, SH.NodeShape))
                for tp, tv in inherited_targets:
                    shacl_g.add((obj, tp, tv))
            else:
                shacl_g.add((subj, SH.node, obj))

    return shacl_g


def detect_access_level(graph: Graph) -> AccessLevel:
    """Infer SHACL validation access level from dct:accessRights in the RDF graph."""
    for _, _, obj in graph.triples((None, DCTERMS.accessRights, None)):
        uri = str(obj).upper()
        if uri.endswith("/PUBLIC"):
            return "public"
        if uri.endswith("/RESTRICTED"):
            return "restricted"
        if uri.endswith("/NON_PUBLIC"):
            return "non-public"
    return "non-public"


def _augment_with_referenced_skos(data_graph: Graph) -> Graph:
    """Create a working copy enriched ONLY with referenced EU SKOS Concept/Scheme triples."""
    working = Graph()
    for triple in data_graph:
        working.add(triple)

    skos_index = _load_eu_skos_index()
    for _, _, obj in list(data_graph):
        if not isinstance(obj, URIRef):
            continue
        meta = skos_index.get(str(obj))
        if not meta:
            continue
        for t_uri in meta["types"]:
            working.add((obj, RDF.type, URIRef(t_uri)))
        label = meta["label"] or str(obj).rsplit("/", 1)[-1]
        working.add((obj, SKOS.prefLabel, RdfLiteral(label, lang="en")))
        for sch in meta["schemes"]:
            sch_ref = URIRef(sch)
            working.add((obj, SKOS.inScheme, sch_ref))
            working.add((sch_ref, RDF.type, SKOS.ConceptScheme))
            working.add((sch_ref, SKOS.prefLabel, RdfLiteral(sch.rsplit("/", 1)[-1], lang="en")))
    return working


def _extract_issues(rep_graph: Graph, severity_uri: URIRef) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    # In pyshacl, sh:node nested sub-results carry sh:Violation on child nodes even when
    # the enclosing PropertyShape declares sh:severity sh:Warning (e.g., Catalog_ShapeCV ->
    # :CorporateBodyRestriction). Exclude sub-results reachable via sh:detail from a Warning!
    warning_detail_nodes: set[object] = set()
    for w_node in rep_graph.subjects(SH.resultSeverity, SH.Warning):
        for detail in rep_graph.objects(w_node, SH.detail):
            warning_detail_nodes.add(detail)

    for node in rep_graph.subjects(SH.resultSeverity, severity_uri):
        if severity_uri == SH.Violation and node in warning_detail_nodes:
            continue
        focus = rep_graph.value(node, SH.focusNode)
        path = rep_graph.value(node, SH.resultPath)
        val = rep_graph.value(node, SH.value)
        msg = rep_graph.value(node, SH.resultMessage)
        issues.append(
            ValidationIssue(
                severity=str(severity_uri).rsplit("#", 1)[-1],
                focus_node=str(focus) if focus is not None else "",
                path=str(path) if path is not None else None,
                value=str(val) if val is not None else None,
                message=str(msg) if msg is not None else "",
            )
        )
    issues.sort(key=lambda i: (i.focus_node, i.path or "", i.message))
    return issues


def validate_healthdcat_graph(
    data_graph: Graph,
    access_level: AccessLevel | None = None,
) -> ValidationReport:
    """Validate an RDF graph offline against HealthDCAT-AP Release 8 SHACL shapes."""
    t0 = time.perf_counter()
    eff_level = access_level or detect_access_level(data_graph)
    shacl_g = _load_shacl_graph(eff_level)
    working_g = _augment_with_referenced_skos(data_graph)

    _, rep_g, _ = validate(
        working_g,
        shacl_graph=shacl_g,
        inference="none",
        do_owl_imports=False,
    )

    violations = _extract_issues(rep_g, SH.Violation)
    warnings = _extract_issues(rep_g, SH.Warning)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    return ValidationReport(
        access_level=eff_level,
        conforms_mandatory=len(violations) == 0,
        violations=violations,
        warnings=warnings,
        elapsed_ms=elapsed_ms,
    )
