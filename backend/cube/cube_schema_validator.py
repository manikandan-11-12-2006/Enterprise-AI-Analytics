"""Schema reconciliation and fail-closed query-member validation against live Cube `/meta`."""

from __future__ import annotations

from typing import Any


def parse_live_meta(meta_payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize a Cube Core `/cubejs-api/v1/meta` JSON response without inventing fields."""
    raw_cubes = meta_payload.get("cubes")
    if not isinstance(raw_cubes, list):
        return {"cubes": {}, "measures": {}, "dimensions": {}, "segments": {}}

    cubes: dict[str, dict[str, Any]] = {}
    measures: dict[str, dict[str, Any]] = {}
    dimensions: dict[str, dict[str, Any]] = {}
    segments: dict[str, dict[str, Any]] = {}

    for cube in raw_cubes:
        if not isinstance(cube, dict) or not cube.get("name"):
            continue
        cube_name = str(cube["name"])
        cube_measures: list[str] = []
        cube_dimensions: list[str] = []
        cube_segments: list[str] = []

        for m in cube.get("measures", []) or []:
            if isinstance(m, dict) and m.get("name"):
                m_name = str(m["name"])
                cube_measures.append(m_name)
                measures[m_name] = {
                    "name": m_name,
                    "type": str(m.get("type", "")),
                    "title": str(m.get("title", m_name)),
                    "cube": cube_name,
                }

        for d in cube.get("dimensions", []) or []:
            if isinstance(d, dict) and d.get("name"):
                d_name = str(d["name"])
                cube_dimensions.append(d_name)
                dimensions[d_name] = {
                    "name": d_name,
                    "type": str(d.get("type", "")),
                    "title": str(d.get("title", d_name)),
                    "cube": cube_name,
                }

        for s in cube.get("segments", []) or []:
            if isinstance(s, dict) and s.get("name"):
                s_name = str(s["name"])
                cube_segments.append(s_name)
                segments[s_name] = {
                    "name": s_name,
                    "title": str(s.get("title", s_name)),
                    "cube": cube_name,
                }

        cubes[cube_name] = {
            "name": cube_name,
            "title": str(cube.get("title", cube_name)),
            "measures": cube_measures,
            "dimensions": cube_dimensions,
            "segments": cube_segments,
        }

    return {
        "cubes": cubes,
        "measures": measures,
        "dimensions": dimensions,
        "segments": segments,
    }


class CubeSchemaValidator:
    """Reconciles ontology-proposed Cube mappings against live `/cubejs-api/v1/meta`."""

    SUPPORTED_GRANULARITIES: frozenset[str] = frozenset(
        {"second", "minute", "hour", "day", "week", "month", "quarter", "year"}
    )
    SUPPORTED_FILTER_OPERATORS: frozenset[str] = frozenset(
        {
            "equals",
            "notEquals",
            "contains",
            "notContains",
            "startsWith",
            "notStartsWith",
            "endsWith",
            "notEndsWith",
            "gt",
            "gte",
            "lt",
            "lte",
            "set",
            "notSet",
            "inDateRange",
            "notInDateRange",
            "beforeDate",
            "afterDate",
        }
    )

    @staticmethod
    def reconcile_with_ontology(
        ontology_catalog: dict[str, Any],
        meta_payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Compare ontology-derived Cubes against live Cube Core `/meta`."""
        live = parse_live_meta(meta_payload)
        ont_cubes = ontology_catalog.get("cubes", {})

        ont_cube_names = set(ont_cubes.keys())
        live_cube_names = set(live["cubes"].keys())

        matched_cubes = sorted(ont_cube_names & live_cube_names)
        missing_in_cube = sorted(ont_cube_names - live_cube_names)
        missing_in_ontology = sorted(live_cube_names - ont_cube_names)

        ont_measures = {
            m_name
            for c in ont_cubes.values()
            for m_name in c.get("measures", {}).keys()
        }
        ont_dimensions = {
            d_name
            for c in ont_cubes.values()
            for d_name in c.get("dimensions", {}).keys()
        }

        live_measure_names = set(live["measures"].keys())
        live_dimension_names = set(live["dimensions"].keys())

        verified_measures = sorted(ont_measures & live_measure_names)
        unverified_measures = sorted(ont_measures - live_measure_names)
        verified_dimensions = sorted(ont_dimensions & live_dimension_names)
        unverified_dimensions = sorted(ont_dimensions - live_dimension_names)

        if matched_cubes and not missing_in_cube and not unverified_measures and not unverified_dimensions:
            status = "verified"
        elif matched_cubes or verified_measures or verified_dimensions:
            status = "partial"
        else:
            status = "mismatch"

        return {
            "cube_schema_validation_status": status,
            "matched_cubes": matched_cubes,
            "missing_in_cube": missing_in_cube,
            "missing_in_ontology": missing_in_ontology,
            "verified_measures": verified_measures,
            "unverified_ontology_measures": unverified_measures,
            "verified_dimensions": verified_dimensions,
            "unverified_ontology_dimensions": unverified_dimensions,
            "live_catalog": live,
        }

    @classmethod
    def validate_query_members(
        cls,
        measures: list[str],
        dimensions: list[str] | None,
        meta_payload: dict[str, Any],
        segments: list[str] | None = None,
        time_dimension: str | None = None,
        granularity: str | None = None,
        filters: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Fail-closed validation ensuring every requested member, segment, time dimension, and filter is valid."""
        dims = dimensions or []
        segs = segments or []
        flt_list = filters or []

        live = parse_live_meta(meta_payload)
        live_measures = live["measures"]
        live_dimensions = live["dimensions"]
        live_segments = live["segments"]

        invalid_measures = [m for m in measures if m not in live_measures]
        invalid_dimensions = [d for d in dims if d not in live_dimensions]
        invalid_segments = [s for s in segs if s not in live_segments]
        unsupported = invalid_measures + invalid_dimensions + invalid_segments

        errors: list[str] = []
        if not measures:
            errors.append("At least one Cube measure is required.")
        if unsupported:
            errors.append(
                f"Unverified or unsupported live Cube member(s): {', '.join(unsupported)}."
            )

        if time_dimension:
            td_meta = live_dimensions.get(time_dimension)
            if td_meta is None:
                unsupported.append(time_dimension)
                errors.append(f"Unsupported time dimension: {time_dimension}.")
            elif td_meta.get("type") and td_meta.get("type") != "time":
                errors.append(
                    f"Dimension '{time_dimension}' has type '{td_meta.get('type')}', expected 'time'."
                )

        if granularity:
            if not time_dimension:
                errors.append("A time_dimension is required when granularity is specified.")
            elif granularity not in cls.SUPPORTED_GRANULARITIES:
                errors.append(
                    f"Unsupported granularity '{granularity}'. Allowed: {', '.join(sorted(cls.SUPPORTED_GRANULARITIES))}."
                )

        all_live_members = set(live_measures.keys()) | set(live_dimensions.keys())
        for idx, flt in enumerate(flt_list):
            if not isinstance(flt, dict):
                errors.append(f"Filter at index {idx} must be a structured object.")
                continue
            if "sql" in flt:
                errors.append("Raw SQL filters are not permitted.")
                continue
            member = flt.get("member")
            operator = flt.get("operator")
            if not member or member not in all_live_members:
                if member:
                    unsupported.append(str(member))
                errors.append(f"Unsupported filter member: {member!r}.")
            if not operator or operator not in cls.SUPPORTED_FILTER_OPERATORS:
                errors.append(f"Unsupported filter operator: {operator!r}.")

        approved = len(errors) == 0
        return {
            "approved": approved,
            "requested": {
                "measures": measures,
                "dimensions": dims,
                "segments": segs,
                "time_dimension": time_dimension,
                "granularity": granularity,
                "filters": flt_list,
            },
            "unsupported_members": unsupported,
            "errors": errors,
            "live_catalog": {
                "measures": live_measures,
                "dimensions": live_dimensions,
                "segments": live_segments,
            },
            "message": (
                "All requested members verified against live Cube /meta."
                if approved
                else " ".join(errors)
            ),
        }
