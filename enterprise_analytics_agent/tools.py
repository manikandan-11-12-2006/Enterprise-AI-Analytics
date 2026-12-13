"""Custom tools for the Enterprise AI Analytics Agent.

Integrates the real RDFLib / SPARQL ontology service and CubeSemanticMapper
against `data/ontology/automotive_enterprise_intelligence.ttl` while keeping
the synthetic Cube Core execution layer (`query_cube`) and `mock_ontology_lookup`
available for backward compatibility.

Live Cube Core schema validation is currently pending.
No direct PostgreSQL connections are permitted.
"""

from __future__ import annotations

import contextvars
import math
import threading
from typing import Any

from backend.auth.authorization import authorize_cube_query
from backend.cube import CubeClient, CubeClientError, CubeSchemaValidator, load_cube_config
from backend.ontology import (
    CubeSemanticMapper,
    OntologyConnector,
    OntologyService,
    get_shared_ontology_connector,
)

# ---------------------------------------------------------------------------
# Mock Enterprise Ontology (RDFLib / SPARQL semantic layer stand-in)
# ---------------------------------------------------------------------------
ONTOLOGY_CONCEPTS: dict[str, dict[str, Any]] = {
    "revenue": {
        "uri": "http://enterprise.example.org/ontology#Revenue",
        "class": "FinancialMetric",
        "label": "Revenue",
        "description": "Total recognized sales revenue across completed orders.",
        "synonyms": ["revenue", "total revenue", "sales", "turnover", "income", "top line"],
        "relationships": [
            {"predicate": "measuredBy", "target": "Orders.totalRevenue"},
            {"predicate": "slicedBy", "target": "Orders.orderMonth"},
            {"predicate": "slicedBy", "target": "Orders.region"},
            {"predicate": "slicedBy", "target": "Orders.productName"},
        ],
        "cube_members": {
            "measures": ["Orders.totalRevenue"],
            "dimensions": ["Orders.orderMonth", "Orders.region", "Orders.productName"],
        },
    },
    "orders": {
        "uri": "http://enterprise.example.org/ontology#OrderCount",
        "class": "OperationalMetric",
        "label": "Order Count",
        "description": "Total number of completed customer orders.",
        "synonyms": ["orders", "order count", "transactions", "volume"],
        "relationships": [
            {"predicate": "measuredBy", "target": "Orders.orderCount"},
            {"predicate": "slicedBy", "target": "Orders.orderMonth"},
            {"predicate": "slicedBy", "target": "Orders.region"},
        ],
        "cube_members": {
            "measures": ["Orders.orderCount"],
            "dimensions": ["Orders.orderMonth", "Orders.region"],
        },
    },
    "units_sold": {
        "uri": "http://enterprise.example.org/ontology#UnitsSold",
        "class": "OperationalMetric",
        "label": "Units Sold",
        "description": "Total quantity of product units sold.",
        "synonyms": ["units", "units sold", "quantity", "items sold"],
        "relationships": [
            {"predicate": "measuredBy", "target": "Orders.unitsSold"},
            {"predicate": "slicedBy", "target": "Orders.productName"},
        ],
        "cube_members": {
            "measures": ["Orders.unitsSold"],
            "dimensions": ["Orders.productName", "Orders.region"],
        },
    },
    "product": {
        "uri": "http://enterprise.example.org/ontology#Product",
        "class": "BusinessDimension",
        "label": "Product",
        "description": "Enterprise product catalog item.",
        "synonyms": ["product", "products", "item", "sku", "line"],
        "relationships": [
            {"predicate": "mappedToDimension", "target": "Orders.productName"},
            {"predicate": "hasMeasure", "target": "Orders.totalRevenue"},
        ],
        "cube_members": {
            "measures": ["Orders.totalRevenue", "Orders.unitsSold"],
            "dimensions": ["Orders.productName"],
        },
    },
    "region": {
        "uri": "http://enterprise.example.org/ontology#Region",
        "class": "BusinessDimension",
        "label": "Region",
        "description": "Geographic sales territory.",
        "synonyms": ["region", "regions", "territory", "geography", "area", "market"],
        "relationships": [
            {"predicate": "mappedToDimension", "target": "Orders.region"},
            {"predicate": "hasMeasure", "target": "Orders.totalRevenue"},
        ],
        "cube_members": {
            "measures": ["Orders.totalRevenue", "Orders.orderCount"],
            "dimensions": ["Orders.region"],
        },
    },
    "month": {
        "uri": "http://enterprise.example.org/ontology#OrderMonth",
        "class": "TimeDimension",
        "label": "Order Month",
        "description": "Calendar month of order recognition (YYYY-MM).",
        "synonyms": ["month", "monthly", "trend", "over time", "time", "period"],
        "relationships": [
            {"predicate": "mappedToDimension", "target": "Orders.orderMonth"},
        ],
        "cube_members": {
            "measures": ["Orders.totalRevenue", "Orders.orderCount"],
            "dimensions": ["Orders.orderMonth"],
        },
    },
}

# ---------------------------------------------------------------------------
# Mock Cube Core Metadata Catalog
# ---------------------------------------------------------------------------
CUBE_SCHEMA: dict[str, dict[str, dict[str, str]]] = {
    "measures": {
        "Orders.totalRevenue": {
            "type": "number",
            "format": "currency_usd",
            "description": "Sum of recognized order revenue in USD.",
        },
        "Orders.orderCount": {
            "type": "number",
            "format": "integer",
            "description": "Count of completed orders.",
        },
        "Orders.unitsSold": {
            "type": "number",
            "format": "integer",
            "description": "Total units sold across orders.",
        },
    },
    "dimensions": {
        "Orders.productName": {
            "type": "string",
            "description": "Product name.",
        },
        "Orders.region": {
            "type": "string",
            "description": "Sales region (North America, Europe, APAC, LATAM).",
        },
        "Orders.orderMonth": {
            "type": "string",
            "description": "Month in YYYY-MM format.",
        },
    },
}

# ---------------------------------------------------------------------------
# Mock Trusted Backend Authorization Policy
# ---------------------------------------------------------------------------
ROLE_PERMISSIONS: dict[str, set[str]] = {
    "analyst": {
        "Orders.totalRevenue",
        "Orders.orderCount",
        "Orders.unitsSold",
        "Orders.productName",
        "Orders.region",
        "Orders.orderMonth",
    },
    "viewer": {
        "Orders.totalRevenue",
        "Orders.region",
        "Orders.orderMonth",
    },
}

