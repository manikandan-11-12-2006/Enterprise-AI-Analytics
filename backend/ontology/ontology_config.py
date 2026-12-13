"""Configuration constants for the Valeo Ontology integration layer."""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent.parent
ONTOLOGY_DATA_DIR: Path = PROJECT_ROOT / "data" / "ontology"
DEFAULT_ONTOLOGY_FILENAME: str = "automotive_enterprise_intelligence.ttl"
DEFAULT_ONTOLOGY_PATH: Path = ONTOLOGY_DATA_DIR / DEFAULT_ONTOLOGY_FILENAME
AUTOMOTIVE_ONTOLOGY_NS: str = "https://example.org/ontology/automotive-enterprise-intelligence#"

# Supported RDF file extensions mapped to candidate RDFLib formats
SUPPORTED_RDF_EXTENSIONS: dict[str, str] = {
    ".ttl": "turtle",
    ".turtle": "turtle",
    ".owl": "xml",
    ".rdf": "xml",
    ".xml": "xml",
    ".jsonld": "json-ld",
    ".json": "json",  # Inspected at load time to distinguish JSON-LD vs plain JSON
}

# Candidate Cube-related annotation local names to inspect in the ontology.
# Presence is never assumed; each property is discovered dynamically.
CUBE_ANNOTATION_KEYS: tuple[str, ...] = (
    "cubeName",
    "viewName",
    "primaryKey",
    "measure",
    "aggregationType",
    "unitFormat",
    "dimension",
    "dimensionType",
    "defaultTimeDimension",
    "supportedGranularities",
    "segment",
    "joinTargetCube",
    "joinRelationship",
    "joinKey",
    "securityContextKey",
    "isQueryable",
)
