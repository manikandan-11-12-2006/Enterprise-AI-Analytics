"""Firebase Realtime Database & Firestore pull-sync for Studio ontologies."""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, RDF, RDFS, XSD

logger = logging.getLogger(__name__)

_SYNCED_EXPORT_TIMESTAMPS: dict[str, str] = {}


def _get_rtdb_base() -> str:
    return (
        os.getenv("FIREBASE_DB_URL", "").strip()
        or os.getenv("VITE_FIREBASE_DATABASE_URL", "").strip()
    ).rstrip("/")


def _get_firestore_rest_base() -> tuple[str, str] | None:
    emulator = os.getenv("FIRESTORE_EMULATOR_HOST", "").strip()
    project_id = (
        os.getenv("FIREBASE_PROJECT_ID", "").strip()
        or os.getenv("FIRESTORE_PROJECT_ID", "").strip()
        or os.getenv("GCP_PROJECT_ID", "").strip()
        or os.getenv("GOOGLE_CLOUD_PROJECT", "").strip()
    )
    if emulator:
        pid = project_id or "demo-ontology-studio"
        db_id = os.getenv("FIRESTORE_DATABASE_ID", "(default)").strip() or "(default)"
        return f"http://{emulator}/v1/projects/{pid}/databases/{db_id}/documents", pid
    if not project_id:
        return None
    db_id = os.getenv("FIRESTORE_DATABASE_ID", "(default)").strip() or "(default)"
    return f"https://firestore.googleapis.com/v1/projects/{project_id}/databases/{db_id}/documents", project_id


def _fs_str(fields: dict[str, Any], key: str, default: str = "") -> str:
    val = fields.get(key)
    if isinstance(val, dict) and "stringValue" in val:
        return str(val["stringValue"])
    return default


def _rtdb_project_to_turtle(project: dict[str, Any]) -> str:
    """Serialize a Valeo Ontology Studio Firebase RTDB project into valid Turtle."""
    g = Graph()
    ont_iri_raw = str(project.get("ontologyIri") or f"http://valeo.com/ontology/{project.get('id', 'studio')}").strip()
    ont_uri = URIRef(ont_iri_raw)
    base_ns = ont_iri_raw if ont_iri_raw.endswith(("#", "/")) else f"{ont_iri_raw}#"
    g.bind("", Namespace(base_ns))
    g.bind("owl", OWL)
    g.bind("rdfs", RDFS)
    g.bind("xsd", XSD)

    g.add((ont_uri, RDF.type, OWL.Ontology))
    if project.get("name"):
        g.add((ont_uri, RDFS.label, Literal(str(project["name"]), lang="en")))
    if project.get("description"):
        g.add((ont_uri, RDFS.comment, Literal(str(project["description"]), lang="en")))

    entities = project.get("entities") or {}
    ent_iter = entities.values() if isinstance(entities, dict) else (entities if isinstance(entities, list) else [])

    for ent in ent_iter:
        if not isinstance(ent, dict) or not ent.get("iri"):
            continue
        uri = URIRef(str(ent["iri"]))
        etype = str(ent.get("type") or "Class")

        if etype == "Class":
            g.add((uri, RDF.type, OWL.Class))
            for p in ent.get("parents") or []:
                if isinstance(p, str) and p.strip():
                    g.add((uri, RDFS.subClassOf, URIRef(p.strip())))
        elif etype == "ObjectProperty":
            g.add((uri, RDF.type, OWL.ObjectProperty))
            for d in ent.get("domains") or []:
                if isinstance(d, str) and d.strip():
                    g.add((uri, RDFS.domain, URIRef(d.strip())))
            for r in ent.get("ranges") or []:
                if isinstance(r, str) and r.strip():
                    g.add((uri, RDFS.range, URIRef(r.strip())))
        elif etype in {"DataProperty", "DatatypeProperty"}:
            g.add((uri, RDF.type, OWL.DatatypeProperty))
            for d in ent.get("domains") or []:
                if isinstance(d, str) and d.strip():
                    g.add((uri, RDFS.domain, URIRef(d.strip())))
            for r in ent.get("ranges") or []:
                if isinstance(r, str) and r.strip():
                    g.add((uri, RDFS.range, URIRef(r.strip())))
        elif etype in {"Individual", "NamedIndividual"}:
            g.add((uri, RDF.type, OWL.NamedIndividual))
            for t in ent.get("types") or []:
                if isinstance(t, str) and t.strip():
                    g.add((uri, RDF.type, URIRef(t.strip())))
            for prop_iri, targets in (ent.get("objectPropertyValues") or {}).items():
                if isinstance(targets, list):
                    for tgt in targets:
                        if isinstance(tgt, str) and tgt.strip():
                            g.add((uri, URIRef(prop_iri), URIRef(tgt.strip())))
            for prop_iri, vals in (ent.get("dataPropertyValues") or {}).items():
                if isinstance(vals, list):
                    for val in vals:
                        if val is not None:
                            g.add((uri, URIRef(prop_iri), Literal(str(val))))

        label = ent.get("label")
        if label:
            g.add((uri, RDFS.label, Literal(str(label), lang="en")))

        for ann in ent.get("annotations") or []:
            if not isinstance(ann, dict):
                continue
            prop = str(ann.get("property") or "")
            val = ann.get("value")
            if not val:
                continue
            lang = ann.get("lang") or None
            if prop == "rdfs:comment":
                g.add((uri, RDFS.comment, Literal(str(val), lang=lang)))
            elif prop == "rdfs:label" and str(val) != str(label or ""):
                g.add((uri, RDFS.label, Literal(str(val), lang=lang)))

    return g.serialize(format="turtle")


