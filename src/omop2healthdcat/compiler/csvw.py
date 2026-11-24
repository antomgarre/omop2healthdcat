"""CSVW TableGroup generator backed by official OMOP CDM v5.3 and v5.4 schemas."""

from __future__ import annotations

import importlib.resources as pkg_resources
import json
from functools import lru_cache
from typing import Any, Literal

from rdflib import Graph, Namespace, URIRef
from rdflib import Literal as RdfLiteral
from rdflib.namespace import DCAT, DCTERMS, RDF

CSVW = Namespace("http://www.w3.org/ns/csvw#")


def resolve_omop_schema_family(cdm_version: str) -> Literal["5.3", "5.4"]:
    """Map an arbitrary OMOP CDM version string (e.g. '5.3.1', 'v5.4') to '5.3' or '5.4'."""
    cleaned = cdm_version.strip().lstrip("vV")
    return "5.3" if cleaned.startswith("5.3") else "5.4"


@lru_cache(maxsize=4)
def load_omop_schema(schema_family: Literal["5.3", "5.4"] = "5.4") -> dict[str, dict[str, Any]]:
    """Load bundled OMOP CDM v5.3 or v5.4 schema dictionary."""
    filename = (
        "resources/omop_cdm_v53_fields.json"
        if schema_family == "5.3"
        else "resources/omop_cdm_v54_fields.json"
    )
    res = pkg_resources.files("omop2healthdcat").joinpath(filename)
    with res.open("r", encoding="utf-8") as fp:
        return json.load(fp)


def get_omop_table_column_counts(
    populated_tables: list[str],
    cdm_version: str = "5.4",
) -> dict[str, int]:
    """Return documented column count per populated OMOP table for the matching CDM version."""
    schema = load_omop_schema(resolve_omop_schema_family(cdm_version))
    counts: dict[str, int] = {}
    for tbl in populated_tables:
        key = tbl.lower()
        if key in schema:
            counts[key] = len(schema[key].get("columns", []))
    return counts


def add_omop_csvw_variables(
    graph: Graph,
    base_uri: str,
    populated_tables: list[str],
    dataset_title: str,
    lang: str = "en",
    cdm_version: str = "5.4",
) -> URIRef | None:
    """Emit csvw:TableGroup / Table / Column triples for populated OMOP tables.

    Returns the TableGroup URIRef, or None if no known OMOP tables are present.
    """
    schema_family = resolve_omop_schema_family(cdm_version)
    schema = load_omop_schema(schema_family)
    valid_tables = [t.lower() for t in populated_tables if t.lower() in schema]
    if not valid_tables:
        return None

    clean_base = base_uri.rstrip("/")
    tg_uri = URIRef(f"{clean_base}/variables-group")
    graph.add((tg_uri, RDF.type, CSVW.TableGroup))
    graph.add(
        (
            tg_uri,
            DCTERMS.title,
            RdfLiteral(f"{dataset_title} — OMOP CDM v{schema_family} Variables", lang=lang),
        )
    )

    for tbl in valid_tables:
        tbl_meta = schema[tbl]
        cols = tbl_meta.get("columns", [])
        if not cols:
            continue
        tbl_uri = URIRef(f"{clean_base}/table/{tbl}")
        graph.add((tg_uri, CSVW.table, tbl_uri))
        graph.add((tbl_uri, RDF.type, CSVW.Table))
        graph.add((tbl_uri, DCTERMS.title, RdfLiteral(f"OMOP CDM table: {tbl}", lang="en")))
        graph.add((tbl_uri, DCAT.keyword, RdfLiteral("OMOP", lang="en")))
        graph.add((tbl_uri, DCAT.keyword, RdfLiteral(tbl, lang="en")))

        for col in cols:
            cname = col["name"]
            col_uri = URIRef(f"{clean_base}/table/{tbl}/col/{cname}")
            graph.add((tbl_uri, CSVW.column, col_uri))
            graph.add((col_uri, RDF.type, CSVW.Column))
            graph.add((col_uri, CSVW.name, RdfLiteral(cname)))
            graph.add((col_uri, CSVW.title, RdfLiteral(cname, lang="en")))
            graph.add((col_uri, CSVW.datatype, RdfLiteral(col["csvw_datatype"])))
            graph.add((col_uri, DCTERMS.description, RdfLiteral(col["description"], lang="en")))

    return tg_uri
