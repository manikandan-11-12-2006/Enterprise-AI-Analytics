"""Valeo Ontology Studio integration package."""

from .cube_semantic_mapper import CubeSemanticMapper
from .ontology_config import (
    AUTOMOTIVE_ONTOLOGY_NS,
    CUBE_ANNOTATION_KEYS,
    DEFAULT_ONTOLOGY_FILENAME,
    DEFAULT_ONTOLOGY_PATH,
    ONTOLOGY_DATA_DIR,
    SUPPORTED_RDF_EXTENSIONS,
)
from .ontology_connector import (
    OntologyConnector,
    get_shared_ontology_connector,
    reset_shared_ontology_connector,
    set_shared_ontology_source,
)
from .ontology_loader import LoadedOntology, OntologyLoadError, detect_ontology_format, load_ontology
from .ontology_parser import (
    ParsedOntologySummary,
    extract_annotation_properties,
    extract_classes,
    extract_data_properties,
    extract_individuals,
    extract_namespaces,
    extract_object_properties,
    extract_relationships,
    parse_ontology,
)
from .ontology_query import OntologyQueryService
from .ontology_service import OntologyService
from .ontology_validator import (
    CubeMappingValidationResult,
    extract_cube_annotations_for_subject,
    validate_cube_mapping,
    validate_ontology_graph,
)

__all__ = [
    "AUTOMOTIVE_ONTOLOGY_NS",
    "CUBE_ANNOTATION_KEYS",
    "CubeMappingValidationResult",
    "CubeSemanticMapper",
    "DEFAULT_ONTOLOGY_FILENAME",
    "DEFAULT_ONTOLOGY_PATH",
    "LoadedOntology",
    "ONTOLOGY_DATA_DIR",
    "OntologyConnector",
    "get_shared_ontology_connector",
    "reset_shared_ontology_connector",
    "set_shared_ontology_source",
    "OntologyLoadError",
    "OntologyQueryService",
    "OntologyService",
    "ParsedOntologySummary",
    "SUPPORTED_RDF_EXTENSIONS",
    "detect_ontology_format",
    "extract_annotation_properties",
    "extract_classes",
    "extract_cube_annotations_for_subject",
    "extract_data_properties",
    "extract_individuals",
    "extract_namespaces",
    "extract_object_properties",
    "extract_relationships",
    "load_ontology",
    "parse_ontology",
    "validate_cube_mapping",
    "validate_ontology_graph",
]