# ---------------------------------------------------------------------------
# Synthetic Enterprise Order Facts (never connected to PostgreSQL)
# ---------------------------------------------------------------------------
SYNTHETIC_ORDERS: list[dict[str, Any]] = [
    {"orderMonth": "2026-01", "region": "North America", "productName": "Apex Cloud Suite", "totalRevenue": 185000, "orderCount": 42, "unitsSold": 120},
    {"orderMonth": "2026-01", "region": "Europe", "productName": "Apex Cloud Suite", "totalRevenue": 132000, "orderCount": 31, "unitsSold": 88},
    {"orderMonth": "2026-01", "region": "APAC", "productName": "Core Edge Gateway", "totalRevenue": 94000, "orderCount": 25, "unitsSold": 110},
    {"orderMonth": "2026-02", "region": "North America", "productName": "Apex Cloud Suite", "totalRevenue": 210000, "orderCount": 48, "unitsSold": 135},
    {"orderMonth": "2026-02", "region": "Europe", "productName": "DataPulse BI", "totalRevenue": 118000, "orderCount": 29, "unitsSold": 74},
    {"orderMonth": "2026-02", "region": "LATAM", "productName": "Core Edge Gateway", "totalRevenue": 62000, "orderCount": 18, "unitsSold": 70},
    {"orderMonth": "2026-03", "region": "North America", "productName": "DataPulse BI", "totalRevenue": 195000, "orderCount": 44, "unitsSold": 115},
    {"orderMonth": "2026-03", "region": "APAC", "productName": "Apex Cloud Suite", "totalRevenue": 164000, "orderCount": 37, "unitsSold": 102},
    {"orderMonth": "2026-03", "region": "Europe", "productName": "Core Edge Gateway", "totalRevenue": 141000, "orderCount": 33, "unitsSold": 145},
    {"orderMonth": "2026-04", "region": "North America", "productName": "Apex Cloud Suite", "totalRevenue": 240000, "orderCount": 54, "unitsSold": 152},
    {"orderMonth": "2026-04", "region": "Europe", "productName": "DataPulse BI", "totalRevenue": 156000, "orderCount": 36, "unitsSold": 95},
    {"orderMonth": "2026-04", "region": "APAC", "productName": "SecureVault IAM", "totalRevenue": 128000, "orderCount": 28, "unitsSold": 84},
    {"orderMonth": "2026-04", "region": "LATAM", "productName": "SecureVault IAM", "totalRevenue": 74000, "orderCount": 19, "unitsSold": 52},
]


_ONTOLOGY_CACHE: dict[str, Any] = {}
_ONTOLOGY_CACHE_LOCK = threading.RLock()

_STOP_WORDS: set[str] = {
    "a", "an", "all", "and", "are", "by", "for", "from", "how", "in", "is",
    "me", "of", "on", "or", "show", "the", "to", "total", "what", "which", "with",
}

_ENTERPRISE_TRACE_KEYWORDS: set[str] = {
    "aeb", "acc", "lka", "batch", "batches", "defect", "defects",
    "trace", "traceability", "warranty", "claim", "claims", "validation",
    "supplier", "suppliers", "plant", "adas", "feature", "features",
    "camera", "radar", "manufacturing", "production", "shipment", "revenue",
}

_DIAGNOSTIC_TRACE_KEYWORDS: set[str] = {
    "brake", "braking", "pedal", "pressure", "hydraulic", "master", "cylinder",
    "caliper", "abs", "ecu", "modulator", "fluid", "diagnostic", "hypothesis",
    "hypotheses", "reading", "readings", "scenario", "inspection", "vehicle",
    "wheel", "code", "codes", "fault", "failure", "sensor", "component", "components",
}

_TRACE_KEYWORDS: set[str] = _ENTERPRISE_TRACE_KEYWORDS | _DIAGNOSTIC_TRACE_KEYWORDS

CUBE_JOIN_BOUNDARIES: dict[str, list[str]] = {
    "verified_cube_joins": [
        "Production <-> Quality (on batchNumber)",
        "Production -> Product (on productID)",
        "Finance -> Product (on productID)",
        "Sales -> Product (on productID)",
        "ADASValidation -> Product (on productID)",
        "Warranty -> Product (on productID)",
    ],
    "ontology_only_relationships": [
        "Defect -> ElectronicComponent -> Supplier (affectsComponent / suppliedBy)",
        "Defect -> FailureMode -> ADASFeature -> ValidationTest (hasFailureMode / linkedToFeature / validatedBy)",
        "WarrantyClaim -> Customer (filedByCustomer)",
        "ProductionBatch -> ProductionLine -> ManufacturingPlant -> Country -> Region (producedOn / atPlant / locatedIn / inRegion)",
    ],
}


def _get_real_ontology_components() -> tuple[OntologyConnector, OntologyService, CubeSemanticMapper]:
    """Lazily load and cache the shared RDFLib connector, OntologyService, and CubeSemanticMapper."""
    with _ONTOLOGY_CACHE_LOCK:
        connector = get_shared_ontology_connector()
        if _ONTOLOGY_CACHE.get("connector") is not connector:
            loaded = connector.connect()
            service = OntologyService(loaded)
            mapper = CubeSemanticMapper(loaded.graph)
            _ONTOLOGY_CACHE["connector"] = connector
            _ONTOLOGY_CACHE["service"] = service
            _ONTOLOGY_CACHE["mapper"] = mapper
        return (
            _ONTOLOGY_CACHE["connector"],
            _ONTOLOGY_CACHE["service"],
            _ONTOLOGY_CACHE["mapper"],
        )


def mock_ontology_lookup(business_term: str) -> dict[str, Any]:
    """Fallback mock ontology lookup using in-memory ONTOLOGY_CONCEPTS.

    Kept available for backward compatibility and comparison testing.
    """
    query = (business_term or "").strip().lower()
    if not query:
        return {
            "found": False,
            "source": "mock_ontology",
            "query": business_term,
            "matches": [],
            "available_concepts": list(ONTOLOGY_CONCEPTS.keys()),
            "message": "Empty business term provided.",
        }

    matches: list[dict[str, Any]] = []
    for key, concept in ONTOLOGY_CONCEPTS.items():
        synonyms = [s.lower() for s in concept["synonyms"]]
        if (
            query == key
            or query in synonyms
            or any(syn in query or query in syn for syn in synonyms)
        ):
            matches.append(
                {
                    "concept_key": key,
                    "uri": concept["uri"],
                    "class": concept["class"],
                    "label": concept["label"],
                    "description": concept["description"],
                    "relationships": concept["relationships"],
                    "cube_members": concept["cube_members"],
                }
            )

    if not matches:
        return {
            "found": False,
            "source": "mock_ontology",
            "query": business_term,
            "matches": [],
            "available_concepts": [c["label"] for c in ONTOLOGY_CONCEPTS.values()],
            "message": (
                f"No ontology concept matched '{business_term}'. "
                "Do not invent metrics; inform the user or ask for clarification."
            ),
        }

    return {
        "found": True,
        "source": "mock_ontology",
        "query": business_term,
        "matches": matches,
        "message": f"Resolved '{business_term}' to {len(matches)} ontology concept(s).",
    }


def _get_active_ontology_info() -> dict[str, Any]:
    """Return metadata for the currently active ontology from the registry."""
    try:
        from backend.ontology_library import OntologyRegistry

        active = OntologyRegistry().get_active_ontology()
        if active:
            return {
                "ontology_id": active.get("ontology_id", "default-automotive"),
                "ontology_name": active.get("ontology_name", "Automotive Enterprise Intelligence Ontology"),
                "ontology_version": int(active.get("version") or 1),
                "validation_status": active.get("validation_status", "valid"),
                "cube_compatible": bool(active.get("cube_compatible", True)),
            }
    except Exception:
        pass
    return {
        "ontology_id": "default-automotive",
        "ontology_name": "Automotive Enterprise Intelligence Ontology",
        "ontology_version": 1,
        "validation_status": "valid",
        "cube_compatible": True,
    }


def _normalize_phrase(text: str) -> str:
    """Normalize whitespace, underscores, hyphens, and punctuation for deterministic phrase matching."""
    cleaned = " ".join((text or "").replace("_", " ").replace("-", " ").lower().split())
    return cleaned.strip(".,?!:;()[]\"'")


