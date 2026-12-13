"""Pydantic schemas for the EAA Ontology Library, Manual Import, and Studio Sync."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class OntologyVersionRecord(BaseModel):
    ontology_id: str
    version: int
    checksum_sha256: str
    original_filename: str
    original_format: str
    triple_count: int
    class_count: int
    individual_count: int
    object_property_count: int
    datatype_property_count: int
    validation_status: str
    cube_compatible: bool
    cube_compatibility_notes: str
    storage_location: str
    created_at: str


class OntologyRecord(BaseModel):
    ontology_id: str
    ontology_name: str
    ontology_iri: str
    description: str = ""
    source_type: Literal["default", "studio_sync", "manual_upload"]
    source_project_id: str | None = None
    original_filename: str
    original_format: str
    version: int
    checksum_sha256: str
    imported_at: str
    updated_at: str
    triple_count: int
    class_count: int
    individual_count: int
    object_property_count: int
    datatype_property_count: int
    validation_status: str
    sync_status: str
    is_active: bool
    is_protected: bool = False
    cube_compatible: bool = False
    cube_compatibility_notes: str = ""
    storage_location: str = ""


class OntologyImportResponse(BaseModel):
    status: Literal["imported", "duplicate_no_change"]
    ontology_id: str
    ontology_name: str
    version: int
    checksum_sha256: str
    triple_count: int
    class_count: int
    individual_count: int
    object_property_count: int
    datatype_property_count: int
    validation_status: str
    sync_status: str
    is_active: bool = False
    cube_compatible: bool = False
    cube_compatibility_notes: str = ""


class OntologySyncRequest(BaseModel):
    source_project_id: str = Field(..., min_length=1, max_length=128)
    ontology_name: str = Field(..., min_length=1, max_length=256)
    ontology_iri: str = Field(default="", max_length=512)
    description: str = Field(default="", max_length=2000)
    format: str = Field(default="turtle", max_length=32)
    filename: str = Field(default="ontology.ttl", max_length=256)
    content: str = Field(..., min_length=1)
    studio_updated_at: str | None = Field(default=None, max_length=64)


class OntologyLibraryListResponse(BaseModel):
    total_ontologies: int
    imported_count: int
    active_ontology_id: str
    latest_sync_status: str
    latest_sync_at: str | None = None
    ontologies: list[OntologyRecord]


class OntologyPreviewResponse(BaseModel):
    ontology_id: str
    ontology_name: str
    ontology_iri: str
    version: int
    detected_format: str
    triple_count: int
    class_count: int
    individual_count: int
    object_property_count: int
    datatype_property_count: int
    cube_compatible: bool
    cube_compatibility_notes: str
    namespaces: dict[str, str]
    classes: list[dict[str, Any]]
    individuals: list[dict[str, Any]]
    object_properties: list[dict[str, Any]]
    datatype_properties: list[dict[str, Any]]
    relationships: list[dict[str, Any]]
