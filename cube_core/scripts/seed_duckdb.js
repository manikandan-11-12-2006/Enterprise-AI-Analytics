/**
 * Deterministic DuckDB seed script for the synthetic automotive enterprise dataset.
 * Creates 7 dimension tables and 8 fact tables (15 tables total) inside
 * cube_core/data/automotive_synthetic.duckdb.
 *
 * Uses strictly fictional data anchored on automotive_enterprise_intelligence.ttl.
 */

const path = require("path");
const { DuckDBInstance } = require("@duckdb/node-api");

const DB_PATH = path.resolve(__dirname, "..", "data", "automotive_synthetic.duckdb");

const DDL_STATEMENTS = [
  `DROP TABLE IF EXISTS fact_warranty_claim;`,
  `DROP TABLE IF EXISTS fact_validation_test;`,
  `DROP TABLE IF EXISTS fact_revenue;`,
  `DROP TABLE IF EXISTS fact_purchase_order;`,
  `DROP TABLE IF EXISTS fact_production_cost;`,
  `DROP TABLE IF EXISTS fact_defect;`,
  `DROP TABLE IF EXISTS fact_quality_inspection;`,
  `DROP TABLE IF EXISTS fact_production_batch;`,
  `DROP TABLE IF EXISTS dim_customer;`,
  `DROP TABLE IF EXISTS dim_adas_feature;`,
  `DROP TABLE IF EXISTS dim_component;`,
  `DROP TABLE IF EXISTS dim_supplier;`,
  `DROP TABLE IF EXISTS dim_product;`,
  `DROP TABLE IF EXISTS dim_production_line;`,
  `DROP TABLE IF EXISTS dim_plant;`,

  `CREATE TABLE dim_plant (
    plantID VARCHAR PRIMARY KEY,
    plantName VARCHAR NOT NULL,
    country VARCHAR NOT NULL,
    region VARCHAR NOT NULL,
    departmentName VARCHAR NOT NULL,
    businessUnit VARCHAR NOT NULL
  );`,

  `CREATE TABLE dim_production_line (
    productionLineID VARCHAR PRIMARY KEY,
    lineName VARCHAR NOT NULL,
    plantID VARCHAR NOT NULL REFERENCES dim_plant(plantID)
  );`,

  `CREATE TABLE dim_product (
    productID VARCHAR PRIMARY KEY,
    productName VARCHAR NOT NULL,
    productCategory VARCHAR NOT NULL,
    productVersion VARCHAR NOT NULL,
    storedPlantID VARCHAR NOT NULL REFERENCES dim_plant(plantID)
  );`,

  `CREATE TABLE dim_supplier (
    supplierID VARCHAR PRIMARY KEY,
    supplierName VARCHAR NOT NULL,
    supplierCountry VARCHAR NOT NULL,
    supplierRating DECIMAL(3,2) NOT NULL
  );`,

  `CREATE TABLE dim_component (
    componentID VARCHAR PRIMARY KEY,
    componentName VARCHAR NOT NULL,
    componentType VARCHAR NOT NULL,
    productID VARCHAR NOT NULL REFERENCES dim_product(productID),
    supplierID VARCHAR NOT NULL REFERENCES dim_supplier(supplierID)
  );`,

  `CREATE TABLE dim_adas_feature (
    featureID VARCHAR PRIMARY KEY,
    featureName VARCHAR NOT NULL,
    productID VARCHAR NOT NULL REFERENCES dim_product(productID),
    ecuComponentID VARCHAR NOT NULL REFERENCES dim_component(componentID),
    sensorComponentID VARCHAR NOT NULL REFERENCES dim_component(componentID)
  );`,

  `CREATE TABLE dim_customer (
    customerID VARCHAR PRIMARY KEY,
    customerName VARCHAR NOT NULL,
    customerSegment VARCHAR NOT NULL,
    country VARCHAR NOT NULL,
    region VARCHAR NOT NULL
  );`,

  `CREATE TABLE fact_production_batch (
    batchNumber VARCHAR PRIMARY KEY,
    workOrderID VARCHAR NOT NULL,
    productID VARCHAR NOT NULL REFERENCES dim_product(productID),
    productionLineID VARCHAR NOT NULL REFERENCES dim_production_line(productionLineID),
    plantID VARCHAR NOT NULL REFERENCES dim_plant(plantID),
    productionDate TIMESTAMP NOT NULL,
    productionQuantity INTEGER NOT NULL,
    productionStatus VARCHAR NOT NULL
  );`,

  `CREATE TABLE fact_quality_inspection (
    inspectionID VARCHAR PRIMARY KEY,
    batchNumber VARCHAR NOT NULL REFERENCES fact_production_batch(batchNumber),
    plantID VARCHAR NOT NULL REFERENCES dim_plant(plantID),
    inspectionDate TIMESTAMP NOT NULL,
    defectRate DECIMAL(6,2) NOT NULL
  );`,

  `CREATE TABLE fact_defect (
    defectID VARCHAR PRIMARY KEY,
    inspectionID VARCHAR NOT NULL REFERENCES fact_quality_inspection(inspectionID),
    batchNumber VARCHAR NOT NULL REFERENCES fact_production_batch(batchNumber),
    componentID VARCHAR NOT NULL REFERENCES dim_component(componentID),
    defectType VARCHAR NOT NULL,
    defectStatus VARCHAR NOT NULL,
    severity VARCHAR NOT NULL,
    defectQuantity INTEGER NOT NULL,
    failureMode VARCHAR NOT NULL,
    correctiveAction VARCHAR NOT NULL,
    detectedDate TIMESTAMP NOT NULL
  );`,

  `CREATE TABLE fact_production_cost (
    costID VARCHAR PRIMARY KEY,
    batchNumber VARCHAR NOT NULL REFERENCES fact_production_batch(batchNumber),
    plantID VARCHAR NOT NULL REFERENCES dim_plant(plantID),
    productID VARCHAR NOT NULL REFERENCES dim_product(productID),
    costDate TIMESTAMP NOT NULL,
    materialCost DECIMAL(12,2) NOT NULL,
    productionCost DECIMAL(12,2) NOT NULL,
    currency VARCHAR NOT NULL
  );`,

  `CREATE TABLE fact_purchase_order (
    purchaseOrderID VARCHAR PRIMARY KEY,
    customerID VARCHAR NOT NULL REFERENCES dim_customer(customerID),
    productID VARCHAR NOT NULL REFERENCES dim_product(productID),
    shipmentID VARCHAR NOT NULL,
    orderDate TIMESTAMP NOT NULL,
    shipmentDate TIMESTAMP NOT NULL,
    orderQuantity INTEGER NOT NULL
  );`,

  `CREATE TABLE fact_revenue (
    revenueID VARCHAR PRIMARY KEY,
    purchaseOrderID VARCHAR NOT NULL REFERENCES fact_purchase_order(purchaseOrderID),
    customerID VARCHAR NOT NULL REFERENCES dim_customer(customerID),
    productID VARCHAR NOT NULL REFERENCES dim_product(productID),
    revenueDate TIMESTAMP NOT NULL,
    revenueAmount DECIMAL(12,2) NOT NULL,
    currency VARCHAR NOT NULL
  );`,

  `CREATE TABLE fact_validation_test (
    testCaseID VARCHAR PRIMARY KEY,
    featureID VARCHAR NOT NULL REFERENCES dim_adas_feature(featureID),
    productID VARCHAR NOT NULL REFERENCES dim_product(productID),
    testDate TIMESTAMP NOT NULL,
    testStatus VARCHAR NOT NULL,
    failureMode VARCHAR NOT NULL
  );`,

  `CREATE TABLE fact_warranty_claim (
    claimID VARCHAR PRIMARY KEY,
    productID VARCHAR NOT NULL REFERENCES dim_product(productID),
    customerID VARCHAR NOT NULL REFERENCES dim_customer(customerID),
    claimDate TIMESTAMP NOT NULL,
    warrantyAmount DECIMAL(12,2) NOT NULL,
    currency VARCHAR NOT NULL,
    failureMode VARCHAR NOT NULL,
    claimStatus VARCHAR NOT NULL
  );`,
];