def _classify_and_rank_match(
    query: str,
    match: dict[str, Any],
    token_hits: int = 0,
) -> tuple[int, str, str, str, str]:
    """Classify a candidate match into deterministic tiers.

    Returns:
        (tier_rank, match_type, matched_field, relevance_category, explanation)
    """
    q_raw = (query or "").strip()
    q_low = q_raw.lower()
    q_norm = _normalize_phrase(q_raw)

    uri = str(match.get("subject") or match.get("uri") or "")
    local_name = uri.rsplit("#", 1)[-1].rsplit("/", 1)[-1]
    local_low = local_name.lower()
    local_norm = _normalize_phrase(local_name)

    label = str(match.get("label") or "")
    label_low = label.lower()
    label_norm = _normalize_phrase(label)

    comment = str(match.get("comment") or "")
    comment_norm = _normalize_phrase(comment)

    # 1. Exact IRI or exact local-name match
    if q_raw == uri or (q_low and q_low == local_low):
        field = "iri" if q_raw == uri else "local_name"
        return (
            1,
            "exact_match",
            field,
            "exact",
            f"Exact {field} match for '{q_raw}' -> '{local_name}'.",
        )

    # 2. Normalized phrase / local-name match (underscores/spaces/hyphens normalized)
    if q_norm and (q_norm == local_norm or q_norm in local_norm):
        return (
            2,
            "normalized_name_match",
            "local_name",
            "high",
            f"Normalized local-name match ('{q_norm}' in '{local_norm}').",
        )

    # 3. Label match (exact or normalized/substring)
    if q_low and (q_low == label_low or (q_norm and (q_norm == label_norm or q_norm in label_norm))):
        rel = "high" if q_norm == label_norm else "medium"
        return (
            3,
            "label_match",
            "rdfs:label",
            rel,
            f"Matched entity label '{label}'.",
        )

    # Multi-word token match in local name or label
    q_tokens = [t for t in q_norm.split() if t and t not in _STOP_WORDS]
    if q_tokens:
        if all(t in local_norm for t in q_tokens):
            return (
                2,
                "normalized_name_match",
                "local_name",
                "high",
                f"All query tokens matched normalized local name '{local_name}'.",
            )
        if all(t in label_norm for t in q_tokens):
            return (
                3,
                "label_match",
                "rdfs:label",
                "medium",
                f"All query tokens matched label '{label}'.",
            )
        if any(t in local_norm or t in label_norm for t in q_tokens):
            return (
                3,
                "label_match",
                "rdfs:label",
                "medium",
                f"Partial token match ({token_hits or 1} hit(s)) on name/label '{label or local_name}'.",
            )

    # 4. Description / comment match (lowest semantic tier)
    if q_norm and (q_norm in comment_norm or any(t in comment_norm for t in q_tokens)):
        return (
            4,
            "description_match",
            "rdfs:comment",
            "low",
            f"Matched only inside entity comment/description (weak match for '{q_raw}').",
        )

    return (
        4,
        "description_match",
        "rdfs:comment",
        "low",
        f"Matched via RDF text/description fallback for '{q_raw}'.",
    )


