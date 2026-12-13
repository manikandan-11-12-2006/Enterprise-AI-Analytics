"""Semantic mapper from RDF/OWL ontology annotations to Cube Core metadata structures.

Note: Live Cube Core schema validation is intentionally pending and not
performed by this module.
"""

from __future__ import annotations

from typing import Any

from rdflib import Graph

from .ontology_query import OntologyQueryService


class CubeSemanticMapper:
    """Builds a Cube semantic catalog from ontology class and property annotations."""

    CUBE_SCHEMA_VALIDATION_STATUS = "pending"

    def __init__(self, graph: Graph) -> None:
        self.graph = graph
        self.query_service = OntologyQueryService(graph)
        self._catalog: dict[str, Any] | None = None

    def build_catalog(self, force_refresh: bool = False) -> dict[str, Any]:
        """Extract all Cube definitions, measures, dimensions, segments, and joins."""
        if self._catalog is not None and not force_refresh:
            return self._catalog

        class_entries = self.query_service.get_cube_annotated_classes()
        prop_entries = self.query_service.get_cube_annotated_properties()

        cubes: dict[str, dict[str, Any]] = {}

        def _ensure_cube(cube_name: str) -> dict[str, Any]:
            if cube_name not in cubes:
                cubes[cube_name] = {
                    "cube_name": cube_name,
                    "views": [],
                    "source_classes": [],
                    "measures": {},
                    "dimensions": {},
                    "segments": [],
                    "primary_keys": [],
                    "time_dimensions": [],
                    "supported_granularities": [],
                    "joins": [],
                    "security_context_keys": [],
                    "is_queryable": False,
                }
            return cubes[cube_name]

        for cls in class_entries:
            ann = cls["annotations"]
            cube_name = ann.get("cubeName")
            if not cube_name:
                continue
            cube = _ensure_cube(cube_name)

            if cls["name"] not in cube["source_classes"]:
                cube["source_classes"].append(cls["name"])

            view_name = ann.get("viewName")
            if view_name and view_name not in cube["views"]:
                cube["views"].append(view_name)

            pk = ann.get("primaryKey")
            if pk and pk not in cube["primary_keys"]:
                cube["primary_keys"].append(pk)

            if str(ann.get("isQueryable", "")).strip().lower() == "true":
                cube["is_queryable"] = True

            default_time = ann.get("defaultTimeDimension")
            if default_time and default_time not in cube["time_dimensions"]:
                cube["time_dimensions"].append(default_time)

            granularities = ann.get("supportedGranularities", "")
            for gran in str(granularities).split(","):
                g = gran.strip()
                if g and g not in cube["supported_granularities"]:
                    cube["supported_granularities"].append(g)

            seg = ann.get("segment")
            if seg:
                qualified_seg = f"{cube_name}.{seg}"
                if qualified_seg not in cube["segments"]:
                    cube["segments"].append(qualified_seg)

            sec_key = ann.get("securityContextKey")
            if sec_key and sec_key not in cube["security_context_keys"]:
                cube["security_context_keys"].append(sec_key)

            if ann.get("joinTargetCube"):
                join_entry = {
                    "source_cube": cube_name,
                    "source_class": cls["name"],
                    "target_cube": ann["joinTargetCube"],
                    "relationship": ann.get("joinRelationship", ""),
                    "join_key": ann.get("joinKey", ""),
                }
                if join_entry not in cube["joins"]:
                    cube["joins"].append(join_entry)

            # Class-level measure / dimension annotations
            if ann.get("measure"):
                m_name = ann["measure"]
                qualified = f"{cube_name}.{m_name}"
                cube["measures"].setdefault(
                    qualified,
                    {
                        "name": qualified,
                        "measure": m_name,
                        "aggregation_type": ann.get("aggregationType", ""),
                        "unit_format": ann.get("unitFormat", ""),
                        "source_class": cls["name"],
                        "source_uri": cls["uri"],
                    },
                )

            if ann.get("dimension"):
                d_name = ann["dimension"]
                qualified = f"{cube_name}.{d_name}"
                cube["dimensions"].setdefault(
                    qualified,
                    {
                        "name": qualified,
                        "dimension": d_name,
                        "dimension_type": ann.get("dimensionType", "string"),
                        "source_class": cls["name"],
                        "source_uri": cls["uri"],
                    },
                )

        # Merge DatatypeProperty-level Cube annotations
        for prop in prop_entries:
            ann = prop["annotations"]
            cube_name = ann.get("cubeName")
            if not cube_name:
                continue
            cube = _ensure_cube(cube_name)

            pk = ann.get("primaryKey")
            if pk and pk not in cube["primary_keys"]:
                cube["primary_keys"].append(pk)

            if ann.get("measure"):
                m_name = ann["measure"]
                qualified = f"{cube_name}.{m_name}"
                cube["measures"][qualified] = {
                    "name": qualified,
                    "measure": m_name,
                    "aggregation_type": ann.get("aggregationType", ""),
                    "unit_format": ann.get("unitFormat", ""),
                    "property_name": prop["name"],
                    "property_uri": prop["uri"],
                    "domain_class": prop.get("domain_name", ""),
                    "label": prop.get("label", prop["name"]),
                }

            if ann.get("dimension"):
                d_name = ann["dimension"]
                qualified = f"{cube_name}.{d_name}"
                dim_type = ann.get("dimensionType", "string")
                cube["dimensions"][qualified] = {
                    "name": qualified,
                    "dimension": d_name,
                    "dimension_type": dim_type,
                    "property_name": prop["name"],
                    "property_uri": prop["uri"],
                    "domain_class": prop.get("domain_name", ""),
                    "label": prop.get("label", prop["name"]),
                }
                if dim_type == "time" and d_name not in cube["time_dimensions"]:
                    cube["time_dimensions"].append(d_name)

        self._catalog = {
            "cube_count": len(cubes),
            "cube_schema_validation_status": self.CUBE_SCHEMA_VALIDATION_STATUS,
            "cubes": cubes,
        }
        return self._catalog

    def get_cube(self, cube_name: str) -> dict[str, Any] | None:
        """Return the semantic mapping for a specific Cube name (case-insensitive)."""
        catalog = self.build_catalog()
        for name, details in catalog["cubes"].items():
            if name.lower() == cube_name.strip().lower():
                return details
        return None

    def get_join_graph(self) -> list[dict[str, Any]]:
        """Return all cross-cube join definitions discovered in the ontology."""
        catalog = self.build_catalog()
        joins: list[dict[str, Any]] = []
        for cube in catalog["cubes"].values():
            joins.extend(cube["joins"])
        return joins

    def resolve_to_cube_members(self, term: str) -> dict[str, Any]:
        """Resolve a business term to matching ontology concepts and Cube semantic members."""
        resolved = self.query_service.resolve_business_term(term)
        catalog = self.build_catalog()
        mapped_concepts: list[dict[str, Any]] = []

        for match in resolved["matches"]:
            ann_map = {
                item["annotation_key"]: item["value"]
                for item in match.get("cube_annotations", [])
            }
            cube_name = ann_map.get("cubeName")
            cube_def = catalog["cubes"].get(cube_name) if cube_name else None

            mapped_concepts.append(
                {
                    "subject": match["subject"],
                    "label": match["label"],
                    "type": match["type"],
                    "cube_name": cube_name,
                    "direct_annotations": ann_map,
                    "cube_definition": cube_def,
                }
            )

        return {
            "query": term,
            "found": len(mapped_concepts) > 0,
            "match_count": len(mapped_concepts),
            "cube_schema_validation_status": self.CUBE_SCHEMA_VALIDATION_STATUS,
            "matches": mapped_concepts,
        }