async def _import_export_record(
    import_service: Any,
    *,
    project_id: str,
    project_name: str,
    content: str,
    ext: str,
    fmt: str,
    exported_at: str,
    description: str = "",
) -> str | None:
    if not project_id or not content.strip():
        return None
    if exported_at and _SYNCED_EXPORT_TIMESTAMPS.get(project_id) == exported_at:
        return None

    declared_fmt = (
        "xml" if fmt in {"rdfxml", "owl", "xml"} or ext == "owl"
        else ("jsonld" if fmt == "jsonld" else "turtle")
    )
    try:
        await import_service.aimport_bytes(
            raw_bytes=content.encode("utf-8"),
            filename=f"{project_id}.{ext or 'ttl'}",
            declared_format=declared_fmt,
            source_type="studio_sync",
            source_project_id=project_id,
            ontology_name=project_name or project_id,
            description=description or f"Synced from Firebase ({project_id})",
            sync_status="synced",
        )
        if exported_at:
            _SYNCED_EXPORT_TIMESTAMPS[project_id] = exported_at
        return project_name or project_id
    except Exception as exc:
        logger.warning("Failed importing Firebase ontology '%s': %s", project_name, exc)
        return None


async def sync_ontologies_from_firebase(import_service: Any) -> list[str]:
    """Pull exported_ontologies and projects from Firebase RTDB (and/or Firestore) into EAA."""
    if import_service is None:
        return []

    imported_names: list[str] = []

    # 1. Firebase Realtime Database (FIREBASE_DB_URL)
    rtdb_base = _get_rtdb_base()
    if rtdb_base:
        async with httpx.AsyncClient(timeout=5.0) as client:
            # 1a. Pull explicit exports (/exported_ontologies.json)
            try:
                resp = await client.get(f"{rtdb_base}/exported_ontologies.json")
                if resp.status_code < 400:
                    data = resp.json()
                    if isinstance(data, dict):
                        for key, rec in data.items():
                            if not isinstance(rec, dict):
                                continue
                            name = await _import_export_record(
                                import_service,
                                project_id=str(rec.get("projectId") or key),
                                project_name=str(rec.get("projectName") or rec.get("projectId") or key),
                                content=str(rec.get("content") or ""),
                                ext=str(rec.get("ext") or "owl"),
                                fmt=str(rec.get("format") or "rdfxml"),
                                exported_at=str(rec.get("exportedAt") or ""),
                            )
                            if name:
                                imported_names.append(name)
            except Exception as exc:
                logger.debug("Firebase RTDB exported_ontologies fetch skipped: %s", exc)

            # 1b. Pull live Studio projects (/projects.json) directly
            try:
                resp = await client.get(f"{rtdb_base}/projects.json")
                if resp.status_code < 400:
                    projects = resp.json()
                    if isinstance(projects, dict):
                        for key, proj in projects.items():
                            if not isinstance(proj, dict):
                                continue
                            pid = str(proj.get("id") or key)
                            pname = str(proj.get("name") or pid)
                            updated_at = str(proj.get("updatedAt") or proj.get("createdAt") or "")
                            if updated_at and _SYNCED_EXPORT_TIMESTAMPS.get(pid) == updated_at:
                                continue
                            ttl = _rtdb_project_to_turtle(proj)
                            name = await _import_export_record(
                                import_service,
                                project_id=pid,
                                project_name=pname,
                                content=ttl,
                                ext="ttl",
                                fmt="turtle",
                                exported_at=updated_at,
                                description=str(proj.get("description") or f"Synced from Firebase Studio ({pname})"),
                            )
                            if name:
                                imported_names.append(name)
            except Exception as exc:
                logger.debug("Firebase RTDB projects fetch skipped: %s", exc)

    # 2. Optional Firestore fallback (if FIRESTORE_PROJECT_ID is configured)
    base_info = _get_firestore_rest_base()
    if base_info is not None:
        base_url, _pid = base_info
        prefix = os.getenv("FIRESTORE_COLLECTION_PREFIX", "").strip()
        col_url = f"{base_url}/{prefix}exported_ontologies"
        params: dict[str, str] = {}
        api_key = os.getenv("FIREBASE_API_KEY", "").strip()
        if api_key:
            params["key"] = api_key
        headers: dict[str, str] = {}
        bearer = os.getenv("FIRESTORE_BEARER_TOKEN", "").strip()
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                resp = await client.get(col_url, params=params, headers=headers)
                if resp.status_code < 400:
                    payload = resp.json()
                    for doc in payload.get("documents") or []:
                        fields = doc.get("fields") or {}
                        name = await _import_export_record(
                            import_service,
                            project_id=_fs_str(fields, "projectId"),
                            project_name=_fs_str(fields, "projectName"),
                            content=_fs_str(fields, "content"),
                            ext=_fs_str(fields, "ext") or "owl",
                            fmt=_fs_str(fields, "format") or "rdfxml",
                            exported_at=_fs_str(fields, "exportedAt"),
                        )
                        if name:
                            imported_names.append(name)
        except Exception as exc:
            logger.debug("Firestore exported_ontologies fetch skipped: %s", exc)

    return imported_names
