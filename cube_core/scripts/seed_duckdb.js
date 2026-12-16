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
    ('LINE-CHN-B', 'Assembly Line C2', 'PLT-CHN-01'),
    ('LINE-PUN-B', 'Assembly Line B', 'PLT-PUN-02'),
    ('LINE-PUN-A', 'SMT Line P1', 'PLT-PUN-02'),
    ('LINE-STR-C', 'Pilot Line C', 'PLT-STR-03'),
    ('LINE-STR-D', 'Automated Line D', 'PLT-STR-03');`,

  `INSERT INTO dim_product VALUES
    ('PRD-AEB-100', 'AEB System', 'ADAS', 'v2.4', 'PLT-CHN-01'),
    ('PRD-LKA-200', 'LKA System', 'ADAS', 'v2.1', 'PLT-CHN-01'),
    ('PRD-ACC-300', 'ACC System', 'ADAS', 'v1.9', 'PLT-STR-03'),
    ('PRD-BSD-400', 'BSD System', 'ADAS', 'v3.0', 'PLT-PUN-02'),
    ('PRD-DMS-500', 'DMS System', 'ADAS', 'v1.5', 'PLT-STR-03'),
    ('PRD-PAS-600', 'Park Assist System', 'ADAS', 'v2.2', 'PLT-PUN-02');`,

  `INSERT INTO dim_supplier VALUES
    ('SUP-101', 'OptiSense Photonics', 'Japan', 4.60),
    ('SUP-102', 'MicroRadar GmbH', 'Germany', 4.80),
    ('SUP-103', 'SiliconDrive Corp', 'USA', 4.40),
    ('SUP-104', 'EuroSensors AG', 'Germany', 4.70),
    ('SUP-105', 'NihonChips Co.', 'Japan', 4.50),
    ('SUP-106', 'ApexOptics Ltd', 'UK', 4.30);`,

  `INSERT INTO dim_component VALUES
    ('CMP-CAM-01', 'Front Monocular Camera', 'Sensor', 'PRD-AEB-100', 'SUP-101'),
    ('CMP-RAD-01', '77GHz Front Radar', 'Sensor', 'PRD-ACC-300', 'SUP-102'),
    ('CMP-ECU-01', 'ADAS Domain ECU 01', 'ECU', 'PRD-AEB-100', 'SUP-103'),
    ('CMP-ECU-02', 'ADAS Fusion ECU 02', 'ECU', 'PRD-ACC-300', 'SUP-103'),
    ('CMP-ULT-01', 'Ultrasonic Sensor Gen6', 'Sensor', 'PRD-LKA-200', 'SUP-102'),
    ('CMP-RAD-02', 'Corner Radar 79GHz', 'Sensor', 'PRD-BSD-400', 'SUP-104'),
    ('CMP-CAM-02', 'IR Cabin Camera', 'Sensor', 'PRD-DMS-500', 'SUP-106'),
    ('CMP-ECU-03', 'Parking Domain ECU 03', 'ECU', 'PRD-PAS-600', 'SUP-105');`,

  `INSERT INTO dim_adas_feature VALUES
    ('FTR-AEB-01', 'AEB Feature', 'PRD-AEB-100', 'CMP-ECU-01', 'CMP-CAM-01'),
    ('FTR-LKA-02', 'LKA Feature', 'PRD-LKA-200', 'CMP-ECU-01', 'CMP-CAM-01'),
    ('FTR-ACC-03', 'ACC Feature', 'PRD-ACC-300', 'CMP-ECU-02', 'CMP-RAD-01'),
    ('FTR-BSD-04', 'BSD Feature', 'PRD-BSD-400', 'CMP-ECU-02', 'CMP-RAD-02'),
    ('FTR-DMS-05', 'DMS Feature', 'PRD-DMS-500', 'CMP-ECU-01', 'CMP-CAM-02'),
    ('FTR-PAS-06', 'Park Assist Feature', 'PRD-PAS-600', 'CMP-ECU-03', 'CMP-ULT-01');`,

  `INSERT INTO dim_customer VALUES
    ('CUST-A', 'Customer A (EuroMotors OEM)', 'Passenger OEM', 'Germany', 'EMEA'),
    ('CUST-B', 'Customer B (GlobalDrive OEM)', 'Commercial & SUV OEM', 'India', 'APAC'),
    ('CUST-C', 'Customer C (NordicAuto OEM)', 'EV Passenger OEM', 'Sweden', 'EMEA'),
    ('CUST-D', 'Customer D (PacificMotors OEM)', 'Passenger OEM', 'Japan', 'APAC'),
    ('CUST-E', 'Customer E (TransContinental Fleet)', 'Commercial Fleet', 'USA', 'AMER');`,

  // 8 Fact tables (rich multi-month 2026 dataset)
  `INSERT INTO fact_production_batch VALUES
    ('BATCH-AEB-2026-01', 'WO-2026-1001', 'PRD-AEB-100', 'LINE-CHN-A', 'PLT-CHN-01', '2026-11-15T08:00:00Z', 500, 'Completed'),
    ('BATCH-ACC-2026-02', 'WO-2026-1001', 'PRD-ACC-300', 'LINE-PUN-B', 'PLT-PUN-02', '2026-11-16T08:00:00Z', 350, 'Completed'),
    ('BATCH-LKA-2026-03', 'WO-2026-1002', 'PRD-LKA-200', 'LINE-CHN-A', 'PLT-CHN-01', '2026-09-12T08:00:00Z', 420, 'Completed'),
    ('BATCH-AEB-2026-04', 'WO-2026-1003', 'PRD-AEB-100', 'LINE-CHN-A', 'PLT-CHN-01', '2026-10-10T08:00:00Z', 480, 'Completed'),
    ('BATCH-ACC-2026-05', 'WO-2026-1004', 'PRD-ACC-300', 'LINE-STR-C', 'PLT-STR-03', '2026-10-20T08:00:00Z', 260, 'Completed'),
    ('BATCH-LKA-2026-06', 'WO-2026-1005', 'PRD-LKA-200', 'LINE-PUN-B', 'PLT-PUN-02', '2026-12-02T08:00:00Z', 390, 'In Progress'),
    ('BATCH-BSD-2026-07', 'WO-2026-1006', 'PRD-BSD-400', 'LINE-PUN-A', 'PLT-PUN-02', '2026-01-18T08:00:00Z', 410, 'Completed'),
    ('BATCH-DMS-2026-08', 'WO-2026-1007', 'PRD-DMS-500', 'LINE-STR-D', 'PLT-STR-03', '2026-02-14T08:00:00Z', 310, 'Completed'),
    ('BATCH-PAS-2026-09', 'WO-2026-1008', 'PRD-PAS-600', 'LINE-PUN-B', 'PLT-PUN-02', '2026-03-11T08:00:00Z', 460, 'Completed'),
    ('BATCH-AEB-2026-10', 'WO-2026-1009', 'PRD-AEB-100', 'LINE-CHN-B', 'PLT-CHN-01', '2026-04-09T08:00:00Z', 530, 'Completed'),
    ('BATCH-LKA-2026-11', 'WO-2026-1010', 'PRD-LKA-200', 'LINE-CHN-A', 'PLT-CHN-01', '2026-05-19T08:00:00Z', 445, 'Completed'),
    ('BATCH-ACC-2026-12', 'WO-2026-1011', 'PRD-ACC-300', 'LINE-STR-D', 'PLT-STR-03', '2026-06-22T08:00:00Z', 370, 'Completed'),
    ('BATCH-BSD-2026-13', 'WO-2026-1012', 'PRD-BSD-400', 'LINE-PUN-A', 'PLT-PUN-02', '2026-07-15T08:00:00Z', 495, 'Completed'),
    ('BATCH-DMS-2026-14', 'WO-2026-1013', 'PRD-DMS-500', 'LINE-STR-C', 'PLT-STR-03', '2026-08-07T08:00:00Z', 290, 'Completed'),
    ('BATCH-PAS-2026-15', 'WO-2026-1014', 'PRD-PAS-600', 'LINE-CHN-B', 'PLT-CHN-01', '2026-08-25T08:00:00Z', 515, 'Completed'),
    ('BATCH-BSD-2026-16', 'WO-2026-1015', 'PRD-BSD-400', 'LINE-PUN-B', 'PLT-PUN-02', '2026-09-28T08:00:00Z', 430, 'Completed'),
    ('BATCH-DMS-2026-17', 'WO-2026-1016', 'PRD-DMS-500', 'LINE-STR-D', 'PLT-STR-03', '2026-11-28T08:00:00Z', 340, 'Completed'),
    ('BATCH-PAS-2026-18', 'WO-2026-1017', 'PRD-PAS-600', 'LINE-PUN-A', 'PLT-PUN-02', '2026-12-08T08:00:00Z', 475, 'In Progress');`,

  `INSERT INTO fact_quality_inspection VALUES
    ('QI-2026-001', 'BATCH-AEB-2026-01', 'PLT-CHN-01', '2026-11-15T16:30:00Z', 2.40),
    ('QI-2026-002', 'BATCH-ACC-2026-02', 'PLT-PUN-02', '2026-11-16T17:00:00Z', 0.85),
    ('QI-2026-003', 'BATCH-LKA-2026-03', 'PLT-CHN-01', '2026-09-12T16:00:00Z', 1.10),
    ('QI-2026-004', 'BATCH-AEB-2026-04', 'PLT-CHN-01', '2026-10-10T17:15:00Z', 1.50),
    ('QI-2026-005', 'BATCH-ACC-2026-05', 'PLT-STR-03', '2026-10-20T15:45:00Z', 0.60),
    ('QI-2026-006', 'BATCH-BSD-2026-07', 'PLT-PUN-02', '2026-01-18T16:00:00Z', 1.25),
    ('QI-2026-007', 'BATCH-DMS-2026-08', 'PLT-STR-03', '2026-02-14T16:00:00Z', 0.90),
    ('QI-2026-008', 'BATCH-PAS-2026-09', 'PLT-PUN-02', '2026-03-11T16:00:00Z', 1.40),
    ('QI-2026-009', 'BATCH-AEB-2026-10', 'PLT-CHN-01', '2026-04-09T16:00:00Z', 1.85),
    ('QI-2026-010', 'BATCH-LKA-2026-11', 'PLT-CHN-01', '2026-05-19T16:00:00Z', 0.95),
    ('QI-2026-011', 'BATCH-ACC-2026-12', 'PLT-STR-03', '2026-06-22T16:00:00Z', 0.70),
    ('QI-2026-012', 'BATCH-BSD-2026-13', 'PLT-PUN-02', '2026-07-15T16:00:00Z', 1.60),
    ('QI-2026-013', 'BATCH-DMS-2026-14', 'PLT-STR-03', '2026-08-07T16:00:00Z', 0.55),
    ('QI-2026-014', 'BATCH-PAS-2026-15', 'PLT-CHN-01', '2026-08-25T16:00:00Z', 1.15),
    ('QI-2026-015', 'BATCH-BSD-2026-16', 'PLT-PUN-02', '2026-09-28T16:00:00Z', 1.30),
    ('QI-2026-016', 'BATCH-DMS-2026-17', 'PLT-STR-03', '2026-11-28T16:00:00Z', 0.75);`,

  `INSERT INTO fact_defect VALUES
    ('DEF-2026-001', 'QI-2026-001', 'BATCH-AEB-2026-01', 'CMP-CAM-01', 'Optical Alignment', 'Contained', 'Critical', 12, 'False Braking', 'CA: Recalibrate Camera Fixture', '2026-11-15T16:30:00Z'),
    ('DEF-2026-002', 'QI-2026-001', 'BATCH-AEB-2026-01', 'CMP-ECU-01', 'Software Calibration', 'Closed', 'Major', 5, 'Lane Misclassification', 'CA: Update Calibration Parameter', '2026-11-15T16:30:00Z'),
    ('DEF-2026-003', 'QI-2026-002', 'BATCH-ACC-2026-02', 'CMP-ECU-02', 'CAN Communication', 'Open', 'Major', 3, 'Target Vehicle Missed', 'CA: ECU CAN-FD Timing Patch', '2026-11-16T17:00:00Z'),
    ('DEF-2026-004', 'QI-2026-003', 'BATCH-LKA-2026-03', 'CMP-CAM-01', 'Optical Alignment', 'Closed', 'Minor', 4, 'Lane Misclassification', 'CA: Recalibrate Camera Fixture', '2026-09-12T16:00:00Z'),
    ('DEF-2026-005', 'QI-2026-004', 'BATCH-AEB-2026-04', 'CMP-ECU-01', 'Power Integrity', 'Contained', 'Critical', 6, 'False Braking', 'CA: ECU Voltage Filter Revision', '2026-10-10T17:15:00Z'),
    ('DEF-2026-006', 'QI-2026-006', 'BATCH-BSD-2026-07', 'CMP-RAD-02', 'RF Interference', 'Closed', 'Major', 5, 'Blind Spot False Alert', 'CA: Shielding Gasket Upgrade', '2026-01-18T16:00:00Z'),
    ('DEF-2026-007', 'QI-2026-007', 'BATCH-DMS-2026-08', 'CMP-CAM-02', 'IR Emitter Drift', 'Closed', 'Minor', 3, 'Gaze Tracking Drop', 'CA: LED Current Compensation', '2026-02-14T16:00:00Z'),
    ('DEF-2026-008', 'QI-2026-008', 'BATCH-PAS-2026-09', 'CMP-ECU-03', 'Memory Overflow', 'Contained', 'Critical', 7, 'Parking Sensor Freeze', 'CA: Firmware Heap Fix', '2026-03-11T16:00:00Z'),
    ('DEF-2026-009', 'QI-2026-009', 'BATCH-AEB-2026-10', 'CMP-CAM-01', 'Lens Contamination', 'Closed', 'Critical', 9, 'False Braking', 'CA: Cleanroom Purge Step', '2026-04-09T16:00:00Z'),
    ('DEF-2026-010', 'QI-2026-010', 'BATCH-LKA-2026-11', 'CMP-ULT-01', 'Connector Pin Bent', 'Closed', 'Minor', 4, 'Lane Misclassification', 'CA: Automated Pin Vision Check', '2026-05-19T16:00:00Z'),
    ('DEF-2026-011', 'QI-2026-011', 'BATCH-ACC-2026-12', 'CMP-RAD-01', 'Phase Calibration', 'Closed', 'Major', 2, 'Target Vehicle Missed', 'CA: Radar Chamber Re-tune', '2026-06-22T16:00:00Z'),
    ('DEF-2026-012', 'QI-2026-012', 'BATCH-BSD-2026-13', 'CMP-RAD-02', 'Solder Void', 'Open', 'Critical', 8, 'Blind Spot Missed Vehicle', 'CA: Reflow Profile Adjustment', '2026-07-15T16:00:00Z'),
    ('DEF-2026-013', 'QI-2026-014', 'BATCH-PAS-2026-15', 'CMP-ULT-01', 'Acoustic Damping', 'Closed', 'Major', 6, 'Parking Distance Error', 'CA: Ultrasonic Housing Seal', '2026-08-25T16:00:00Z'),
    ('DEF-2026-014', 'QI-2026-015', 'BATCH-BSD-2026-16', 'CMP-ECU-02', 'CAN Communication', 'Open', 'Major', 5, 'Blind Spot False Alert', 'CA: ECU CAN-FD Timing Patch', '2026-09-28T16:00:00Z'),
    ('DEF-2026-015', 'QI-2026-016', 'BATCH-DMS-2026-17', 'CMP-CAM-02', 'Optical Alignment', 'Closed', 'Minor', 2, 'Gaze Tracking Drop', 'CA: Recalibrate IR Fixture', '2026-11-28T16:00:00Z');`,

  `INSERT INTO fact_production_cost VALUES
    ('COST-AEB-01', 'BATCH-AEB-2026-01', 'PLT-CHN-01', 'PRD-AEB-100', '2026-11-15T08:00:00Z', 87500.00, 125000.00, 'EUR'),
    ('COST-ACC-02', 'BATCH-ACC-2026-02', 'PLT-PUN-02', 'PRD-ACC-300', '2026-11-16T08:00:00Z', 64000.00, 92000.00, 'EUR'),
    ('COST-LKA-03', 'BATCH-LKA-2026-03', 'PLT-CHN-01', 'PRD-LKA-200', '2026-09-12T08:00:00Z', 71000.00, 102000.00, 'EUR'),
    ('COST-AEB-04', 'BATCH-AEB-2026-04', 'PLT-CHN-01', 'PRD-AEB-100', '2026-10-10T08:00:00Z', 84000.00, 119000.00, 'EUR'),
    ('COST-ACC-05', 'BATCH-ACC-2026-05', 'PLT-STR-03', 'PRD-ACC-300', '2026-10-20T08:00:00Z', 52000.00, 78000.00, 'EUR'),
    ('COST-BSD-06', 'BATCH-BSD-2026-07', 'PLT-PUN-02', 'PRD-BSD-400', '2026-01-18T08:00:00Z', 68000.00, 98000.00, 'EUR'),
    ('COST-DMS-07', 'BATCH-DMS-2026-08', 'PLT-STR-03', 'PRD-DMS-500', '2026-02-14T08:00:00Z', 59000.00, 86000.00, 'EUR'),
    ('COST-PAS-08', 'BATCH-PAS-2026-09', 'PLT-PUN-02', 'PRD-PAS-600', '2026-03-11T08:00:00Z', 61000.00, 89000.00, 'EUR'),
    ('COST-AEB-09', 'BATCH-AEB-2026-10', 'PLT-CHN-01', 'PRD-AEB-100', '2026-04-09T08:00:00Z', 91000.00, 131000.00, 'EUR'),
    ('COST-LKA-10', 'BATCH-LKA-2026-11', 'PLT-CHN-01', 'PRD-LKA-200', '2026-05-19T08:00:00Z', 74500.00, 108000.00, 'EUR'),
    ('COST-ACC-11', 'BATCH-ACC-2026-12', 'PLT-STR-03', 'PRD-ACC-300', '2026-06-22T08:00:00Z', 69000.00, 99500.00, 'EUR'),
    ('COST-BSD-12', 'BATCH-BSD-2026-13', 'PLT-PUN-02', 'PRD-BSD-400', '2026-07-15T08:00:00Z', 81000.00, 116000.00, 'EUR'),
    ('COST-DMS-13', 'BATCH-DMS-2026-14', 'PLT-STR-03', 'PRD-DMS-500', '2026-08-07T08:00:00Z', 55000.00, 81000.00, 'EUR'),
    ('COST-PAS-14', 'BATCH-PAS-2026-15', 'PLT-CHN-01', 'PRD-PAS-600', '2026-08-25T08:00:00Z', 67000.00, 96000.00, 'EUR'),
    ('COST-BSD-15', 'BATCH-BSD-2026-16', 'PLT-PUN-02', 'PRD-BSD-400', '2026-09-28T08:00:00Z', 72000.00, 104000.00, 'EUR'),
    ('COST-DMS-16', 'BATCH-DMS-2026-17', 'PLT-STR-03', 'PRD-DMS-500', '2026-11-28T08:00:00Z', 63000.00, 91000.00, 'EUR');`,

  `INSERT INTO fact_purchase_order VALUES
    ('PO-2026-9001', 'CUST-A', 'PRD-AEB-100', 'SHP-2026-501', '2026-11-01T09:00:00Z', '2026-11-20T06:00:00Z', 400),
    ('PO-2026-9002', 'CUST-B', 'PRD-ACC-300', 'SHP-2026-502', '2026-11-05T11:30:00Z', '2026-11-22T07:30:00Z', 250),
    ('PO-2026-9003', 'CUST-A', 'PRD-LKA-200', 'SHP-2026-503', '2026-09-18T10:00:00Z', '2026-09-28T08:00:00Z', 320),
    ('PO-2026-9004', 'CUST-B', 'PRD-AEB-100', 'SHP-2026-504', '2026-10-14T14:00:00Z', '2026-10-25T09:00:00Z', 360),
    ('PO-2026-9005', 'CUST-C', 'PRD-BSD-400', 'SHP-2026-505', '2026-01-22T09:00:00Z', '2026-02-02T09:00:00Z', 380),
    ('PO-2026-9006', 'CUST-D', 'PRD-DMS-500', 'SHP-2026-506', '2026-02-19T10:00:00Z', '2026-03-01T09:00:00Z', 290),
    ('PO-2026-9007', 'CUST-E', 'PRD-PAS-600', 'SHP-2026-507', '2026-03-16T11:00:00Z', '2026-03-27T09:00:00Z', 440),
    ('PO-2026-9008', 'CUST-A', 'PRD-AEB-100', 'SHP-2026-508', '2026-04-12T08:30:00Z', '2026-04-24T09:00:00Z', 510),
    ('PO-2026-9009', 'CUST-C', 'PRD-LKA-200', 'SHP-2026-509', '2026-05-21T13:00:00Z', '2026-06-02T09:00:00Z', 410),
    ('PO-2026-9010', 'CUST-D', 'PRD-ACC-300', 'SHP-2026-510', '2026-06-25T09:00:00Z', '2026-07-06T09:00:00Z', 340),
    ('PO-2026-9011', 'CUST-E', 'PRD-BSD-400', 'SHP-2026-511', '2026-07-18T10:00:00Z', '2026-07-29T09:00:00Z', 470),
    ('PO-2026-9012', 'CUST-B', 'PRD-PAS-600', 'SHP-2026-512', '2026-08-27T11:00:00Z', '2026-09-07T09:00:00Z', 490),
    ('PO-2026-9013', 'CUST-C', 'PRD-DMS-500', 'SHP-2026-513', '2026-11-30T10:00:00Z', '2026-12-10T09:00:00Z', 330);`,

  `INSERT INTO fact_revenue VALUES
    ('REV-9001-1', 'PO-2026-9001', 'CUST-A', 'PRD-AEB-100', '2026-11-20T06:00:00Z', 240000.00, 'EUR'),
    ('REV-9002-1', 'PO-2026-9002', 'CUST-B', 'PRD-ACC-300', '2026-11-22T07:30:00Z', 185000.00, 'EUR'),
    ('REV-9003-1', 'PO-2026-9003', 'CUST-A', 'PRD-LKA-200', '2026-09-28T08:00:00Z', 160000.00, 'EUR'),
    ('REV-9004-1', 'PO-2026-9004', 'CUST-B', 'PRD-AEB-100', '2026-10-25T09:00:00Z', 216000.00, 'EUR'),
    ('REV-9005-1', 'PO-2026-9005', 'CUST-C', 'PRD-BSD-400', '2026-02-02T09:00:00Z', 198000.00, 'EUR'),
    ('REV-9006-1', 'PO-2026-9006', 'CUST-D', 'PRD-DMS-500', '2026-03-01T09:00:00Z', 154000.00, 'EUR'),
    ('REV-9007-1', 'PO-2026-9007', 'CUST-E', 'PRD-PAS-600', '2026-03-27T09:00:00Z', 176000.00, 'EUR'),
    ('REV-9008-1', 'PO-2026-9008', 'CUST-A', 'PRD-AEB-100', '2026-04-24T09:00:00Z', 295000.00, 'EUR'),
    ('REV-9009-1', 'PO-2026-9009', 'CUST-C', 'PRD-LKA-200', '2026-06-02T09:00:00Z', 212000.00, 'EUR'),
    ('REV-9010-1', 'PO-2026-9010', 'CUST-D', 'PRD-ACC-300', '2026-07-06T09:00:00Z', 228000.00, 'EUR'),
    ('REV-9011-1', 'PO-2026-9011', 'CUST-E', 'PRD-BSD-400', '2026-07-29T09:00:00Z', 246000.00, 'EUR'),
    ('REV-9012-1', 'PO-2026-9012', 'CUST-B', 'PRD-PAS-600', '2026-09-07T09:00:00Z', 194000.00, 'EUR'),
    ('REV-9013-1', 'PO-2026-9013', 'CUST-C', 'PRD-DMS-500', '2026-12-10T09:00:00Z', 178000.00, 'EUR');`,

  `INSERT INTO fact_validation_test VALUES
    ('TC_AEB_001', 'FTR-AEB-01', 'PRD-AEB-100', '2026-11-18T10:30:00Z', 'Failed', 'False Braking'),
    ('TC_LKA_002', 'FTR-LKA-02', 'PRD-LKA-200', '2026-11-19T14:00:00Z', 'Passed', 'Lane Misclassification'),
    ('TC_ACC_003', 'FTR-ACC-03', 'PRD-ACC-300', '2026-11-20T09:15:00Z', 'Passed', 'Target Vehicle Missed'),
    ('TC_AEB_004', 'FTR-AEB-01', 'PRD-AEB-100', '2026-10-12T11:00:00Z', 'Passed', 'False Braking'),
    ('TC_ACC_005', 'FTR-ACC-03', 'PRD-ACC-300', '2026-10-22T15:00:00Z', 'Blocked', 'Target Vehicle Missed'),
    ('TC_BSD_006', 'FTR-BSD-04', 'PRD-BSD-400', '2026-02-10T10:00:00Z', 'Passed', 'Blind Spot False Alert'),
    ('TC_DMS_007', 'FTR-DMS-05', 'PRD-DMS-500', '2026-03-14T11:30:00Z', 'Passed', 'Gaze Tracking Drop'),
    ('TC_PAS_008', 'FTR-PAS-06', 'PRD-PAS-600', '2026-04-08T09:00:00Z', 'Failed', 'Parking Sensor Freeze'),
    ('TC_AEB_009', 'FTR-AEB-01', 'PRD-AEB-100', '2026-05-12T14:20:00Z', 'Passed', 'False Braking'),
    ('TC_LKA_010', 'FTR-LKA-02', 'PRD-LKA-200', '2026-06-18T16:00:00Z', 'Passed', 'Lane Misclassification'),
    ('TC_ACC_011', 'FTR-ACC-03', 'PRD-ACC-300', '2026-07-21T10:45:00Z', 'Passed', 'Target Vehicle Missed'),
    ('TC_BSD_012', 'FTR-BSD-04', 'PRD-BSD-400', '2026-08-19T13:15:00Z', 'Failed', 'Blind Spot Missed Vehicle'),
    ('TC_DMS_013', 'FTR-DMS-05', 'PRD-DMS-500', '2026-09-15T15:30:00Z', 'Passed', 'Gaze Tracking Drop'),
    ('TC_PAS_014', 'FTR-PAS-06', 'PRD-PAS-600', '2026-12-04T11:00:00Z', 'Passed', 'Parking Distance Error');`,

  `INSERT INTO fact_warranty_claim VALUES
    ('WC-2026-7001', 'PRD-AEB-100', 'CUST-A', '2026-11-28T12:00:00Z', 18500.00, 'EUR', 'False Braking', 'Open'),
    ('WC-2026-7002', 'PRD-LKA-200', 'CUST-A', '2026-10-08T09:30:00Z', 6200.00, 'EUR', 'Lane Misclassification', 'Closed'),
    ('WC-2026-7003', 'PRD-ACC-300', 'CUST-B', '2026-12-01T14:15:00Z', 9400.00, 'EUR', 'Target Vehicle Missed', 'In Review'),
    ('WC-2026-7004', 'PRD-BSD-400', 'CUST-C', '2026-03-19T10:00:00Z', 11200.00, 'EUR', 'Blind Spot False Alert', 'Closed'),
    ('WC-2026-7005', 'PRD-PAS-600', 'CUST-E', '2026-05-11T15:45:00Z', 14800.00, 'EUR', 'Parking Sensor Freeze', 'Closed'),
    ('WC-2026-7006', 'PRD-AEB-100', 'CUST-B', '2026-06-29T11:20:00Z', 16400.00, 'EUR', 'False Braking', 'Closed'),
    ('WC-2026-7007', 'PRD-BSD-400', 'CUST-E', '2026-08-22T13:10:00Z', 19700.00, 'EUR', 'Blind Spot Missed Vehicle', 'Open'),
    ('WC-2026-7008', 'PRD-DMS-500', 'CUST-D', '2026-09-30T16:00:00Z', 5300.00, 'EUR', 'Gaze Tracking Drop', 'In Review'),
    ('WC-2026-7009', 'PRD-ACC-300', 'CUST-D', '2026-11-12T09:40:00Z', 8100.00, 'EUR', 'Target Vehicle Missed', 'Closed');`,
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