def ontology_lookup(
    business_term: str,
    include_traceability: bool = False,
) -> dict[str, Any]:
    """Search the real RDF/OWL enterprise ontology for concepts, Cube mappings, and traceability.

    Args:
        business_term: Natural-language business term or phrase (e.g., "total revenue",
            "production cost", "defect", "warranty claim", "validation test", "AEB").
        include_traceability: When True (or when traceability keywords appear), also
            returns cross-domain SPARQL and graph traceability across Manufacturing,
            Quality, Engineering, Supply Chain, and Finance/Warranty.

    Returns:
        Dictionary containing matched ontology concepts, Cube semantic mappings
        (with `cube_schema_validation_status="pending"` or `"ontology_only"`),
        optional cross-domain traceability, or an explicit not-found response.
    """
    query = (business_term or "").strip()
    _, service, mapper = _get_real_ontology_components()
    catalog = mapper.build_catalog()
    active_info = _get_active_ontology_info()
    schema_status = (
        mapper.CUBE_SCHEMA_VALIDATION_STATUS
        if (active_info["cube_compatible"] or catalog["cubes"])
        else "ontology_only"
    )
    sparql_queries_executed: list[str] = []

    if not query:
        return {
            "found": False,
            "source": "rdflib_ontology",
            "active_ontology_id": active_info["ontology_id"],
            "active_ontology_name": active_info["ontology_name"],
            "active_ontology_version": active_info["ontology_version"],
            "ontology_validation_status": active_info["validation_status"],
            "cube_compatible": active_info["cube_compatible"],
            "cube_schema_validation_status": schema_status,
            "matching_method": "tiered_sparql_resolution",
            "match_type": "no_match",
            "query": business_term,
            "retrieval_result_count": 0,
            "sparql_queries_executed": [],
            "matches": [],
            "available_cubes": list(catalog["cubes"].keys()),
            "message": "Empty business term provided.",
        }

    resolved = service.resolve_term(query, require_security_context=False)
    sparql_queries_executed.append("resolve_business_term")
    by_uri: dict[str, dict[str, Any]] = {}
    token_hits: dict[str, int] = {}

    for m in resolved["matches"]:
        uri = m["subject"]
        by_uri[uri] = m
        token_hits[uri] = token_hits.get(uri, 0) + 1

    if " " in query or "-" in query:
        normalized_query = query.replace(" ", "_").replace("-", "_")
        norm_res = service.resolve_term(normalized_query, require_security_context=False)
        for m in norm_res["matches"]:
            uri = m["subject"]
            by_uri.setdefault(uri, m)
            token_hits[uri] = token_hits.get(uri, 0) + 1

    # Multi-word fallback: tokenize meaningful terms if no direct or normalized phrase match
    if not by_uri:
        tokens = [
            tok.strip(".,?!:;()[]\"'")
            for tok in query.replace("_", " ").replace("-", " ").lower().split()
            if tok.strip(".,?!:;()[]\"'") and tok.strip(".,?!:;()[]\"'") not in _STOP_WORDS
        ]
        for tok in tokens:
            sub_res = service.resolve_term(tok, require_security_context=False)
            if not sub_res["matches"]:
                candidates = []
                if tok.endswith("es") and len(tok) > 4:
                    candidates.append(tok[:-2])
                if tok.endswith("s") and len(tok) > 3:
                    candidates.append(tok[:-1])
                for cand in candidates:
                    sub_res = service.resolve_term(cand, require_security_context=False)
                    if sub_res["matches"]:
                        break
            for m in sub_res["matches"]:
                uri = m["subject"]
                by_uri.setdefault(uri, m)
                token_hits[uri] = token_hits.get(uri, 0) + 1

    # Deterministic tiered ranking: exact_match > normalized_name_match > label_match > description_match
    ranked_pairs: list[tuple[tuple[int, int, str, str], dict[str, Any], tuple[int, str, str, str, str]]] = []
    for uri, m in by_uri.items():
        hits = token_hits.get(uri, 0)
        cls_info = _classify_and_rank_match(query, m, token_hits=hits)
        tier_rank = cls_info[0]
        sort_key = (tier_rank, -hits, str(m.get("label") or "").lower(), uri)
        ranked_pairs.append((sort_key, m, cls_info))
    ranked_pairs.sort(key=lambda item: item[0])
    matches = [item[1] for item in ranked_pairs]

    if not matches:
        return {
            "found": False,
            "source": "rdflib_ontology",
            "active_ontology_id": active_info["ontology_id"],
            "active_ontology_name": active_info["ontology_name"],
            "active_ontology_version": active_info["ontology_version"],
            "ontology_validation_status": active_info["validation_status"],
            "cube_compatible": active_info["cube_compatible"],
            "cube_schema_validation_status": schema_status,
            "matching_method": "tiered_sparql_resolution",
            "match_type": "no_match",
            "query": business_term,
            "retrieval_result_count": 0,
            "total_matches_available": 0,
            "results_truncated": False,
            "sparql_queries_executed": sparql_queries_executed,
            "matches": [],
            "available_cubes": list(catalog["cubes"].keys()),
            "message": (
                f"No ontology concept matched '{business_term}' in '{active_info['ontology_name']}'. "
                "Do not invent metrics or relationships; inform the user or ask for clarification."
            ),
        }

    enriched_matches: list[dict[str, Any]] = []
    for _, match, cls_info in ranked_pairs:
        tier_rank, match_type, matched_field, relevance_category, match_explanation = cls_info
        ann = match.get("cube_mapping", {}).get("annotations", {})
        cube_name = ann.get("cubeName")
        cube_def = catalog["cubes"].get(cube_name) if cube_name else None
        enriched_matches.append(
            {
                "uri": match["subject"],
                "name": match["subject"].rsplit("#", 1)[-1].rsplit("/", 1)[-1],
                "type": match.get("type", "").rsplit("#", 1)[-1],
                "label": match.get("label", ""),
                "comment": match.get("comment", ""),
                "rank_tier": tier_rank,
                "match_type": match_type,
                "matched_field": matched_field,
                "relevance_category": relevance_category,
                "match_explanation": match_explanation,
                "relationships": match.get("relationships", []),
                "data_properties": match.get("data_properties", {}),
                "cube_mapping": match.get("cube_mapping", {}),
                "cube_name": cube_name,
                "cube_definition": cube_def,
                "ontology_facts": {
                    "uri": match["subject"],
                    "name": match["subject"].rsplit("#", 1)[-1].rsplit("/", 1)[-1],
                    "type": match.get("type", "").rsplit("#", 1)[-1],
                    "label": match.get("label", ""),
                    "comment": match.get("comment", ""),
                    "relationships": match.get("relationships", []),
                    "data_properties": match.get("data_properties", {}),
                },
                "proposed_cube_mapping": {
                    "cube_name": cube_name,
                    "cube_schema_validation_status": schema_status,
                    "annotations": ann,
                    "cube_definition": cube_def,
                },
            }
        )

    lower_tokens = {
        tok.strip(".,?!:;()[]\"'")
        for tok in query.replace("_", " ").replace("-", " ").lower().split()
    }
    has_enterprise_intent = bool(lower_tokens & _ENTERPRISE_TRACE_KEYWORDS)
    has_diagnostic_intent = bool(lower_tokens & _DIAGNOSTIC_TRACE_KEYWORDS)
    has_cube_mappings = len(catalog["cubes"]) > 0
    is_braking_ontology = (not has_cube_mappings) and ("braking" in active_info["ontology_name"].lower())
    should_run_enterprise_trace = (
        has_enterprise_intent
        or has_cube_mappings
    )
    should_run_graph_trace = include_traceability or has_enterprise_intent or has_diagnostic_intent

    cross_domain_trace: dict[str, Any] | None = None
    hypothesis_evidence: list[dict[str, Any]] = []
    if should_run_graph_trace:
        connector, _, _ = _get_real_ontology_components()
        qs = connector.query_service
        filter_arg: str | None = None
        if "aeb" in lower_tokens:
            filter_arg = "AEB"
        elif "acc" in lower_tokens:
            filter_arg = "ACC"
        elif "lka" in lower_tokens:
            filter_arg = "LKA"

        sparql_rows: list[dict[str, str]] = []
        if should_run_enterprise_trace:
            sparql_rows = qs.query_manufacturing_to_warranty_trace(filter_arg)
            sparql_queries_executed.append("query_manufacturing_to_warranty_trace")

            # Targeted filtering for specific warranty, supplier, defect, or component terms
            meaningful_trace_tokens = [
                t for t in lower_tokens
                if t and t not in _STOP_WORDS and len(t) >= 3 and t not in {"trace", "traceability"}
            ]
            if meaningful_trace_tokens and len(sparql_rows) > 1 and filter_arg is None:
                filtered_rows = [
                    row
                    for row in sparql_rows
                    if any(
                        tok in " ".join(str(v).lower() for v in row.values() if v)
                        for tok in meaningful_trace_tokens
                    )
                ]
                if filtered_rows:
                    sparql_rows = filtered_rows

        if is_braking_ontology or has_diagnostic_intent:
            hypothesis_evidence = qs.query_braking_diagnostic_evidence()
            if hypothesis_evidence:
                sparql_queries_executed.append("query_braking_diagnostic_evidence")
            scenario_evidence = qs.query_scenario_evidence()
            if scenario_evidence:
                sparql_queries_executed.append("query_scenario_evidence")
        else:
            scenario_evidence = []

        # Pick a representative individual for controlled graph traversal
        ind_match = next(
            (m["name"] for m in enriched_matches if m.get("type") == "NamedIndividual"),
            None,
        )
        if not ind_match and filter_arg == "AEB":
            ind_match = "Batch_AEB_2026_01"
        elif not ind_match and filter_arg == "ACC":
            ind_match = "Batch_ACC_2026_02"
        elif not ind_match and sparql_rows:
            first_row = sparql_rows[0]
            for key in ("warrantyClaim", "defect", "supplier", "batch"):
                if first_row.get(key):
                    ind_match = first_row[key].rsplit("#", 1)[-1]
                    break
        graph_trace = (
            qs.trace_cross_domain_chain(ind_match, max_depth=3, max_nodes=40, max_edges=60)
            if ind_match
            else None
        )
        if graph_trace is not None:
            sparql_queries_executed.append("trace_cross_domain_chain")
        cross_domain_trace = {
            "sparql_trace_count": len(sparql_rows),
            "sparql_trace_rows": sparql_rows,
            "graph_trace": graph_trace,
            "cube_join_boundaries": CUBE_JOIN_BOUNDARIES,
        }

    # Classify unique relevant entities from matches, triples, and traversed nodes
    classes_set: set[str] = set()
    individuals_set: set[str] = set()
    sensors_set: set[str] = set()
    readings_set: set[str] = set()
    codes_set: set[str] = set()
    hypotheses_set: set[str] = set()
    components_set: set[str] = set()

    def _classify_entity(name: str, rdf_types: list[str]) -> None:
        if not name:
            return
        type_str = " ".join(rdf_types).lower()
        if "class" in type_str and "namedindividual" not in type_str:
            classes_set.add(name)
            return
        if rdf_types:
            individuals_set.add(name)
        if "sensor" in type_str and "reading" not in type_str:
            sensors_set.add(name)
        elif "reading" in type_str:
            readings_set.add(name)
        elif "diagnostic_code" in type_str or "code" in type_str:
            codes_set.add(name)
        elif "hypothesis" in type_str:
            hypotheses_set.add(name)
        elif "component" in type_str or "unit" in type_str or "system" in type_str:
            components_set.add(name)

    for m in enriched_matches:
        _classify_entity(m.get("name", ""), [m.get("type", "")])
    if cross_domain_trace and cross_domain_trace.get("graph_trace"):
        for node in cross_domain_trace["graph_trace"].get("nodes", []):
            node_types = list(node.get("types") or [])
            classes_set.update(t for t in node_types if t)
            _classify_entity(node.get("name", ""), node_types + ["NamedIndividual"])
    for hyp in hypothesis_evidence:
        _classify_entity(hyp.get("hypothesis_id", ""), ["Fault_Hypothesis", "NamedIndividual"])
        for r_name in hyp.get("supported_by_readings", []):
            if r_name and r_name != "unavailable":
                _classify_entity(r_name, ["Sensor_Reading", "NamedIndividual"])
        for c_name in hyp.get("requires_inspection_components", []):
            if c_name and c_name != "unavailable":
                _classify_entity(c_name, ["Brake_Component", "NamedIndividual"])
        for code_val in hyp.get("diagnostic_codes", []):
            if code_val and code_val != "unavailable":
                _classify_entity(code_val, ["Diagnostic_Code", "NamedIndividual"])

    unique_entities = sorted(classes_set | individuals_set)
    extracted_entities = {
        "unique_entity_count": len(unique_entities),
        "ontology_classes": sorted(classes_set),
        "named_individuals": sorted(individuals_set),
        "sensors": sorted(sensors_set),
        "readings": sorted(readings_set),
        "diagnostic_codes": sorted(codes_set),
        "fault_hypotheses": sorted(hypotheses_set),
        "components": sorted(components_set),
    }

    max_matches = 25
    total_matches_found = len(enriched_matches)
    truncated_matches = total_matches_found > max_matches
    if truncated_matches:
        enriched_matches = enriched_matches[:max_matches]

    result: dict[str, Any] = {
        "found": True,
        "source": "rdflib_ontology",
        "active_ontology_id": active_info["ontology_id"],
        "active_ontology_name": active_info["ontology_name"],
        "active_ontology_version": active_info["ontology_version"],
        "ontology_validation_status": active_info["validation_status"],
        "cube_compatible": active_info["cube_compatible"],
        "cube_schema_validation_status": schema_status,
        "matching_method": "tiered_sparql_resolution",
        "top_match_type": enriched_matches[0]["match_type"] if enriched_matches else "no_match",
        "query": business_term,
        "match_count": len(enriched_matches),
        "total_matches_available": total_matches_found,
        "results_truncated": truncated_matches,
        "retrieval_result_count": len(unique_entities) or len(enriched_matches),
        "sparql_queries_executed": sparql_queries_executed,
        "extracted_entities": extracted_entities,
        "hypothesis_evidence": hypothesis_evidence,
        "scenario_evidence": locals().get("scenario_evidence", []),
        "matches": enriched_matches,
        "available_cubes": list(catalog["cubes"].keys()),
        "message": (
            f"Resolved '{business_term}' to {total_matches_found} ontology concept(s) "
            f"and {len(unique_entities)} unique entities from '{active_info['ontology_name']}'."
        ),
    }
    if cross_domain_trace is not None:
        result["cross_domain_trace"] = cross_domain_trace
    return result


