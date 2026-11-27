"""Canonical Pydantic models for Governance configuration and Layer-1 DatasetProfile."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

CountStatus = Literal[
    "rounded",
    "rounded_up_to_floor",
    "exact",
    "suppressed_small_cell",
    "not_available",
]
LocalizedText = str | dict[str, str]


def _validate_localized_field(value: LocalizedText | None, field_name: str) -> None:
    if value is None:
        return
    if isinstance(value, str):
        if not value.strip():
            raise ValueError(f"GovernanceConfig '{field_name}' cannot be blank.")
        return
    if not value:
        raise ValueError(
            f"GovernanceConfig '{field_name}' language dictionary must contain at least one entry."
        )
    for lang_tag, text_val in value.items():
        if not str(lang_tag).strip() or not str(text_val).strip():
            raise ValueError(
                f"GovernanceConfig '{field_name}' contains an empty language tag or text value."
            )


def resolve_primary_text(
    value: LocalizedText | None,
    default_lang: str,
    fallback: str = "",
) -> str:
    """Select the primary display string from a scalar or multilingual `lang -> text` mapping."""
    if value is None:
        return fallback
    if isinstance(value, str):
        return value
    if default_lang in value:
        return value[default_lang]
    if "en" in value:
        return value["en"]
    return next(iter(value.values()), fallback)


class SdcConfig(BaseModel):
    """Statistical Disclosure Control (SDC) policy applied during extraction."""

    min_cell_count: int = Field(default=10, ge=1)
    person_rounding: int = Field(default=100, ge=1)
    record_rounding: int = Field(default=1000, ge=1)
    age_lower_percentile: float = Field(default=0.10, ge=0.0, lt=0.5)
    age_upper_percentile: float = Field(default=0.90, gt=0.5, le=1.0)
    age_basis: Literal["entry", "observed_person_years"] = "entry"
    temporal_granularity: Literal["month", "year"] = "month"


class AgentConfig(BaseModel):
    """Organization/Agent metadata used for publisher, custodian, and HDAB."""

    name: str
    publisher_type: str | None = None
    email: str | None = None
    contact_page: str | None = None
    description: str | None = None

    @model_validator(mode="after")
    def _check_contact(self) -> AgentConfig:
        if not self.email and not self.contact_page:
            raise ValueError(
                f"Agent '{self.name}' must provide at least one of 'email' or 'contact_page'."
            )
        return self


class ContactVCardConfig(BaseModel):
    """Dataset technical contact point (mapped to vcard:Kind)."""

    fn: str
    email: str | None = None
    url: str | None = None

    @model_validator(mode="after")
    def _check_vcard_channel(self) -> ContactVCardConfig:
        if not self.email and not self.url:
            raise ValueError("ContactVCardConfig must provide at least one of 'email' or 'url'.")
        return self


class DistributionConfig(BaseModel):
    """Access distribution (HDAB portal, SPE endpoint, or EDC Data Asset URL)."""

    title: str
    description: str
    access_url: str
    format: str | None = None
    availability: str | None = None
    status: str | None = None
    license: str | None = None
    rights_statement: str | None = None


class GovernanceConfig(BaseModel):
    """Institutional, legal, and EHDS governance metadata provided via YAML."""

    dataset_uri_base: str
    identifier_prefix: str = "urn:omop"
    default_lang: str = "en"
    title: LocalizedText | None = None
    description: LocalizedText | None = None
    access_rights: Literal["NON_PUBLIC", "RESTRICTED", "PUBLIC"] = "NON_PUBLIC"
    applicable_legislation: list[str] = Field(
        default_factory=lambda: ["http://data.europa.eu/eli/reg/2025/327/oj"]
    )
    dataset_types: list[str] = Field(default_factory=list)
    health_categories: list[str] = Field(min_length=1)
    health_themes: list[str] = Field(default_factory=list)
    health_activities: list[str] = Field(default_factory=list)
    extra_coding_systems: list[str] = Field(default_factory=list)
    languages: list[str] = Field(default_factory=list)
    spatial: list[str] = Field(default_factory=list)
    publisher: AgentConfig
    custodian: AgentConfig | None = None
    hdab: AgentConfig
    contact_point: ContactVCardConfig
    catalog_publisher_type: str | None = None
    dataset_version: str | None = None
    provenance_note: str | None = None
    purpose: LocalizedText | None = None
    legal_basis_description: str | None = None
    population_coverage: LocalizedText | None = None
    keywords: list[str] = Field(default_factory=list)
    accrual_periodicity: str | None = None
    documentation_urls: list[str] = Field(default_factory=list)
    landing_page: str | None = None
    temporal_resolution: str | None = None
    is_referenced_by: list[str] = Field(default_factory=list)
    relations: list[str] = Field(default_factory=list)
    retention_start: date | None = None
    retention_end: date | None = None
    min_typical_age_override: int | None = Field(default=None, ge=0, le=120)
    max_typical_age_override: int | None = Field(default=None, ge=0, le=120)
    distributions: list[DistributionConfig] = Field(min_length=1)
    analytics_url: str | None = None
    sample_url: str | None = None
    sdc: SdcConfig = Field(default_factory=SdcConfig)

    @model_validator(mode="after")
    def _check_governance_requirements(self) -> GovernanceConfig:
        if not self.publisher.publisher_type or not self.publisher.publisher_type.strip():
            raise ValueError(
                "GovernanceConfig 'publisher.publisher_type' is required "
                "(e.g. 'inpatient-institute', 'university'; "
                "run 'omop2healthdcat vocab publisher-type')."
            )
        if self.access_rights == "NON_PUBLIC" and not self.dataset_types:
            raise ValueError(
                "GovernanceConfig 'dataset_types' requires at least one entry when "
                "access_rights is 'NON_PUBLIC' (e.g. ['STATISTICAL'] or ['SYNTHETIC_DATA']; "
                "run 'omop2healthdcat vocab dataset-type')."
            )
        if (
            self.min_typical_age_override is not None
            and self.max_typical_age_override is not None
            and self.min_typical_age_override > self.max_typical_age_override
        ):
            raise ValueError(
                "GovernanceConfig 'min_typical_age_override' cannot exceed "
                "'max_typical_age_override'."
            )
        for fname, fval in (
            ("title", self.title),
            ("description", self.description),
            ("purpose", self.purpose),
            ("population_coverage", self.population_coverage),
        ):
            _validate_localized_field(fval, fname)
        return self

    @classmethod
    def from_yaml(cls, path: Path) -> GovernanceConfig:
        """Load and validate governance configuration from a YAML file."""
        with path.open(encoding="utf-8") as fp:
            raw = yaml.safe_load(fp) or {}
        return cls.model_validate(raw)


class DqdSummary(BaseModel):
    """Summary extracted from OHDSI Data Quality Dashboard (dq-result.json)."""

    pct_passed: float | None = None
    total_checks: int | None = None
    passed_checks: int | None = None
    failed_checks: int | None = None
    dqd_version: str | None = None
    report_url: str | None = None


class SdcAuditTrace(BaseModel):
    """Non-disclosive audit metadata explaining SDC privacy transformations applied."""

    min_cell_count: int
    person_rounding: int
    record_rounding: int
    individuals_status: CountStatus = "not_available"
    records_status: CountStatus = "not_available"
    suppressed_tables: list[str] = Field(default_factory=list)
    upstream_censored_cells: int = 0
    age_method: str = "not_available"
    temporal_truncation: str = "not_available"


class DatasetProfile(BaseModel):
    """Canonical Layer-1 Intermediate Representation extracted from OMOP + Achilles + DQD."""

    cdm_source_name: str
    cdm_source_abbreviation: str
    cdm_holder: str | None = None
    source_description: str | None = None
    cdm_etl_reference: str | None = None
    source_documentation_reference: str | None = None
    source_release_date: date | None = None
    cdm_release_date: date | None = None
    cdm_version: str = "5.4"
    vocabulary_version: str | None = None
    number_of_unique_individuals: int | None = None
    number_of_records: int | None = None
    min_typical_age: int | None = None
    max_typical_age: int | None = None
    temporal_start: date | None = None
    temporal_end: date | None = None
    coding_systems: list[str] = Field(default_factory=list)
    populated_tables: list[str] = Field(default_factory=list)
    personal_data_types: list[str] = Field(default_factory=list)
    clinical_domains: list[str] = Field(default_factory=list)
    extraction_warnings: list[str] = Field(default_factory=list)
    dqd: DqdSummary | None = None
    sdc_audit: SdcAuditTrace | None = None
