"""CSVW TableGroup generator backed by official OMOP CDM v5.4 table & field schemas."""

from __future__ import annotations

import importlib.resources as pkg_resources
import json
from functools import lru_cache
from typing import Any

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import DCAT, DCTERMS, RDF

CSVW = Namespace("http://www.w3.org/ns/csvw#")


@lru_cache(maxsize=1)
def load_omop_v54_schema() -> dict[str, dict[str, Any]]:
    """Load bundled OMOP CDM v5.4 schema dictionary."""
    res = pkg_resources.files("omop2healthdcat").joinpath("resources/omop_cdm_v54_fields.json")
    with res.open("r", encoding="utf-8") as fp:
        return json.load(fp)


def add_omop_csvw_variables(
    graph: Graph,
    base_uri: str,
    populated_tables: list[str],
    dataset_title: str,
    lang: str = "en",
) -> URIRef | None:
    """Emit csvw:TableGroup / Table / Column triples for populated OMOP tables.

    Returns the TableGroup URIRef, or None if no known OMOP tables are present.
    """
    schema = load_omop_v54_schema()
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
            Literal(f"{dataset_title} — OMOP CDM v5.4 Variables", lang=lang),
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
        graph.add((tbl_uri, DCTERMS.title, Literal(f"OMOP CDM table: {tbl}", lang="en")))
        graph.add((tbl_uri, DCAT.keyword, Literal("OMOP", lang="en")))
        graph.add((tbl_uri, DCAT.keyword, Literal(tbl, lang="en")))

        for col in cols:
            cname = col["name"]
            col_uri = URIRef(f"{clean_base}/table/{tbl}/col/{cname}")
            graph.add((tbl_uri, CSVW.column, col_uri))
            graph.add((col_uri, RDF.type, CSVW.Column))
            graph.add((col_uri, CSVW.name, Literal(cname)))
            graph.add((col_uri, CSVW.title, Literal(cname, lang="en")))
            graph.add((col_uri, CSVW.datatype, Literal(col["csvw_datatype"])))
            graph.add((col_uri, DCTERMS.description, Literal(col["description"], lang="en")))

    return tg_uri
