"""RDFLib parser for extracting namespaces, classes, individuals, properties, and relationships."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from rdflib import Graph, URIRef
from rdflib.namespace import OWL, RDF, RDFS, SKOS


def _local_name(uri: URIRef | str) -> str:
    text = str(uri)
    if "#" in text:
        return text.rsplit("#", 1)[-1]
    return text.rstrip("/").rsplit("/", 1)[-1]


def _first_literal(graph: Graph, subject: URIRef, predicates: tuple[URIRef, ...]) -> str | None:
    for pred in predicates:
        for obj in graph.objects(subject, pred):
            return str(obj)
    return None


@dataclass(frozen=True)
class ParsedOntologySummary:
    """Structured summary of extracted RDF/OWL ontology elements."""

    namespaces: dict[str, str]
    classes: list[dict[str, Any]]
    individuals: list[dict[str, Any]]
    object_properties: list[dict[str, Any]]
    data_properties: list[dict[str, Any]]
    annotation_properties: list[dict[str, Any]]
    relationships: list[dict[str, Any]]


def extract_namespaces(graph: Graph) -> dict[str, str]:
    """Return prefix -> URI mapping declared in the RDF graph."""
    return {prefix: str(ns) for prefix, ns in graph.namespaces()}


def extract_classes(graph: Graph) -> list[dict[str, Any]]:
    """Extract OWL and RDFS classes with labels, comments, and parent classes."""
    class_uris: set[URIRef] = set()
    for cls_type in (OWL.Class, RDFS.Class):
        for subj in graph.subjects(RDF.type, cls_type):
            if isinstance(subj, URIRef):
                class_uris.add(subj)

    results: list[dict[str, Any]] = []
    for uri in sorted(class_uris, key=str):
        parents = [
            str(o) for o in graph.objects(uri, RDFS.subClassOf) if isinstance(o, URIRef)
        ]
        results.append(
            {
                "uri": str(uri),
                "name": _local_name(uri),
                "label": _first_literal(graph, uri, (RDFS.label, SKOS.prefLabel)) or _local_name(uri),
                "comment": _first_literal(graph, uri, (RDFS.comment, SKOS.definition)),
                "sub_class_of": sorted(parents),
            }
        )
    return results


def extract_individuals(graph: Graph) -> list[dict[str, Any]]:
    """Extract OWL NamedIndividuals and instances of declared classes."""
    class_uris: set[URIRef] = {
        s for t in (OWL.Class, RDFS.Class) for s in graph.subjects(RDF.type, t) if isinstance(s, URIRef)
    }
    individual_uris: set[URIRef] = {
        s for s in graph.subjects(RDF.type, OWL.NamedIndividual) if isinstance(s, URIRef)
    }
    for cls_uri in class_uris:
        for subj in graph.subjects(RDF.type, cls_uri):
            if isinstance(subj, URIRef):
                individual_uris.add(subj)

    results: list[dict[str, Any]] = []
    for uri in sorted(individual_uris, key=str):
        types = [
            str(t)
            for t in graph.objects(uri, RDF.type)
            if isinstance(t, URIRef) and t != OWL.NamedIndividual
        ]
        results.append(
            {
                "uri": str(uri),
                "name": _local_name(uri),
                "label": _first_literal(graph, uri, (RDFS.label, SKOS.prefLabel)) or _local_name(uri),
                "types": sorted(types),
            }
        )
    return results


def _extract_properties_by_type(graph: Graph, prop_type: URIRef) -> list[dict[str, Any]]:
    props: list[dict[str, Any]] = []
    for uri in sorted(
        {s for s in graph.subjects(RDF.type, prop_type) if isinstance(s, URIRef)},
        key=str,
    ):
        domains = [str(o) for o in graph.objects(uri, RDFS.domain) if isinstance(o, URIRef)]
        ranges = [str(o) for o in graph.objects(uri, RDFS.range) if isinstance(o, URIRef)]
        props.append(
            {
                "uri": str(uri),
                "name": _local_name(uri),
                "label": _first_literal(graph, uri, (RDFS.label, SKOS.prefLabel)) or _local_name(uri),
                "comment": _first_literal(graph, uri, (RDFS.comment,)),
                "domains": sorted(domains),
                "ranges": sorted(ranges),
            }
        )
    return props


def extract_object_properties(graph: Graph) -> list[dict[str, Any]]:
    """Extract OWL ObjectProperty definitions."""
    return _extract_properties_by_type(graph, OWL.ObjectProperty)


def extract_data_properties(graph: Graph) -> list[dict[str, Any]]:
    """Extract OWL DatatypeProperty definitions."""
    return _extract_properties_by_type(graph, OWL.DatatypeProperty)


def extract_annotation_properties(graph: Graph) -> list[dict[str, Any]]:
    """Extract OWL AnnotationProperty definitions."""
    return _extract_properties_by_type(graph, OWL.AnnotationProperty)


def extract_relationships(graph: Graph) -> list[dict[str, Any]]:
    """Extract semantic relationships: subClassOf and ObjectProperty domain/range/triples."""
    relationships: list[dict[str, Any]] = []

    for subj, obj in graph.subject_objects(RDFS.subClassOf):
        if isinstance(subj, URIRef) and isinstance(obj, URIRef):
            relationships.append(
                {
                    "source": str(subj),
                    "predicate": str(RDFS.subClassOf),
                    "predicate_name": "subClassOf",
                    "target": str(obj),
                }
            )

    obj_prop_uris = {
        s for s in graph.subjects(RDF.type, OWL.ObjectProperty) if isinstance(s, URIRef)
    }
    for prop in sorted(obj_prop_uris, key=str):
        domains = [o for o in graph.objects(prop, RDFS.domain) if isinstance(o, URIRef)]
        ranges = [o for o in graph.objects(prop, RDFS.range) if isinstance(o, URIRef)]
        for dom in domains:
            for rng in ranges:
                relationships.append(
                    {
                        "source": str(dom),
                        "predicate": str(prop),
                        "predicate_name": _local_name(prop),
                        "target": str(rng),
                    }
                )
        for subj, obj in graph.subject_objects(prop):
            if isinstance(subj, URIRef) and isinstance(obj, URIRef):
                relationships.append(
                    {
                        "source": str(subj),
                        "predicate": str(prop),
                        "predicate_name": _local_name(prop),
                        "target": str(obj),
                    }
                )

    return relationships


def parse_ontology(graph: Graph) -> ParsedOntologySummary:
    """Run full extraction across an RDFLib graph."""
    return ParsedOntologySummary(
        namespaces=extract_namespaces(graph),
        classes=extract_classes(graph),
        individuals=extract_individuals(graph),
        object_properties=extract_object_properties(graph),
        data_properties=extract_data_properties(graph),
        annotation_properties=extract_annotation_properties(graph),
        relationships=extract_relationships(graph),
    )
