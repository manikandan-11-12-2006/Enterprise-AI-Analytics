// Isolated Cube Core configuration with fail-closed plant-level security filtering.
module.exports = {
  contextToAppId: ({ securityContext }) =>
    `CUBE_APP_${securityContext?.role || "anonymous"}`,
  queryRewrite: (query, { securityContext }) => {
    const rawPlantIDs =
      securityContext?.plantIDs ?? securityContext?.securityContext?.plantIDs;
    const allowedPlants =
      Array.isArray(rawPlantIDs) && rawPlantIDs.length > 0
        ? rawPlantIDs
        : ["__NONE__"];

    const members = [
      ...(query.measures || []),
      ...(query.dimensions || []),
      ...(query.segments || []),
      ...((query.filters || []).map((f) => f.member).filter(Boolean)),
    ];
    const cubesReferenced = new Set(
      members
        .filter((m) => typeof m === "string" && m.includes("."))
        .map((m) => m.split(".")[0])
    );

    query.filters = query.filters || [];
    if (cubesReferenced.has("Production")) {
      query.filters.push({
        member: "Production.plantID",
        operator: "equals",
        values: allowedPlants,
      });
    }
    if (cubesReferenced.has("Quality")) {
      query.filters.push({
        member: "Quality.plantID",
        operator: "equals",
        values: allowedPlants,
      });
    }
    if (cubesReferenced.has("Finance")) {
      // Plant-level filtering applies to ProductionCost rows; Revenue rows have no plantID.
      query.filters.push({
        or: [
          {
            member: "Finance.plantID",
            operator: "equals",
            values: allowedPlants,
          },
          {
            member: "Finance.recordType",
            operator: "equals",
            values: ["Revenue"],
          },
        ],
      });
    }
    return query;
  },
};
