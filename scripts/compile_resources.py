"""Compile official HealthDCAT-AP Release 8 and OMOP CDM v5.3/v5.4 artifacts into resources.

Fetches upstream specifications from immutable pinned commits/tags on code.europa.eu and GitHub
(or from a pre-populated local cache), compiles deterministic package resources, synchronizes the
bundled demo fixtures from `examples/`, and writes `SOURCES_LOCK.json` with SHA-256 digests.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import shutil
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urljoin

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CACHE_DIR = REPO_ROOT / ".cache" / "upstream"
EXAMPLES_DIR = REPO_ROOT / "examples"
PKG_RESOURCES = REPO_ROOT / "src" / "omop2healthdcat" / "resources"

HEALTHDCAT_RELEASE = "release-8"
HEALTHDCAT_COMMIT = "cd7841fcb98bedbc567364e27ae0d8740fde84cd"
HEALTHDCAT_RAW_BASE = (
    f"https://code.europa.eu/healthdataeu/healthdcat-ap/-/raw/{HEALTHDCAT_COMMIT}"
    f"/public/releases/{HEALTHDCAT_RELEASE}/html/shacl/HealthDCAT-AP_validator"
    "/config/rdf-validator/ehds"
)

OHDSI_CDM_TAGS = {
    "5.4": "v5.4.0",
    "5.3": "v5.3.2",
}
OHDSI_RAW_BASE = "https://raw.githubusercontent.com/OHDSI/CommonDataModel"

SHACL_FILES = [
    "shapes/graph-guard.ttl",
    "deprecated/deprecateduris.ttl",
    "ranges/range.ttl",
    "shapes/public-shapes.ttl",
    "shapes/restricted-shapes.ttl",
    "shapes/non-public-shapes.ttl",
    "controlled-vocabularies/mdr-vocabularies.shape.ttl",
    "recommended/public-shapes_recommended.ttl",
    "recommended/restricted-shapes_recommended.ttl",
    "recommended/non-public-shapes_recommended.ttl",
    "catalogue/shapes.ttl",
    "catalogue/range.ttl",
    "catalogue/shapes_recommended.ttl",
]

VOCAB_FILES = [
    "healthcategories.rdf",
    "languages.rdf",
    "corporatebodies.rdf",
    "continents.rdf",
    "countries.rdf",
    "dataset-types.rdf",
    "data-theme.rdf",
    "filetypes.rdf",
    "frequencies.rdf",
    "ADMS_SKOS_v1.00.rdf",
    "places.rdf",
    "planned-availability.rdf",
    "access-right.rdf",
    "distribution-status.rdf",
    "publisher-type.rdf",
    "health-theme.rdf",
    "health-activity.rdf",
    "coding-system.rdf",
    "standard.rdf",
]

OHDSI_CSV_FILES = {
    "OMOP_CDMv5.4_Table_Level.csv": (
        f"{OHDSI_RAW_BASE}/{OHDSI_CDM_TAGS['5.4']}/inst/csv/OMOP_CDMv5.4_Table_Level.csv"
    ),
    "OMOP_CDMv5.4_Field_Level.csv": (
        f"{OHDSI_RAW_BASE}/{OHDSI_CDM_TAGS['5.4']}/inst/csv/OMOP_CDMv5.4_Field_Level.csv"
    ),
    "OMOP_CDMv5.3_Table_Level.csv": (
        f"{OHDSI_RAW_BASE}/{OHDSI_CDM_TAGS['5.3']}/inst/csv/OMOP_CDMv5.3_Table_Level.csv"
    ),
    "OMOP_CDMv5.3_Field_Level.csv": (
        f"{OHDSI_RAW_BASE}/{OHDSI_CDM_TAGS['5.3']}/inst/csv/OMOP_CDMv5.3_Field_Level.csv"
    ),
}

XML_BASE = "{http://www.w3.org/XML/1998/namespace}base"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
RDF_NS = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
RDF_ABOUT = f"{{{RDF_NS}}}about"
RDF_ID = f"{{{RDF_NS}}}ID"
RDF_RES = f"{{{RDF_NS}}}resource"
RDF_TYPE = f"{{{RDF_NS}}}type"
RDF_DESCRIPTION = f"{{{RDF_NS}}}Description"
SKOS_INSCHEME = "{http://www.w3.org/2004/02/skos/core#}inScheme"
SKOS_PREFLABEL = "{http://www.w3.org/2004/02/skos/core#}prefLabel"

OMOP_TO_CSVW_DATATYPE = {
    "integer": "integer",
    "bigint": "integer",
    "smallint": "integer",
    "float": "decimal",
    "numeric": "decimal",
    "decimal": "decimal",
    "date": "date",
    "datetime": "datetime",
    "timestamp": "datetime",
    "varchar": "string",
    "text": "string",
    "clob": "string",
}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download_if_missing(url: str, dest: Path) -> None:
    if dest.is_file() and dest.stat().st_size > 0:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "omop2healthdcat-resource-compiler"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read()
    dest.write_bytes(data)


def ensure_upstream_cache(cache_dir: Path) -> tuple[Path, Path]:
    """Fetch pinned HealthDCAT-AP Release 8 and OHDSI CDM CSVs into `cache_dir` if absent."""
    ehds_dir = cache_dir / "ehds"
    ohdsi_dir = cache_dir / "ohdsi"

    for rel in SHACL_FILES:
        _download_if_missing(f"{HEALTHDCAT_RAW_BASE}/{rel}", ehds_dir / rel)

    for vf in VOCAB_FILES:
        _download_if_missing(
            f"{HEALTHDCAT_RAW_BASE}/catalogue/{vf}",
            ehds_dir / "catalogue" / vf,
        )

    for fname, url in OHDSI_CSV_FILES.items():
        _download_if_missing(url, ohdsi_dir / fname)

    return ehds_dir, ohdsi_dir


def copy_shacl_shapes(ehds_dir: Path, out_dir: Path) -> int:
    """Copy exact Release 8 SHACL files needed for offline public/restricted/non-public checks."""
    shacl_out = out_dir / "shacl" / HEALTHDCAT_RELEASE
    for rel in SHACL_FILES:
        src = ehds_dir / rel
        dst = shacl_out / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    return len(SHACL_FILES)


def compile_eu_skos_index(ehds_dir: Path, out_dir: Path) -> int:
    """Compile the 19 official EU SKOS NAL files into a deterministic gzipped JSON lookup index."""
    concept_meta: dict[str, dict[str, set[str] | str | None]] = {}
    catalogue_dir = ehds_dir / "catalogue"

    for vf in VOCAB_FILES:
        tree = ET.parse(catalogue_dir / vf)
        root = tree.getroot()
        base = root.attrib.get(XML_BASE, "")
        base_join = (
            f"{base}/" if (base and not base.endswith("/") and not base.endswith("#")) else base
        )

        for elem in root:
            about = elem.attrib.get(RDF_ABOUT)
            if about is None and RDF_ID in elem.attrib:
                about = f"{base}#{elem.attrib[RDF_ID]}" if base else elem.attrib[RDF_ID]
            elif about is not None and base_join and not about.startswith("http"):
                about = urljoin(base_join, about)

            if not about:
                continue

            entry = concept_meta.setdefault(
                about, {"types": set(), "schemes": set(), "label": None}
            )
            types = entry["types"]
            schemes = entry["schemes"]
            assert isinstance(types, set) and isinstance(schemes, set)

            if elem.tag != RDF_DESCRIPTION and elem.tag.startswith("{"):
                ns_part, local_part = elem.tag[1:].split("}", 1)
                types.add(ns_part + local_part)

            for t in elem.findall(RDF_TYPE):
                r = t.attrib.get(RDF_RES)
                if r:
                    types.add(
                        urljoin(base_join, r) if base_join and not r.startswith("http") else r
                    )

            for ins in elem.findall(SKOS_INSCHEME):
                r = ins.attrib.get(RDF_RES)
                if r:
                    resolved = (
                        urljoin(base_join, r) if base_join and not r.startswith("http") else r
                    )
                    schemes.add(resolved)

            if not entry["label"]:
                labels = elem.findall(SKOS_PREFLABEL)
                en_lbl = next(
                    (lbl.text for lbl in labels if lbl.attrib.get(XML_LANG) == "en" and lbl.text),
                    None,
                )
                any_lbl = next((lbl.text for lbl in labels if lbl.text), None)
                entry["label"] = en_lbl or any_lbl

    serializable = {
        uri: {
            "types": sorted(meta["types"]),  # type: ignore[arg-type]
            "schemes": sorted(meta["schemes"]),  # type: ignore[arg-type]
            "label": meta["label"] or uri.rsplit("/", 1)[-1],
        }
        for uri, meta in sorted(concept_meta.items())
        if meta["schemes"] or meta["types"]
    }

    out_path = out_dir / "eu_skos_index.json.gz"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload_bytes = json.dumps(serializable, ensure_ascii=False, sort_keys=True).encode("utf-8")
    with (
        out_path.open("wb") as raw_fp,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw_fp, mtime=0) as gz_fp,
    ):
        gz_fp.write(payload_bytes)
    return len(serializable)


def compile_omop_fields(
    ohdsi_dir: Path,
    out_dir: Path,
    *,
    version_tag: str,
    table_csv: str,
    field_csv: str,
    out_json: str,
) -> tuple[int, int]:
    """Compile OMOP CDM table and field definitions into CSVW metadata JSON."""
    tables: dict[str, dict[str, object]] = {}

    with (ohdsi_dir / table_csv).open(encoding="utf-8") as fp:
        for row in csv.DictReader(fp):
            tname = row["cdmTableName"].strip().lower()
            desc = (row.get("tableDescription") or f"OMOP CDM v{version_tag} table {tname}").strip()
            tables[tname] = {"description": " ".join(desc.split()), "columns": []}

    field_count = 0
    with (ohdsi_dir / field_csv).open(encoding="utf-8") as fp:
        for row in csv.DictReader(fp):
            tname = row["cdmTableName"].strip().lower()
            fname = row["cdmFieldName"].strip().lower()
            raw_dt = row["cdmDatatype"].split("(", 1)[0].strip().lower()
            csvw_dt = OMOP_TO_CSVW_DATATYPE.get(raw_dt, "string")
            guidance = (row.get("userGuidance") or "").strip()
            desc = (
                " ".join(guidance.split())
                if guidance
                else f"OMOP CDM v{version_tag} field {tname}.{fname}"
            )
            is_req = row.get("isRequired", "").strip().lower() == "yes"
            table_entry = tables.setdefault(
                tname, {"description": f"OMOP CDM v{version_tag} table {tname}", "columns": []}
            )
            cols = table_entry["columns"]
            assert isinstance(cols, list)
            cols.append(
                {
                    "name": fname,
                    "csvw_datatype": csvw_dt,
                    "description": desc,
                    "is_required": is_req,
                }
            )
            field_count += 1

    out_path = out_dir / out_json
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as fp:
        json.dump(tables, fp, indent=2, ensure_ascii=False, sort_keys=True)
    return len(tables), field_count


def sync_demo_fixtures(examples_dir: Path, out_dir: Path) -> int:
    """Sync canonical `examples/` demo files into `resources/demo/` so wheel & repo match."""
    demo_out = out_dir / "demo"
    ares_dst = demo_out / "ares_export"
    if ares_dst.exists():
        shutil.rmtree(ares_dst)
    ares_dst.mkdir(parents=True, exist_ok=True)

    copied = 0
    for src_file in sorted((examples_dir / "demo_ares_export").iterdir()):
        if src_file.is_file():
            shutil.copy2(src_file, ares_dst / src_file.name)
            copied += 1

    shutil.copy2(examples_dir / "governance.hospital-es.yaml", demo_out / "governance.yaml")
    return copied + 1


def write_sources_lock(out_dir: Path) -> Path:
    """Write deterministic SHA-256 manifest of compiled resources and pinned upstream refs."""
    artifacts: dict[str, str] = {}
    for file_path in sorted(out_dir.rglob("*")):
        if not file_path.is_file() or file_path.name == "SOURCES_LOCK.json":
            continue
        rel = file_path.relative_to(out_dir).as_posix()
        artifacts[rel] = _sha256_file(file_path)

    lock_payload = {
        "upstream_sources": {
            "healthdcat_ap": {
                "repository": "https://code.europa.eu/HealthDataEU/HealthDCAT-AP",
                "release": HEALTHDCAT_RELEASE,
                "commit": HEALTHDCAT_COMMIT,
            },
            "ohdsi_cdm": {
                "repository": "https://github.com/OHDSI/CommonDataModel",
                "tags": OHDSI_CDM_TAGS,
            },
        },
        "compiled_artifacts_sha256": artifacts,
    }
    lock_path = out_dir / "SOURCES_LOCK.json"
    lock_path.write_text(
        json.dumps(lock_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return lock_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=DEFAULT_CACHE_DIR,
        help="Directory to cache downloaded pinned upstream HealthDCAT-AP and OHDSI files.",
    )
    parser.add_argument(
        "--ehds-dir",
        type=Path,
        default=None,
        help="Optional local path to HealthDCAT-AP ehds validator directory (skips download).",
    )
    parser.add_argument(
        "--ohdsi-dir",
        type=Path,
        default=None,
        help="Optional local path to OHDSI CDM CSV directory (skips download).",
    )
    parser.add_argument("--output-dir", type=Path, default=PKG_RESOURCES)
    args = parser.parse_args()

    if args.ehds_dir and args.ohdsi_dir:
        ehds_dir, ohdsi_dir = args.ehds_dir, args.ohdsi_dir
    else:
        ehds_dir, ohdsi_dir = ensure_upstream_cache(args.cache_dir)

    n_shacl = copy_shacl_shapes(ehds_dir, args.output_dir)
    n_skos = compile_eu_skos_index(ehds_dir, args.output_dir)
    n_t54, n_f54 = compile_omop_fields(
        ohdsi_dir,
        args.output_dir,
        version_tag="5.4",
        table_csv="OMOP_CDMv5.4_Table_Level.csv",
        field_csv="OMOP_CDMv5.4_Field_Level.csv",
        out_json="omop_cdm_v54_fields.json",
    )
    n_t53, n_f53 = compile_omop_fields(
        ohdsi_dir,
        args.output_dir,
        version_tag="5.3",
        table_csv="OMOP_CDMv5.3_Table_Level.csv",
        field_csv="OMOP_CDMv5.3_Field_Level.csv",
        out_json="omop_cdm_v53_fields.json",
    )
    n_demo = sync_demo_fixtures(EXAMPLES_DIR, args.output_dir)
    lock_path = write_sources_lock(args.output_dir)
    print(
        f"Compiled {n_shacl} SHACL files, {n_skos} EU SKOS concepts, "
        f"OMOP v5.4 ({n_t54} tables/{n_f54} fields), "
        f"OMOP v5.3 ({n_t53} tables/{n_f53} fields), "
        f"synced {n_demo} demo files, and wrote {lock_path.name}"
    )


if __name__ == "__main__":
    main()