_ACTIVE_CUBE_CLIENT: CubeClient | None = None

# Request-scoped backend-verified user identity (never populated from frontend claims).
_BACKEND_USER_ID: contextvars.ContextVar[str] = contextvars.ContextVar(
    "backend_user_id", default="default_user"
)
_BACKEND_USER_CLAIMS: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "backend_user_claims", default=None
)


def set_backend_user_id(user_id: str) -> contextvars.Token[str]:
    """Bind a backend-verified user_id to the current async/thread execution context."""
    return _BACKEND_USER_ID.set(user_id or "default_user")


def reset_backend_user_id(token: contextvars.Token[str]) -> None:
    """Restore the previous backend user_id context after request completion."""
    _BACKEND_USER_ID.reset(token)


def get_backend_user_id() -> str:
    """Return the current backend-verified user_id."""
    return _BACKEND_USER_ID.get()


def set_backend_user_claims(claims: dict[str, Any] | None) -> contextvars.Token[dict[str, Any] | None]:
    """Bind backend-verified OIDC role/plant claims to the current execution context."""
    return _BACKEND_USER_CLAIMS.set(claims)


def reset_backend_user_claims(token: contextvars.Token[dict[str, Any] | None]) -> None:
    """Restore the previous backend user claims context after request completion."""
    _BACKEND_USER_CLAIMS.reset(token)


def get_backend_user_claims() -> dict[str, Any] | None:
    """Return the current backend-verified OIDC role/plant claims, if any."""
    return _BACKEND_USER_CLAIMS.get()


def set_cube_client(client: CubeClient | None) -> None:
    """Override the active CubeClient (primarily for mocked Cube API testing)."""
    global _ACTIVE_CUBE_CLIENT
    _ACTIVE_CUBE_CLIENT = client


def _get_cube_client() -> CubeClient:
    """Return the injected CubeClient or build one from current environment config."""
    if _ACTIVE_CUBE_CLIENT is not None:
        return _ACTIVE_CUBE_CLIENT
    return CubeClient(load_cube_config())


