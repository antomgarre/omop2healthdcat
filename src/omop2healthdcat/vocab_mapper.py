"""Mapping from OHDSI OMOP vocabulary_id values to EU HealthDCAT-AP coding-system IRIs."""

from __future__ import annotations

from collections.abc import Iterable

CODING_SYSTEM_BASE = "https://hdeu-dcat.data.health.europa.eu/resource/authority/coding-system"

OMOP_VOCAB_TO_EU_CODE: dict[str, str] = {
    "snomed": "SNOMED-CT",
    "snomed ct": "SNOMED-CT",
    "snomed-ct": "SNOMED-CT",
    "loinc": "LOINC",
    "rxnorm": "RXNORM",
    "rxnorm extension": "RXNORM",
    "atc": "ATC",
    "icd10": "ICD-10",
    "icd-10": "ICD-10",
    "icd10cm": "ICD-10",
    "icd10gm": "ICD-10-NAT",
    "icd10es": "ICD-10-NAT",
    "cim10": "ICD-10-NAT",
    "icd10cn": "ICD-10-NAT",
    "kcd7": "ICD-10-NAT",
    "icd10-nat": "ICD-10-NAT",
    "icd-10-nat": "ICD-10-NAT",
    "icd11": "ICD-11",
    "icd-11": "ICD-11",
    "icd9cm": "ICD-9-CM",
    "icd-9-cm": "ICD-9-CM",
    "icd9proc": "ICD-9-CM",
    "icdo3": "ICD-O",
    "icd-o": "ICD-O",
    "ucum": "UCUM",
    "orphanet": "ORPHACODE",
    "orphacode": "ORPHACODE",
    "ordo": "ORDO",
    "mesh": "MESH",
    "meddra": "MEDDRA",
    "hpo": "HPO",
    "ncit": "NCIT",
    "cpt4": "PROC-CODES-NAT",
    "hcpcs": "PROC-CODES-NAT",
    "icd10pcs": "PROC-CODES-NAT",
    "opcs4": "PROC-CODES-NAT",
    "ccam": "PROC-CODES-NAT",
    "proc-codes-nat": "PROC-CODES-NAT",
    "ops": "OPS",
    "icpc2": "ICPC-2",
    "icpc-2": "ICPC-2",
    "icpc3": "ICPC-3",
    "icpc-3": "ICPC-3",
    "icf": "ICF",
    "ichi": "ICHI",
    "umls": "UMLS",
    "hgnc": "HGNC",
    "ema-spor": "EMA-SPOR",
    "edqm": "EDQM",
    "dicom": "DICOM-CT",
    "dicom-ct": "DICOM-CT",
    "gmdn": "GMDN",
    "emdn": "EMDN",
    "npu": "NPU",
    "whodrug": "WHODRUG",
    "ohdsi-vocab": "OHDSI-VOCAB",
}


def map_omop_vocabularies(vocab_ids: Iterable[str], include_ohdsi_vocab: bool = True) -> list[str]:
    """Map OHDSI vocabulary_id strings to deterministic, sorted EU coding-system IRIs."""
    codes: set[str] = set()
    if include_ohdsi_vocab:
        codes.add("OHDSI-VOCAB")

    for raw in vocab_ids:
        if not raw:
            continue
        key = raw.strip().lower()
        code = OMOP_VOCAB_TO_EU_CODE.get(key)
        if code:
            codes.add(code)

    return sorted(f"{CODING_SYSTEM_BASE}/{code}" for code in codes)
