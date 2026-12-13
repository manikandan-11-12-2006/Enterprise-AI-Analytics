const path = require("path");
const { createRequire } = require("module");

const req = createRequire(path.resolve(__dirname, "..", "cube_core", "scripts", "seed_duckdb.js"));
const { DuckDBInstance } = req("@duckdb/node-api");

const QUERIES = [
  {
    id: 1,
    title: "List all physical tables",
    grain: "Catalog (information_schema.tables)",
    sql: `SELECT table_schema, table_name, table_type FROM information_schema.tables WHERE table_schema = 'main' ORDER BY table_name;`,
  },
  {
    id: 2,
    title: "Count records in every table",
    grain: "One row per physical table",
    sql: `SELECT table_name, estimated_size AS row_count FROM duckdb_tables() WHERE schema_name = 'main' ORDER BY table_name;`,
  },
  {
    id: 3,
    title: "First 20 records from core fact tables (fact_production_batch)",
    grain: "Production batch (batchNumber)",
    sql: `SELECT * FROM fact_production_batch ORDER BY batchNumber LIMIT 20;`,
  },
  {
    id: 4,
    title: "Inspect column names and data types",
    grain: "Column metadata (information_schema.columns)",
    sql: `SELECT table_name, ordinal_position, column_name, data_type, is_nullable FROM information_schema.columns WHERE table_schema = 'main' ORDER BY table_name, ordinal_position;`,
  },
  {
    id: 5,
    title: "Production quantity by plant",
    grain: "Plant (dim_plant.plantID) aggregated from fact_production_batch",
    sql: `SELECT p.plantID, p.plantName, p.country, COUNT(b.batchNumber) AS batch_count, SUM(b.productionQuantity) AS total_production_quantity FROM fact_production_batch b JOIN dim_plant p ON b.plantID = p.plantID GROUP BY p.plantID, p.plantName, p.country ORDER BY total_production_quantity DESC;`,
  },
  {
    id: 6,
    title: "Defect quantity by plant",
    grain: "Plant (dim_plant.plantID) aggregated from fact_defect via fact_quality_inspection",
    sql: `SELECT p.plantID, p.plantName, COUNT(DISTINCT qi.inspectionID) AS inspection_count, COALESCE(SUM(d.defectQuantity), 0) AS total_defect_quantity FROM fact_quality_inspection qi JOIN dim_plant p ON qi.plantID = p.plantID LEFT JOIN fact_defect d ON qi.inspectionID = d.inspectionID GROUP BY p.plantID, p.plantName ORDER BY total_defect_quantity DESC;`,
  },
  {
    id: 7,
    title: "Defect quantity by defect type",
    grain: "Defect type (fact_defect.defectType)",
    sql: `SELECT defectType, severity, COUNT(*) AS defect_records, SUM(defectQuantity) AS total_defect_quantity FROM fact_defect GROUP BY defectType, severity ORDER BY total_defect_quantity DESC;`,
  },
  {
    id: 8,
    title: "Production batches and their associated quality inspections",
    grain: "Quality inspection (fact_quality_inspection.inspectionID) joined 1:1 to batch",
    sql: `SELECT b.batchNumber, p.plantName, b.productID, b.productionQuantity, qi.inspectionID, qi.inspectionDate, qi.defectRate AS stored_inspection_defect_rate, COALESCE(SUM(d.defectQuantity), 0) AS defect_quantity FROM fact_production_batch b JOIN dim_plant p ON b.plantID = p.plantID LEFT JOIN fact_quality_inspection qi ON b.batchNumber = qi.batchNumber LEFT JOIN fact_defect d ON qi.inspectionID = d.inspectionID GROUP BY b.batchNumber, p.plantName, b.productID, b.productionQuantity, qi.inspectionID, qi.inspectionDate, qi.defectRate ORDER BY b.batchNumber;`,
  },
  {
    id: 9,
    title: "Supplier performance",
    grain: "Supplier (dim_supplier.supplierID)",
    sql: `SELECT s.supplierID, s.supplierName, s.supplierCountry, s.supplierRating, COUNT(c.componentID) AS supplied_component_count FROM dim_supplier s LEFT JOIN dim_component c ON s.supplierID = c.supplierID GROUP BY s.supplierID, s.supplierName, s.supplierCountry, s.supplierRating ORDER BY s.supplierRating DESC;`,
  },
  {
    id: 10,
    title: "ADAS validation results",
    grain: "Validation test (fact_validation_test.testCaseID)",
    sql: `SELECT vt.testCaseID, af.featureName, p.productName, vt.testStatus, vt.failureMode, vt.testDate FROM fact_validation_test vt JOIN dim_adas_feature af ON vt.featureID = af.featureID JOIN dim_product p ON vt.productID = p.productID ORDER BY vt.testCaseID;`,
  },
  {
    id: 11,
    title: "Warranty claims",
    grain: "Warranty claim (fact_warranty_claim.claimID)",
    sql: `SELECT wc.claimID, p.productName, c.customerName, wc.failureMode, wc.claimStatus, wc.warrantyAmount, wc.currency, wc.claimDate FROM fact_warranty_claim wc JOIN dim_product p ON wc.productID = p.productID JOIN dim_customer c ON wc.customerID = c.customerID ORDER BY wc.warrantyAmount DESC;`,
  },
  {
    id: 12,
    title: "Production cost and revenue by product (non-fanout CTE aggregation)",
    grain: "Product (dim_product.productID)",
    sql: `WITH cost_by_prod AS (SELECT productID, SUM(materialCost) AS total_material_cost, SUM(productionCost) AS total_production_cost FROM fact_production_cost GROUP BY productID), rev_by_prod AS (SELECT productID, SUM(revenueAmount) AS total_revenue FROM fact_revenue GROUP BY productID) SELECT p.productID, p.productName, COALESCE(c.total_material_cost, 0) AS material_cost, COALESCE(c.total_production_cost, 0) AS production_cost, COALESCE(r.total_revenue, 0) AS revenue FROM dim_product p LEFT JOIN cost_by_prod c ON p.productID = c.productID LEFT JOIN rev_by_prod r ON p.productID = r.productID ORDER BY p.productID;`,
  },
];

(async () => {
  const dbPath = path.resolve(__dirname, "automotive_synthetic_inspection.duckdb");
  const inst = await DuckDBInstance.create(dbPath, { access_mode: "READ_ONLY" });
  const conn = await inst.connect();
  const q = async (sql) => {
    const reader = await conn.runAndReadAll(sql);
    return reader.getRowObjects();
  };

  console.log("=== EXACT ROW COUNTS ===");
  const tbls = await q(`SELECT table_name FROM information_schema.tables WHERE table_schema = 'main' ORDER BY table_name`);
  for (const t of tbls) {
    const r = await q(`SELECT COUNT(*) AS cnt FROM ${t.table_name}`);
    console.log(`${t.table_name}: ${r[0].cnt}`);
  }

  console.log("\n=== CONSTRAINTS ===");
  const cons = await q(`SELECT table_name, constraint_type, constraint_text FROM duckdb_constraints() WHERE schema_name = 'main' ORDER BY table_name, constraint_type`);
  console.log(JSON.stringify(cons));

  console.log("\n=== 12 SQL EXPLORATION QUERIES ===");
  for (const item of QUERIES) {
    const rows = await q(item.sql);
    console.log(`\n[Q${item.id}] ${item.title} | rows=${rows.length}`);
    console.log(JSON.stringify(rows.slice(0, 10), (_, v) => (typeof v === "bigint" ? Number(v) : v)));
  }

  conn.closeSync();
  inst.closeSync();
})();