def cube_metadata_lookup(
    measures: list[str] | None = None,
    dimensions: list[str] | None = None,
    segments: list[str] | None = None,
    time_dimension: str | None = None,
    granularity: str | None = None,
    filters: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Retrieve Cube metadata and validate requested measures, dimensions, segments, time dimensions, and filters."""
    requested_measures = measures or []
    requested_dimensions = dimensions or []
    requested_segments = segments or []
    requested_filters = filters or []

    _, _, mapper = _get_real_ontology_components()
    ontology_catalog = mapper.build_catalog()
    client = _get_cube_client()

    if client.config.execution_mode == "live":
        try:
            live_meta = client.get_meta(
                user_id=get_backend_user_id(),
                verified_claims=get_backend_user_claims(),
            )
        except CubeClientError as exc:
            return {
                "valid": False,
                "error_code": "CUBE_CORE_UNAVAILABLE",
                "requested": {
                    "measures": requested_measures,
                    "dimensions": requested_dimensions,
                    "segments": requested_segments,
                    "time_dimension": time_dimension,
                    "granularity": granularity,
                },
                "unsupported_members": requested_measures + requested_dimensions + requested_segments,
                "supported_catalog": {"measures": {}, "dimensions": {}, "segments": {}},
                "cube_schema_validation_status": "error",
                "ontology_cubes": list(ontology_catalog["cubes"].keys()),
                "proposed_ontology_catalog": ontology_catalog["cubes"],
                "execution_backend": "live_cube_core",
                "execution_status": "metadata_validation_failed",
                "query_executed": False,
                "next_step": "Cube Core metadata is unavailable; report the error without calling query_cube or inventing rows.",
                "message": f"Live Cube Core metadata unavailable (fail-closed): {exc}",
            }

        reconciliation = CubeSchemaValidator.reconcile_with_ontology(
            ontology_catalog, live_meta
        )
        member_check = CubeSchemaValidator.validate_query_members(
            requested_measures,
            requested_dimensions,
            live_meta,
            segments=requested_segments,
            time_dimension=time_dimension,
            granularity=granularity,
            filters=requested_filters,
        )
        is_discovery = (
            not requested_measures
            and not requested_dimensions
            and not requested_segments
            and not time_dimension
            and not requested_filters
        )
        valid = True if is_discovery else member_check["approved"]

        return {
            "valid": valid,
            "requested": member_check["requested"],
            "unsupported_members": [] if is_discovery else member_check["unsupported_members"],
            "supported_catalog": member_check["live_catalog"],
            "cube_schema_validation_status": reconciliation["cube_schema_validation_status"],
            "schema_reconciliation": {
                "matched_cubes": reconciliation["matched_cubes"],
                "missing_in_cube": reconciliation["missing_in_cube"],
                "missing_in_ontology": reconciliation["missing_in_ontology"],
                "verified_measures": reconciliation["verified_measures"],
                "unverified_ontology_measures": reconciliation["unverified_ontology_measures"],
                "verified_dimensions": reconciliation["verified_dimensions"],
                "unverified_ontology_dimensions": reconciliation["unverified_ontology_dimensions"],
            },
            "ontology_cubes": list(ontology_catalog["cubes"].keys()),
            "proposed_ontology_catalog": ontology_catalog["cubes"],
            "execution_backend": "live_cube_core",
            "execution_status": (
                "metadata_validated_only_not_executed" if valid else "metadata_validation_failed"
            ),
            "query_executed": False,
            "next_step": (
                "No data rows were queried yet. Call query_cube(...) with verified members, then result_formatter(...) to retrieve and format actual analytical data."
                if valid
                else "Unsupported or invalid members requested. Do not call query_cube with invalid members; inform the user."
            ),
            "message": (
                "Live Cube Core metadata retrieved (schema metadata only; no query executed)."
                if is_discovery
                else member_check["message"]
            ),
        }

    supported_measures = CUBE_SCHEMA["measures"]
    supported_dimensions = CUBE_SCHEMA["dimensions"]

    invalid_measures = [m for m in requested_measures if m not in supported_measures]
    invalid_dimensions = [d for d in requested_dimensions if d not in supported_dimensions]
    unsupported = invalid_measures + invalid_dimensions

    valid = len(unsupported) == 0 and (len(requested_measures) > 0 or len(requested_dimensions) > 0)
    if not requested_measures and not requested_dimensions:
        valid = True  # Catalog discovery mode

    return {
        "valid": valid,
        "requested": {
            "measures": requested_measures,
            "dimensions": requested_dimensions,
        },
        "unsupported_members": unsupported,
        "supported_catalog": {
            "measures": supported_measures,
            "dimensions": supported_dimensions,
        },
        "cube_schema_validation_status": ontology_catalog["cube_schema_validation_status"],
        "ontology_cubes": list(ontology_catalog["cubes"].keys()),
        "proposed_ontology_catalog": ontology_catalog["cubes"],
        "execution_backend": "synthetic_cube_core",
        "execution_status": (
            "metadata_validated_only_not_executed" if valid else "metadata_validation_failed"
        ),
        "query_executed": False,
        "next_step": (
            "No data rows were queried yet. Call query_cube(...) with verified members, then result_formatter(...) to retrieve and format actual analytical data."
            if valid
            else "Unsupported members requested. Inform the user without inventing metrics."
        ),
        "message": (
            "All requested Cube members are valid (metadata only; no query executed)."
            if not unsupported
            else f"Unsupported Cube member(s): {', '.join(unsupported)}. Query rejected."
        ),
    }


def _authorize_cube_request(
    members: list[str],
    user_role: str = "analyst",
) -> tuple[bool, list[str]]:
    """Simulate trusted backend authorization check before Cube execution."""
    allowed = ROLE_PERMISSIONS.get(user_role.lower(), set())
    denied = [m for m in members if m not in allowed]
    return len(denied) == 0, denied


def query_cube(
    measures: list[str],
    dimensions: list[str] | None = None,
    segments: list[str] | None = None,
    time_dimension: str | None = None,
    granularity: str | None = None,
    filters: list[dict[str, Any]] | None = None,
    order_by_measure: str | None = None,
    descending: bool = True,
    limit: int | None = None,
    user_role: str = "analyst",
) -> dict[str, Any]:
    """Validate authorization and execute a structured query against Cube Core (or synthetic fallback)."""
    dims = dimensions or []
    segs = segments or []
    flt_list = filters or []
    if not measures:
        return {
            "status": "error",
            "authorized": False,
            "error_code": "INVALID_QUERY",
            "cube_schema_validation_status": "error",
            "message": "At least one Cube measure is required.",
            "rows": [],
        }

    # Step 1: Centralized RBAC + ABAC authorization for BOTH live and synthetic paths.
    # Caller-supplied `user_role` is strictly ignored; identity comes from backend ContextVars.
    auth_decision = authorize_cube_query(
        user_id=get_backend_user_id(),
        verified_claims=get_backend_user_claims(),
        measures=measures,
        dimensions=dims,
        segments=segs,
        time_dimension=time_dimension,
        filters=flt_list,
        order_by_measure=order_by_measure,
    )
    if not auth_decision.allowed and not auth_decision.unknown_members:
        return {
            "status": "forbidden",
            "authorized": False,
            "error_code": "AUTHORIZATION_DENIED",
            "denied_members": auth_decision.denied_members,
            "denied_domains": auth_decision.denied_domains,
            "authorization": auth_decision.to_audit_metadata(),
            "cube_schema_validation_status": "rejected",
            "message": auth_decision.reason,
            "rows": [],
        }

    # Step 2: Validate Cube metadata
    validation = cube_metadata_lookup(
        measures=measures,
        dimensions=dims,
        segments=segs,
        time_dimension=time_dimension,
        granularity=granularity,
        filters=flt_list,
    )
    if not validation["valid"]:
        if validation.get("error_code") == "CUBE_CORE_UNAVAILABLE":
            return {
                "status": "error",
                "authorized": False,
                "error_code": "CUBE_CORE_UNAVAILABLE",
                "data_source": "live_cube_core_unavailable",
                "cube_schema_validation_status": "error",
                "message": validation["message"],
                "rows": [],
            }
        return {
            "status": "rejected",
            "authorized": False,
            "error_code": "UNSUPPORTED_MEMBERS",
            "unsupported_members": validation["unsupported_members"],
            "cube_schema_validation_status": "rejected",
            "message": validation["message"],
            "rows": [],
        }

    if not auth_decision.allowed:
        return {
            "status": "forbidden",
            "authorized": False,
            "error_code": "AUTHORIZATION_DENIED",
            "denied_members": auth_decision.denied_members,
            "denied_domains": auth_decision.denied_domains,
            "authorization": auth_decision.to_audit_metadata(),
            "cube_schema_validation_status": "rejected",
            "message": auth_decision.reason,
            "rows": [],
        }

    client = _get_cube_client()
    if client.config.execution_mode == "live":
        # Live mode: strictly use backend-verified ContextVar user_id; never trust caller role/claims.
        backend_user_id = get_backend_user_id()
        cube_query: dict[str, Any] = {
            "measures": measures,
            "dimensions": dims,
        }
        if segs:
            cube_query["segments"] = segs
        if time_dimension:
            td_entry: dict[str, Any] = {"dimension": time_dimension}
            if granularity:
                td_entry["granularity"] = granularity
            cube_query["timeDimensions"] = [td_entry]
        if flt_list:
            cube_query["filters"] = flt_list
        if order_by_measure and order_by_measure in measures:
            cube_query["order"] = {order_by_measure: "desc" if descending else "asc"}
        if limit is not None and limit > 0:
            cube_query["limit"] = limit

        try:
            live_resp = client.load(
                cube_query,
                user_id=backend_user_id,
                verified_claims=get_backend_user_claims(),
            )
        except CubeClientError as exc:
            return {
                "status": "error",
                "authorized": False,
                "error_code": "CUBE_CORE_UNAVAILABLE",
                "data_source": "live_cube_core_unavailable",
                "cube_schema_validation_status": "error",
                "message": f"Live Cube Core query failed (fail-closed): {exc}",
                "rows": [],
            }

        rows = list(live_resp.get("data", []))
        return {
            "status": "success",
            "authorized": True,
            "authorization": auth_decision.to_audit_metadata(),
            "data_source": "live_cube_core",
            "cube_schema_validation_status": validation.get(
                "cube_schema_validation_status", "verified"
            ),
            "query": {
                "measures": measures,
                "dimensions": dims,
                "segments": segs,
                "time_dimension": time_dimension,
                "granularity": granularity,
                "filters": flt_list,
                "order_by_measure": order_by_measure,
                "descending": descending,
                "limit": limit,
            },
            "row_count": len(rows),
            "rows": rows,
        }

    # Step 3: Aggregate synthetic data by requested dimensions (already authorized in Step 2)
    grouped: dict[tuple[Any, ...], dict[str, Any]] = {}
    dim_fields = [d.split(".", 1)[1] for d in dims]
    measure_fields = [m.split(".", 1)[1] for m in measures]

    for record in SYNTHETIC_ORDERS:
        group_key = tuple(record[field] for field in dim_fields)
        if group_key not in grouped:
            row = {d: record[field] for d, field in zip(dims, dim_fields)}
            for m in measures:
                row[m] = 0
            grouped[group_key] = row
        for m, field in zip(measures, measure_fields):
            grouped[group_key][m] += record[field]

    rows = list(grouped.values())

    # Step 4: Sort rows
    if order_by_measure and order_by_measure in measures:
        rows.sort(key=lambda r: r[order_by_measure], reverse=descending)
    elif dims == ["Orders.orderMonth"]:
        rows.sort(key=lambda r: r["Orders.orderMonth"])
    elif len(measures) == 1 and dims:
        rows.sort(key=lambda r: r[measures[0]], reverse=descending)

    if limit is not None and limit > 0:
        rows = rows[:limit]

    return {
        "status": "success",
        "authorized": True,
        "authorization": auth_decision.to_audit_metadata(),
        "data_source": "synthetic_cube_core",
        "cube_schema_validation_status": "pending",
        "query": {
            "measures": measures,
            "dimensions": dims,
            "order_by_measure": order_by_measure,
            "descending": descending,
            "limit": limit,
        },
        "row_count": len(rows),
        "rows": rows,
    }


def _to_number(value: Any) -> float | None:
    """Coerce int, float, or numeric string to float; return None for null/invalid values."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(float(value)) else None
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "")
        if not cleaned:
            return None
        try:
            parsed = float(cleaned)
            return parsed if math.isfinite(parsed) else None
        except ValueError:
            return None
    return None


