"""Centralized RBAC + ABAC authorization service for Cube domains, members, and plants."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from backend.cube.cube_client import resolve_backend_security_context

logger = logging.getLogger(__name__)

# Authoritative member catalog derived from the 8 verified Cube YAML schemas + synthetic Orders.
KNOWN_CUBE_MEMBERS: dict[str, frozenset[str]] = {
    "Production": frozenset(
        {
            "Production.totalProductionQuantity",
            "Production.batchCount",
            "Production.batchNumber",
            "Production.workOrderID",
            "Production.productID",
            "Production.productName",
            "Production.productionLineID",
            "Production.lineName",
            "Production.plantID",
            "Production.plantName",
            "Production.country",
            "Production.region",
            "Production.productionStatus",
            "Production.productionDate",
        }
    ),
    "Product": frozenset(
        {
            "Product.productCount",
            "Product.productID",
            "Product.productName",
            "Product.productCategory",
            "Product.productVersion",
        }
    ),
    "Quality": frozenset(
        {
            "Quality.totalDefectQuantity",
            "Quality.avgDefectRate",
            "Quality.inspectionCount",
            "Quality.rowID",
            "Quality.inspectionID",
            "Quality.batchNumber",
            "Quality.plantID",
            "Quality.defectType",
            "Quality.defectStatus",
            "Quality.severity",
            "Quality.inspectionDate",
            "Quality.criticalDefects",
        }
    ),
    "Finance": frozenset(
        {
            "Finance.totalProductionCost",
            "Finance.totalMaterialCost",
            "Finance.totalRevenueAmount",
            "Finance.grossProfit",
            "Finance.profitMargin",
            "Finance.recordID",
            "Finance.recordType",
            "Finance.currency",
            "Finance.plantID",
            "Finance.productID",
            "Finance.batchNumber",
            "Finance.purchaseOrderID",
            "Finance.recordDate",
        }
    ),
    "Sales": frozenset(
        {
            "Sales.orderCount",
            "Sales.totalOrderedUnits",
            "Sales.purchaseOrderID",
            "Sales.customerID",
            "Sales.customerName",
            "Sales.customerSegment",
            "Sales.region",
            "Sales.productID",
            "Sales.orderDate",
        }
    ),
    "Supplier": frozenset(
        {
            "Supplier.supplierCount",
            "Supplier.avgSupplierRating",
            "Supplier.supplierID",
            "Supplier.supplierName",
            "Supplier.supplierCountry",
        }
    ),
    "ADASValidation": frozenset(
        {
            "ADASValidation.testCount",
            "ADASValidation.passedTestCount",
            "ADASValidation.testCaseID",
            "ADASValidation.testStatus",
            "ADASValidation.featureID",
            "ADASValidation.featureName",
            "ADASValidation.productID",
            "ADASValidation.failureMode",
            "ADASValidation.testDate",
        }
    ),
    "Warranty": frozenset(
        {
            "Warranty.totalWarrantyAmount",
            "Warranty.claimCount",
            "Warranty.claimID",
            "Warranty.productID",
            "Warranty.productName",
            "Warranty.customerID",
            "Warranty.customerName",
            "Warranty.currency",
            "Warranty.claimStatus",
            "Warranty.failureMode",
            "Warranty.claimDate",
        }
    ),
    "Orders": frozenset(
        {
            "Orders.totalRevenue",
            "Orders.orderCount",
            "Orders.unitsSold",
            "Orders.productName",
            "Orders.region",
            "Orders.orderMonth",
        }
    ),
}

ALL_KNOWN_MEMBER_SET: frozenset[str] = frozenset().union(*KNOWN_CUBE_MEMBERS.values())

ROLE_DOMAIN_PERMISSIONS: dict[str, frozenset[str]] = {
    "administrator": frozenset(KNOWN_CUBE_MEMBERS.keys()),
    "analyst": frozenset(KNOWN_CUBE_MEMBERS.keys()),
    "viewer": frozenset({"Production", "Product", "Quality", "ADASValidation", "Orders"}),
    "unassigned": frozenset(),
}

# Explicit per-role member allowlists (fail-closed: anything not listed is denied).
_ANALYST_ALLOWED_MEMBERS: frozenset[str] = (
    ALL_KNOWN_MEMBER_SET
    - frozenset(
        {
            # Analysts are restricted to ProductionCost in Finance; Revenue is administrator-only.
            "Finance.totalRevenueAmount",
            "Finance.purchaseOrderID",
        }
    )
)

_VIEWER_ALLOWED_MEMBERS: frozenset[str] = (
    (KNOWN_CUBE_MEMBERS["Production"] - frozenset({"Production.workOrderID"}))
    | KNOWN_CUBE_MEMBERS["Product"]
    | (KNOWN_CUBE_MEMBERS["Quality"] - frozenset({"Quality.rowID"}))
    | KNOWN_CUBE_MEMBERS["ADASValidation"]
    | frozenset({"Orders.totalRevenue", "Orders.region", "Orders.orderMonth"})
)

ROLE_MEMBER_PERMISSIONS: dict[str, frozenset[str]] = {
    "administrator": ALL_KNOWN_MEMBER_SET,
    "analyst": _ANALYST_ALLOWED_MEMBERS,
    "viewer": _VIEWER_ALLOWED_MEMBERS,
    "unassigned": frozenset(),
}


@dataclass(frozen=True)
class AuthorizationDecision:
    """Structured RBAC + ABAC authorization outcome with safe audit metadata."""

    allowed: bool
    audit_id: str
    role: str
    plant_ids: list[str]
    requested_domains: list[str] = field(default_factory=list)
    denied_domains: list[str] = field(default_factory=list)
    denied_members: list[str] = field(default_factory=list)
    unknown_members: list[str] = field(default_factory=list)
    unauthorized_plants: list[str] = field(default_factory=list)
    reason: str = ""

    def to_audit_metadata(self) -> dict[str, Any]:
        """Return safe, non-sensitive audit metadata suitable for API responses and logs."""
        return {
            "audit_id": self.audit_id,
            "decision": "allowed" if self.allowed else "denied",
            "role": self.role,
            "authorized_plant_count": len(self.plant_ids),
            "requested_domains": list(self.requested_domains),
            "denied_domains": list(self.denied_domains),
            "denied_members": list(self.denied_members),
        }


class AuthorizationService:
    """Centralized server-side RBAC + ABAC policy evaluator for Cube queries."""

    def resolve_principal(
        self,
        user_id: str,
        verified_claims: dict[str, Any] | None = None,
    ) -> tuple[str, list[str]]:
        """Resolve trusted role and plant scope strictly from backend-verified identity."""
        if not user_id or not isinstance(user_id, str):
            return "unassigned", []

        if verified_claims is not None:
            raw_role = str(verified_claims.get("role") or "unassigned").strip().lower()
            role = raw_role if raw_role in ROLE_DOMAIN_PERMISSIONS else "unassigned"
            plants = [str(p).strip() for p in (verified_claims.get("plant_ids") or []) if str(p).strip()]
            return role, plants

        ctx = resolve_backend_security_context(user_id)
        raw_role = str(ctx.get("role") or "unassigned").strip().lower()
        role = raw_role if raw_role in ROLE_DOMAIN_PERMISSIONS else "unassigned"
        plants = [str(p).strip() for p in (ctx.get("plantIDs") or []) if str(p).strip()]
        return role, plants

    def authorize_cube_query(
        self,
        *,
        user_id: str,
        verified_claims: dict[str, Any] | None = None,
        measures: list[str] | None = None,
        dimensions: list[str] | None = None,
        segments: list[str] | None = None,
        time_dimension: str | None = None,
        filters: list[dict[str, Any]] | None = None,
        order_by_measure: str | None = None,
    ) -> AuthorizationDecision:
        """Evaluate domain, member, and plant-level authorization (fail-closed)."""
        audit_id = f"authz-{uuid.uuid4().hex[:16]}"
        role, plant_ids = self.resolve_principal(user_id=user_id, verified_claims=verified_claims)

        # Collect every referenced member across all query clauses.
        all_members: list[str] = []
        for item in [
            *(measures or []),
            *(dimensions or []),
            *(segments or []),
            *([time_dimension] if time_dimension else []),
            *([order_by_measure] if order_by_measure else []),
        ]:
            if isinstance(item, str) and item.strip() and item not in all_members:
                all_members.append(item.strip())

        for flt in filters or []:
            if isinstance(flt, dict):
                mem = flt.get("member")
                if isinstance(mem, str) and mem.strip() and mem not in all_members:
                    all_members.append(mem.strip())

        # Fail closed on missing/empty identity or empty plant scope.
        if role == "unassigned" or not plant_ids:
            decision = AuthorizationDecision(
                allowed=False,
                audit_id=audit_id,
                role=role,
                plant_ids=[],
                requested_domains=sorted({m.split(".", 1)[0] for m in all_members if "." in m}),
                denied_members=list(all_members),
                reason="Access denied: unassigned role or no authorized plant scope.",
            )
            logger.warning("Authorization denied [%s]: %s", audit_id, decision.reason)
            return decision

        # 1. Reject unknown or unrecognized Cube members (never treat missing metadata as permission).
        unknown_members = [m for m in all_members if m not in ALL_KNOWN_MEMBER_SET]
        if unknown_members:
            decision = AuthorizationDecision(
                allowed=False,
                audit_id=audit_id,
                role=role,
                plant_ids=plant_ids,
                requested_domains=sorted({m.split(".", 1)[0] for m in all_members if "." in m}),
                unknown_members=unknown_members,
                denied_members=unknown_members,
                reason=f"Access denied: unrecognized Cube member(s): {', '.join(unknown_members)}.",
            )
            logger.warning("Authorization denied [%s]: unknown members", audit_id)
            return decision

        requested_domains = sorted({m.split(".", 1)[0] for m in all_members})
        allowed_domains = ROLE_DOMAIN_PERMISSIONS.get(role, frozenset())
        denied_domains = [d for d in requested_domains if d not in allowed_domains]

        allowed_members = ROLE_MEMBER_PERMISSIONS.get(role, frozenset())
        denied_members = [m for m in all_members if m not in allowed_members]

        if denied_domains or denied_members:
            decision = AuthorizationDecision(
                allowed=False,
                audit_id=audit_id,
                role=role,
                plant_ids=plant_ids,
                requested_domains=requested_domains,
                denied_domains=denied_domains,
                denied_members=denied_members,
                reason=f"Role '{role}' is not authorized for requested domain(s) or member(s).",
            )
            logger.warning("Authorization denied [%s]: role=%s domains=%s", audit_id, role, denied_domains)
            return decision

        # 2. ABAC explicit plant filter guard (defense-in-depth alongside Cube queryRewrite).
        allowed_plant_set = set(plant_ids)
        unauthorized_plants: list[str] = []
        for flt in filters or []:
            if not isinstance(flt, dict):
                continue
            mem = str(flt.get("member") or "")
            if mem.endswith(".plantID"):
                op = str(flt.get("operator") or "")
                vals = flt.get("values") or []
                if op in {"equals", "contains"} and isinstance(vals, list):
                    for v in vals:
                        v_str = str(v).strip()
                        if v_str and v_str not in allowed_plant_set:
                            unauthorized_plants.append(v_str)

        if unauthorized_plants:
            decision = AuthorizationDecision(
                allowed=False,
                audit_id=audit_id,
                role=role,
                plant_ids=plant_ids,
                requested_domains=requested_domains,
                unauthorized_plants=sorted(set(unauthorized_plants)),
                reason="Access denied: requested plant filter exceeds authorized plant scope.",
            )
            logger.warning("Authorization denied [%s]: unauthorized plant filter", audit_id)
            return decision

        decision = AuthorizationDecision(
            allowed=True,
            audit_id=audit_id,
            role=role,
            plant_ids=plant_ids,
            requested_domains=requested_domains,
            reason="Authorized.",
        )
        logger.info("Authorization allowed [%s]: role=%s domains=%s", audit_id, role, requested_domains)
        return decision


_DEFAULT_AUTHORIZATION_SERVICE = AuthorizationService()


def authorize_cube_query(**kwargs: Any) -> AuthorizationDecision:
    """Module-level helper delegating to the centralized AuthorizationService."""
    return _DEFAULT_AUTHORIZATION_SERVICE.authorize_cube_query(**kwargs)