const SEED_STATEMENTS = [
  // Dimensions
  `INSERT INTO dim_plant VALUES
    ('PLT-CHN-01', 'Chennai Plant', 'India', 'APAC', 'ADAS Manufacturing Operations', 'Comfort & Driving Assistance (CDA)'),
    ('PLT-PUN-02', 'Pune Plant', 'India', 'APAC', 'ADAS Manufacturing Operations', 'Comfort & Driving Assistance (CDA)'),
    ('PLT-STR-03', 'Stuttgart Plant', 'Germany', 'EMEA', 'ADAS Manufacturing Operations', 'Comfort & Driving Assistance (CDA)');`,

  `INSERT INTO dim_production_line VALUES
    ('LINE-CHN-A', 'Assembly Line A', 'PLT-CHN-01'),
    ('LINE-PUN-B', 'Assembly Line B', 'PLT-PUN-02'),
    ('LINE-STR-C', 'Pilot Line C', 'PLT-STR-03');`,

  `INSERT INTO dim_product VALUES
    ('PRD-AEB-100', 'AEB System', 'ADAS', 'v2.4', 'PLT-CHN-01'),
    ('PRD-LKA-200', 'LKA System', 'ADAS', 'v2.1', 'PLT-CHN-01'),
    ('PRD-ACC-300', 'ACC System', 'ADAS', 'v1.9', 'PLT-STR-03');`,

  `INSERT INTO dim_supplier VALUES
    ('SUP-101', 'OptiSense Photonics', 'Japan', 4.60),
    ('SUP-102', 'MicroRadar GmbH', 'Germany', 4.80),
    ('SUP-103', 'SiliconDrive Corp', 'USA', 4.40);`,

  `INSERT INTO dim_component VALUES
    ('CMP-CAM-01', 'Front Monocular Camera', 'Sensor', 'PRD-AEB-100', 'SUP-101'),
    ('CMP-RAD-01', '77GHz Front Radar', 'Sensor', 'PRD-ACC-300', 'SUP-102'),
    ('CMP-ECU-01', 'ADAS Domain ECU 01', 'ECU', 'PRD-AEB-100', 'SUP-103'),
    ('CMP-ECU-02', 'ADAS Fusion ECU 02', 'ECU', 'PRD-ACC-300', 'SUP-103'),
    ('CMP-ULT-01', 'Ultrasonic Sensor Gen6', 'Sensor', 'PRD-LKA-200', 'SUP-102');`,

  `INSERT INTO dim_adas_feature VALUES
    ('FTR-AEB-01', 'AEB Feature', 'PRD-AEB-100', 'CMP-ECU-01', 'CMP-CAM-01'),
    ('FTR-LKA-02', 'LKA Feature', 'PRD-LKA-200', 'CMP-ECU-01', 'CMP-CAM-01'),
    ('FTR-ACC-03', 'ACC Feature', 'PRD-ACC-300', 'CMP-ECU-02', 'CMP-RAD-01');`,

  `INSERT INTO dim_customer VALUES
    ('CUST-A', 'Customer A (EuroMotors OEM)', 'Passenger OEM', 'Germany', 'EMEA'),
    ('CUST-B', 'Customer B (GlobalDrive OEM)', 'Commercial & SUV OEM', 'India', 'APAC');`,

  // 8 Fact tables
  `INSERT INTO fact_production_batch VALUES
    ('BATCH-AEB-2026-01', 'WO-2026-1001', 'PRD-AEB-100', 'LINE-CHN-A', 'PLT-CHN-01', '2026-11-15T08:00:00Z', 500, 'Completed'),
    ('BATCH-ACC-2026-02', 'WO-2026-1001', 'PRD-ACC-300', 'LINE-PUN-B', 'PLT-PUN-02', '2026-11-16T08:00:00Z', 350, 'Completed'),
    ('BATCH-LKA-2026-03', 'WO-2026-1002', 'PRD-LKA-200', 'LINE-CHN-A', 'PLT-CHN-01', '2026-09-12T08:00:00Z', 420, 'Completed'),
    ('BATCH-AEB-2026-04', 'WO-2026-1003', 'PRD-AEB-100', 'LINE-CHN-A', 'PLT-CHN-01', '2026-10-10T08:00:00Z', 480, 'Completed'),
    ('BATCH-ACC-2026-05', 'WO-2026-1004', 'PRD-ACC-300', 'LINE-STR-C', 'PLT-STR-03', '2026-10-20T08:00:00Z', 260, 'Completed'),
    ('BATCH-LKA-2026-06', 'WO-2026-1005', 'PRD-LKA-200', 'LINE-PUN-B', 'PLT-PUN-02', '2026-12-02T08:00:00Z', 390, 'In Progress');`,

  `INSERT INTO fact_quality_inspection VALUES
    ('QI-2026-001', 'BATCH-AEB-2026-01', 'PLT-CHN-01', '2026-11-15T16:30:00Z', 2.40),
    ('QI-2026-002', 'BATCH-ACC-2026-02', 'PLT-PUN-02', '2026-11-16T17:00:00Z', 0.85),
    ('QI-2026-003', 'BATCH-LKA-2026-03', 'PLT-CHN-01', '2026-09-12T16:00:00Z', 1.10),
    ('QI-2026-004', 'BATCH-AEB-2026-04', 'PLT-CHN-01', '2026-10-10T17:15:00Z', 1.50),
    ('QI-2026-005', 'BATCH-ACC-2026-05', 'PLT-STR-03', '2026-10-20T15:45:00Z', 0.60);`,

  `INSERT INTO fact_defect VALUES
    ('DEF-2026-001', 'QI-2026-001', 'BATCH-AEB-2026-01', 'CMP-CAM-01', 'Optical Alignment', 'Contained', 'Critical', 12, 'False Braking', 'CA: Recalibrate Camera Fixture', '2026-11-15T16:30:00Z'),
    ('DEF-2026-002', 'QI-2026-001', 'BATCH-AEB-2026-01', 'CMP-ECU-01', 'Software Calibration', 'Closed', 'Major', 5, 'Lane Misclassification', 'CA: Update Calibration Parameter', '2026-11-15T16:30:00Z'),
    ('DEF-2026-003', 'QI-2026-002', 'BATCH-ACC-2026-02', 'CMP-ECU-02', 'CAN Communication', 'Open', 'Major', 3, 'Target Vehicle Missed', 'CA: ECU CAN-FD Timing Patch', '2026-11-16T17:00:00Z'),
    ('DEF-2026-004', 'QI-2026-003', 'BATCH-LKA-2026-03', 'CMP-CAM-01', 'Optical Alignment', 'Closed', 'Minor', 4, 'Lane Misclassification', 'CA: Recalibrate Camera Fixture', '2026-09-12T16:00:00Z'),
    ('DEF-2026-005', 'QI-2026-004', 'BATCH-AEB-2026-04', 'CMP-ECU-01', 'Power Integrity', 'Contained', 'Critical', 6, 'False Braking', 'CA: ECU Voltage Filter Revision', '2026-10-10T17:15:00Z');`,

  `INSERT INTO fact_production_cost VALUES
    ('COST-AEB-01', 'BATCH-AEB-2026-01', 'PLT-CHN-01', 'PRD-AEB-100', '2026-11-15T08:00:00Z', 87500.00, 125000.00, 'EUR'),
    ('COST-ACC-02', 'BATCH-ACC-2026-02', 'PLT-PUN-02', 'PRD-ACC-300', '2026-11-16T08:00:00Z', 64000.00, 92000.00, 'EUR'),
    ('COST-LKA-03', 'BATCH-LKA-2026-03', 'PLT-CHN-01', 'PRD-LKA-200', '2026-09-12T08:00:00Z', 71000.00, 102000.00, 'EUR'),
    ('COST-AEB-04', 'BATCH-AEB-2026-04', 'PLT-CHN-01', 'PRD-AEB-100', '2026-10-10T08:00:00Z', 84000.00, 119000.00, 'EUR'),
    ('COST-ACC-05', 'BATCH-ACC-2026-05', 'PLT-STR-03', 'PRD-ACC-300', '2026-10-20T08:00:00Z', 52000.00, 78000.00, 'EUR');`,

  `INSERT INTO fact_purchase_order VALUES
    ('PO-2026-9001', 'CUST-A', 'PRD-AEB-100', 'SHP-2026-501', '2026-11-01T09:00:00Z', '2026-11-20T06:00:00Z', 400),
    ('PO-2026-9002', 'CUST-B', 'PRD-ACC-300', 'SHP-2026-502', '2026-11-05T11:30:00Z', '2026-11-22T07:30:00Z', 250),
    ('PO-2026-9003', 'CUST-A', 'PRD-LKA-200', 'SHP-2026-503', '2026-09-18T10:00:00Z', '2026-09-28T08:00:00Z', 320),
    ('PO-2026-9004', 'CUST-B', 'PRD-AEB-100', 'SHP-2026-504', '2026-10-14T14:00:00Z', '2026-10-25T09:00:00Z', 360);`,

  `INSERT INTO fact_revenue VALUES
    ('REV-9001-1', 'PO-2026-9001', 'CUST-A', 'PRD-AEB-100', '2026-11-20T06:00:00Z', 240000.00, 'EUR'),
    ('REV-9002-1', 'PO-2026-9002', 'CUST-B', 'PRD-ACC-300', '2026-11-22T07:30:00Z', 185000.00, 'EUR'),
    ('REV-9003-1', 'PO-2026-9003', 'CUST-A', 'PRD-LKA-200', '2026-09-28T08:00:00Z', 160000.00, 'EUR'),
    ('REV-9004-1', 'PO-2026-9004', 'CUST-B', 'PRD-AEB-100', '2026-10-25T09:00:00Z', 216000.00, 'EUR');`,

  `INSERT INTO fact_validation_test VALUES
    ('TC_AEB_001', 'FTR-AEB-01', 'PRD-AEB-100', '2026-11-18T10:30:00Z', 'Failed', 'False Braking'),
    ('TC_LKA_002', 'FTR-LKA-02', 'PRD-LKA-200', '2026-11-19T14:00:00Z', 'Passed', 'Lane Misclassification'),
    ('TC_ACC_003', 'FTR-ACC-03', 'PRD-ACC-300', '2026-11-20T09:15:00Z', 'Passed', 'Target Vehicle Missed'),
    ('TC_AEB_004', 'FTR-AEB-01', 'PRD-AEB-100', '2026-10-12T11:00:00Z', 'Passed', 'False Braking'),
    ('TC_ACC_005', 'FTR-ACC-03', 'PRD-ACC-300', '2026-10-22T15:00:00Z', 'Blocked', 'Target Vehicle Missed');`,

  `INSERT INTO fact_warranty_claim VALUES
    ('WC-2026-7001', 'PRD-AEB-100', 'CUST-A', '2026-11-28T12:00:00Z', 18500.00, 'EUR', 'False Braking', 'Open'),
    ('WC-2026-7002', 'PRD-LKA-200', 'CUST-A', '2026-10-08T09:30:00Z', 6200.00, 'EUR', 'Lane Misclassification', 'Closed'),
    ('WC-2026-7003', 'PRD-ACC-300', 'CUST-B', '2026-12-01T14:15:00Z', 9400.00, 'EUR', 'Target Vehicle Missed', 'In Review');`,
];

async function seed() {
  const inst = await DuckDBInstance.create(DB_PATH);
  const conn = await inst.connect();
  try {
    for (const sql of DDL_STATEMENTS) {
      await conn.run(sql);
    }
    for (const sql of SEED_STATEMENTS) {
      await conn.run(sql);
    }
    console.log(`Seeded 15 tables (7 dimensions, 8 facts) into ${DB_PATH}`);
  } finally {
    conn.closeSync();
    inst.closeSync();
  }
}

seed().catch((err) => {
  console.error("DuckDB seed failed:", err);
  process.exit(1);
});