def _format_number(value: float | None) -> str:
    """Format integers without decimals and preserve decimals when present."""
    if value is None:
        return "N/A"
    if value.is_integer():
        return f"{int(value):,}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _infer_measure_unit(measure_name: str) -> str:
    """Infer coarse unit category so incompatible units are never divided into misleading ratios."""
    lower = measure_name.lower()
    if any(tok in lower for tok in ("cost", "revenue", "amount", "warranty")):
        return "currency"
    if "rate" in lower:
        return "percent"
    if "rating" in lower:
        return "rating"
    if any(tok in lower for tok in ("quantity", "units", "count")):
        return "count"
    return "unknown"


def _compute_comparisons(
    rows: list[dict[str, Any]],
    measures: list[str],
    primary_dim: str | None,
) -> dict[str, Any] | None:
    """Compute deterministic entity-vs-entity and multi-measure comparisons from returned rows."""
    if not rows or not measures:
        return None

    primary_measure = measures[0]
    entity_comparison: dict[str, Any] | None = None
    if primary_dim and len(rows) >= 2:
        valid_pairs = [
            (str(r.get(primary_dim, "Total")), _to_number(r.get(primary_measure)))
            for r in rows
        ]
        valid_pairs = [(lbl, val) for lbl, val in valid_pairs if val is not None]
        if len(valid_pairs) >= 2:
            ordered = sorted(valid_pairs, key=lambda p: p[1], reverse=True)
            top_label, top_val = ordered[0]
            base_label, base_val = ordered[-1]
            abs_diff = round(top_val - base_val, 4)
            pct_diff: float | None = None
            zero_note: str | None = None
            if base_val != 0:
                pct_diff = round((abs_diff / abs(base_val)) * 100.0, 2)
            else:
                zero_note = "Percentage difference undefined because baseline value is 0."

            entity_comparison = {
                "measure": primary_measure,
                "dimension": primary_dim,
                "compared_entity": {"label": top_label, "value": top_val},
                "baseline_entity": {"label": base_label, "value": base_val},
                "absolute_difference": abs_diff,
                "percentage_difference": pct_diff,
                "zero_denominator_note": zero_note,
            }

    measure_comparison: dict[str, Any] | None = None
    if len(measures) >= 2:
        m_a, m_b = measures[0], measures[1]
        unit_a, unit_b = _infer_measure_unit(m_a), _infer_measure_unit(m_b)
        units_compatible = unit_a == unit_b and unit_a != "unknown"
        per_row: list[dict[str, Any]] = []
        for r in rows:
            label = str(r.get(primary_dim, "Total")) if primary_dim else "Total"
            va = _to_number(r.get(m_a))
            vb = _to_number(r.get(m_b))
            entry: dict[str, Any] = {
                "label": label,
                m_a: va,
                m_b: vb,
            }
            if units_compatible and va is not None and vb is not None:
                diff = round(va - vb, 4)
                entry["absolute_difference"] = diff
                entry["percentage_difference"] = (
                    round((diff / abs(vb)) * 100.0, 2) if vb != 0 else None
                )
            per_row.append(entry)

        measure_comparison = {
            "primary_measure": m_a,
            "baseline_measure": m_b,
            "units_compatible": units_compatible,
            "unit_compatibility_note": (
                None
                if units_compatible
                else f"Side-by-side only: '{m_a}' ({unit_a}) and '{m_b}' ({unit_b}) have different or unknown units."
            ),
            "rows": per_row,
        }

    if entity_comparison is None and measure_comparison is None:
        return None

    return {
        "entity_comparison": entity_comparison,
        "measure_comparison": measure_comparison,
    }


_QUALITY_CHILD_DIMS: set[str] = {
    "Quality.defectType",
    "Quality.defectStatus",
    "Quality.severity",
    "Quality.inspectionID",
    "Quality.inspectionDate",
    "Quality.rowID",
}

_MEASURE_GRAIN_CATALOG: dict[str, dict[str, Any]] = {
    "Production.totalProductionQuantity": {
        "grain": "production_batch",
        "additivity": "additive_at_batch_or_parent_grain",
        "non_additive_dims": _QUALITY_CHILD_DIMS,
        "definition": "Sum of productionQuantity at production batch grain (fact_production_batch).",
    },
    "Production.batchCount": {
        "grain": "production_batch",
        "additivity": "additive_at_batch_or_parent_grain",
        "non_additive_dims": _QUALITY_CHILD_DIMS,
        "definition": "Count of production batches (fact_production_batch).",
    },
    "Quality.totalDefectQuantity": {
        "grain": "quality_defect",
        "additivity": "additive",
        "non_additive_dims": set(),
        "definition": "Sum of defectQuantity across defect inspection rows (fact_defect).",
    },
    "Quality.avgDefectRate": {
        "grain": "quality_inspection",
        "additivity": "non_additive_average",
        "non_additive_dims": set(),
        "definition": (
            "Average of stored inspection-level defectRate (fact_quality_inspection); "
            "NOT calculated as (totalDefectQuantity / totalProductionQuantity) * 100."
        ),
    },
    "Quality.inspectionCount": {
        "grain": "quality_inspection",
        "additivity": "semi_additive_distinct_count",
        "non_additive_dims": {"Quality.defectType", "Quality.defectStatus", "Quality.severity"},
        "definition": "Distinct count of quality inspections (fact_quality_inspection.inspectionID).",
    },
    "Supplier.avgSupplierRating": {
        "grain": "supplier",
        "additivity": "non_additive_average",
        "non_additive_dims": set(),
        "definition": "Average supplier rating across supplier records (dim_supplier).",
    },
}


