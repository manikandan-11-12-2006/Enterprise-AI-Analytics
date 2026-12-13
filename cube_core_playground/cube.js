// Isolated Cube Core Developer Playground configuration (127.0.0.1:4002 only).
// Shares the 8 read-only YAML schemas from ../cube_core/model without modifying them,
// and provides a local-dev all-plants fallback strictly for Playground exploration.
module.exports = {
  schemaPath: "../cube_core/model",
  contextToAppId: ({ securityContext }) =>
    `CUBE_PLAYGROUND_${securityContext?.role || "dev_explorer"}`,
  queryRewrite: (query, { securityContext }) => {
    const rawPlantIDs =
      securityContext?.plantIDs ?? securityContext?.securityContext?.plantIDs;
    const allowedPlants =
      Array.isArray(rawPlantIDs) && rawPlantIDs.length > 0
        ? rawPlantIDs
        : ["PLT-CHN-01", "PLT-PUN-02", "PLT-STR-03"];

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