def _validate_cube_aggregation(
    rows: list[dict[str, Any]],
    measures: list[str],
    dims: list[str],
    time_dim: str | None,
) -> dict[str, Any]:
    """Deterministically validate measure grain, safe grand totals, and defect-rate semantics."""
    dim_set = set(dims or [])
    if time_dim:
        dim_set.add(time_dim)

    measure_grain: dict[str, str] = {}
    grand_total_safe: dict[str, bool] = {}
    grand_totals: dict[str, int | float | None] = {}
    metric_definitions: dict[str, str] = {}
    aggregation_warnings: list[str] = []

    for m in measures:
        meta = _MEASURE_GRAIN_CATALOG.get(m, {})
        grain = meta.get("grain", m.split(".", 1)[0].lower() if "." in m else "unknown")
        additivity = meta.get("additivity", "additive")
        non_add_dims = meta.get("non_additive_dims", set())
        if meta.get("definition"):
            metric_definitions[m] = meta["definition"]
        measure_grain[m] = grain

        overlapping_dims = sorted(dim_set & non_add_dims)
        if overlapping_dims:
            grand_total_safe[m] = False
            grand_totals[m] = None
            aggregation_warnings.append(
                f"{m} is defined at {grain} grain; grouping by {', '.join(overlapping_dims)} "
                "(one-to-many join) can repeat parent batch quantities across multiple rows. "
                "Do not sum grouped values into a plant or grand total."
            )
        elif additivity == "non_additive_average":
            grand_total_safe[m] = False
            grand_totals[m] = None
            aggregation_warnings.append(
                f"{m} is an average ({meta.get('definition', 'non-additive average')}); "
                "do not sum row averages into a grand total."
            )
        elif additivity == "semi_additive_distinct_count":
            grand_total_safe[m] = False
            grand_totals[m] = None
            aggregation_warnings.append(
                f"{m} is a distinct count at {grain} grain; summing across grouped rows may double-count."
            )
        else:
            grand_total_safe[m] = True
            vals = [_to_number(r.get(m)) for r in rows]
            valid_vals = [v for v in vals if v is not None]
            if not valid_vals:
                grand_totals[m] = None
            else:
                total = sum(valid_vals)
                grand_totals[m] = int(total) if float(total).is_integer() else round(total, 6)

    calculated_defect_ratios: list[dict[str, Any]] = []
    if (
        "Quality.totalDefectQuantity" in measures
        and "Production.totalProductionQuantity" in measures
    ):
        if grand_total_safe.get("Production.totalProductionQuantity", False):
            primary_dim = dims[0] if dims else None
            total_def = 0.0
            total_prod = 0.0
            for r in rows:
                d_val = _to_number(r.get("Quality.totalDefectQuantity"))
                p_val = _to_number(r.get("Production.totalProductionQuantity"))
                ratio = round((d_val / p_val) * 100.0, 2) if (d_val is not None and p_val and p_val > 0) else None
                if d_val is not None:
                    total_def += d_val
                if p_val is not None:
                    total_prod += p_val
                calculated_defect_ratios.append(
                    {
                        "label": str(r.get(primary_dim, "Row")) if primary_dim else "Total",
                        "defect_quantity": d_val,
                        "production_quantity": p_val,
                        "calculated_defect_ratio_pct": ratio,
                    }
                )
            if total_prod > 0:
                calculated_defect_ratios.append(
                    {
                        "label": "Overall (Calculated)",
                        "defect_quantity": int(total_def) if total_def.is_integer() else total_def,
                        "production_quantity": int(total_prod) if total_prod.is_integer() else total_prod,
                        "calculated_defect_ratio_pct": round((total_def / total_prod) * 100.0, 2),
                    }
                )
        else:
            aggregation_warnings.append(
                "Calculated defect ratio (totalDefectQuantity / totalProductionQuantity * 100) "
                "cannot be safely aggregated across defectType groups because Production.totalProductionQuantity "
                "is repeated per batch. Query at plant or batch grain without defectType for exact ratios."
            )

    return {
        "measure_grain": measure_grain,
        "grand_total_safe": grand_total_safe,
        "grand_totals": grand_totals,
        "metric_definitions": metric_definitions,
        "aggregation_warnings": aggregation_warnings,
        "calculated_defect_ratios": calculated_defect_ratios,
    }


def result_formatter(
    query_result: dict[str, Any],
    chart_type: str = "auto",
) -> dict[str, Any]:
    """Format Cube query results into chart-friendly data and a deterministic summary."""
    data_source = query_result.get("data_source", "unknown")
    if query_result.get("status") != "success":
        return {
            "status": query_result.get("status", "error"),
            "data_source": data_source,
            "chart_type": "none",
            "summary": query_result.get("message", "Query did not succeed."),
            "chart_data": None,
            "rows": [],
        }

    rows = query_result.get("rows", [])
    query = query_result.get("query", {})
    measures = query.get("measures", [])
    dims = query.get("dimensions", [])
    time_dim = query.get("time_dimension")
    granularity = query.get("granularity")

    if not rows:
        return {
            "status": "success",
            "data_source": data_source,
            "chart_type": "none",
            "summary": "No matching records were found for this query.",
            "chart_data": None,
            "rows": [],
        }

    primary_measure = measures[0]
    time_col = f"{time_dim}.{granularity}" if (time_dim and granularity) else time_dim
    primary_dim = dims[0] if dims else (time_col if time_col and time_col in rows[0] else None)

    is_time_series = bool(time_dim) or (
        primary_dim is not None and (primary_dim == "Orders.orderMonth" or "Date" in primary_dim)
    )

    resolved_chart = chart_type
    if chart_type == "auto":
        if not dims and not time_dim and len(rows) == 1:
            resolved_chart = "kpi"
        elif is_time_series:
            resolved_chart = "line"
        elif len(dims) == 1 or (primary_dim is not None and not dims):
            resolved_chart = "bar"
        else:
            resolved_chart = "table"

    if resolved_chart == "kpi":
        num_val = _to_number(rows[0].get(primary_measure))
        summary = f"{primary_measure} = {_format_number(num_val)}"
        chart_data = {"kpi": {"metric": primary_measure, "value": num_val}}
    else:
        labels = [str(r.get(primary_dim, "Total")) if primary_dim else "Total" for r in rows]
        series = [
            {"name": m, "values": [_to_number(r.get(m)) for r in rows]}
            for m in measures
        ]
        numeric_rows = [
            (r, _to_number(r.get(primary_measure)))
            for r in rows
        ]
        valid_numeric = [(r, v) for r, v in numeric_rows if v is not None]
        if valid_numeric:
            top_row, top_val = max(valid_numeric, key=lambda pair: pair[1])
            top_label = top_row.get(primary_dim, "Total") if primary_dim else "Total"
            summary = (
                f"Returned {len(rows)} row(s). "
                f"Highest {primary_measure}: {top_label} ({_format_number(top_val)})."
            )
        else:
            summary = f"Returned {len(rows)} row(s)."
        chart_data = {"labels": labels, "series": series}

    comparison = _compute_comparisons(rows, measures, primary_dim)
    validation_meta = _validate_cube_aggregation(rows, measures, dims, time_dim)

    safe_totals_parts = [
        f"{m} total = {_format_number(float(val))}"
        for m, val in validation_meta["grand_totals"].items()
        if validation_meta["grand_total_safe"].get(m) and val is not None
    ]
    if safe_totals_parts and resolved_chart != "kpi":
        summary = f"{summary} Authoritative totals: {'; '.join(safe_totals_parts)}."
    if validation_meta["aggregation_warnings"] and resolved_chart != "kpi":
        summary = f"{summary} Note: {validation_meta['aggregation_warnings'][0]}"

    return {
        "status": "success",
        "data_source": data_source,
        "chart_type": resolved_chart,
        "summary": summary,
        "chart_data": chart_data,
        "comparison": comparison,
        "measure_grain": validation_meta["measure_grain"],
        "grand_total_safe": validation_meta["grand_total_safe"],
        "grand_totals": validation_meta["grand_totals"],
        "metric_definitions": validation_meta["metric_definitions"],
        "aggregation_warnings": validation_meta["aggregation_warnings"],
        "calculated_defect_ratios": validation_meta["calculated_defect_ratios"],
        "rows": rows,
    }
