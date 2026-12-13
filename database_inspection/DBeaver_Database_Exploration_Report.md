# DBeaver & DuckDB Database Exploration Report

**Project:** Enterprise AI Analytics (EAA)  
**Environment:** Windows 11, Node.js 22.18.0, Python 3.10.11, Cube Core 1.8.39, `@duckdb/node-api`  
**Inspection Database:** `D:\AI Analysis Valeo\Enterprise_AI_Analytics\database_inspection\automotive_synthetic_inspection.duckdb`  
**Authoritative Seed Script:** `D:\AI Analysis Valeo\Enterprise_AI_Analytics\cube_core\scripts\seed_duckdb.js`  
**Original Locked Database (Untouched):** `D:\AI Analysis Valeo\Enterprise_AI_Analytics\cube_core\data\automotive_synthetic.duckdb`

---

## 1. Executive Summary

DBeaver Community Edition **26.3.0** was installed from the official `DBeaver.DBeaver.Community` package (`https://dbeaver.io` / GitHub release `dbeaver-ce-26.3.0-windows-x86_64.exe`). Because the running Cube Core 1.8.39 service on port `4000` holds an exclusive Windows OS file lock on `cube_core\data\automotive_synthetic.duckdb`, an isolated inspection database was generated at `database_inspection\automotive_synthetic_inspection.duckdb` directly from `cube_core\scripts\seed_duckdb.js`.

All **15 physical tables** (7 dimension tables, 8 fact tables, 93 total columns, 0 views), primary keys, foreign keys, and **12 read-only SQL exploration queries** were verified against `automotive_synthetic_inspection.duckdb` opened in `READ_ONLY` mode. All five existing application services on ports `4000`, `4001`, `4002`, `8000`, and `5173` remained running and healthy without interruption.

---

## 2. File-Lock & Isolation Verification

- **Lock Check:** Opening `cube_core\data\automotive_synthetic.duckdb` in `READ_ONLY` mode from Node.js failed as expected with:
  `IO Error: Cannot open file "./data/automotive_synthetic.duckdb": The process cannot access the file because it is being used by another process.`
- **Locking Process:** `C:\Program Files\nodejs\node.exe` (PID `2124`, Cube Core on port `4000`).
- **Isolation Guarantee:** `cube_core\data\automotive_synthetic.duckdb` was not modified, copied while locked, or unlocked. Cube Core on port `4000` was not stopped or restarted.
- **Equivalence Note:** `database_inspection\create_inspection_db.js` invokes `cube_core\scripts\seed_duckdb.js` logic with `DB_PATH` redirected to `database_inspection\automotive_synthetic_inspection.duckdb`. Schema and row counts match the authoritative seed script (`15` tables: `7` dimensions, `8` facts). Because the live file on port `4000` is exclusively locked at the OS level, direct byte-level comparison against the live file was not performed; equivalence is established via the shared `seed_duckdb.js` source.

---

## 3. DBeaver Installation & Read-Only Connection Details

| Property | Value |
| --- | --- |
| **Application** | DBeaver Community Edition `26.3.0` (`DBeaver.DBeaver.Community`) |
| **Executable Path** | `C:\Users\MANIKANDAN\AppData\Local\DBeaver\dbeaver.exe` |
| **Driver** | DuckDB (`duckdb_jdbc`) |
| **Database File** | `D:\AI Analysis Valeo\Enterprise_AI_Analytics\database_inspection\automotive_synthetic_inspection.duckdb` |
| **Connection Name** | `EAA_Automotive_Inspection_RO` |
| **Access Mode** | Read-Only (`readOnly=true` / `access_mode=READ_ONLY`) |
| **CLI Connection String** | `driver=duckdb_jdbc\|database=D:\AI Analysis Valeo\Enterprise_AI_Analytics\database_inspection\automotive_synthetic_inspection.duckdb\|name=EAA_Automotive_Inspection_RO\|readOnly=true\|openConsole=true\|connect=true` |
| **SQL Script File** | `D:\AI Analysis Valeo\Enterprise_AI_Analytics\database_inspection\exploration_queries.sql` |

> **GUI Verification Note:** DBeaver is a native Windows desktop application. Antigravity's browser subagent only captures webview content, so DBeaver desktop GUI screenshots were not captured or fabricated. DBeaver was launched via `dbeaver.exe -con ...` and verified running as a live Windows process. On first connection in DBeaver GUI, DBeaver downloads/caches the `duckdb_jdbc` driver automatically if not yet cached.

---

## 4. Physical Table Inventory (15 Tables, 0 Views)

| # | Table Name | Type | Row Count | Columns | Primary Key |
| --- | --- | --- | ---: | ---: | --- |
| 1 | `dim_adas_feature` | Dimension (`BASE TABLE`) | 3 | 5 | `featureID` |
| 2 | `dim_component` | Dimension (`BASE TABLE`) | 5 | 5 | `componentID` |
| 3 | `dim_customer` | Dimension (`BASE TABLE`) | 2 | 5 | `customerID` |
| 4 | `dim_plant` | Dimension (`BASE TABLE`) | 3 | 6 | `plantID` |
| 5 | `dim_product` | Dimension (`BASE TABLE`) | 3 | 5 | `productID` |
| 6 | `dim_production_line` | Dimension (`BASE TABLE`) | 3 | 3 | `productionLineID` |
| 7 | `dim_supplier` | Dimension (`BASE TABLE`) | 3 | 4 | `supplierID` |
| 8 | `fact_defect` | Fact (`BASE TABLE`) | 5 | 11 | `defectID` |
| 9 | `fact_production_batch` | Fact (`BASE TABLE`) | 6 | 8 | `batchNumber` |
| 10 | `fact_production_cost` | Fact (`BASE TABLE`) | 5 | 8 | `costID` |
| 11 | `fact_purchase_order` | Fact (`BASE TABLE`) | 4 | 7 | `purchaseOrderID` |
| 12 | `fact_quality_inspection` | Fact (`BASE TABLE`) | 5 | 5 | `inspectionID` |
| 13 | `fact_revenue` | Fact (`BASE TABLE`) | 4 | 7 | `revenueID` |
| 14 | `fact_validation_test` | Fact (`BASE TABLE`) | 5 | 6 | `testCaseID` |
| 15 | `fact_warranty_claim` | Fact (`BASE TABLE`) | 3 | 8 | `claimID` |

**Total:** 15 `BASE TABLE`s, 93 columns, 0 views in schema `main`.

---

## 5. Mapping Between Physical DuckDB Tables and Cube Models

Inspected across all eight Cube schema YAML files in `cube_core\model\cubes\`:

| Cube Model | Physical DuckDB Source Table(s) | Configured Joins |
| --- | --- | --- |
| `Production` | `fact_production_batch` + `dim_product`, `dim_production_line`, `dim_plant` | `Quality`, `Product` |
| `Quality` | `fact_quality_inspection` + `fact_defect` | `Production` |
| `Product` | `dim_product` | — |
| `Finance` | `fact_production_cost` `UNION ALL` `fact_revenue` | `Product` |
| `Sales` | `fact_purchase_order` + `dim_customer`, `dim_product` | `Product` |
| `Supplier` | `dim_supplier` | — |
| `ADASValidation` | `fact_validation_test` + `dim_adas_feature`, `dim_product` | `Product` |
| `Warranty` | `fact_warranty_claim` + `dim_product`, `dim_customer` | `Product` |

---

## 6. Verified Table Columns & Foreign Key Constraints

### Dimension Tables

- **`dim_adas_feature`**: `featureID (VARCHAR, NOT NULL)`, `featureName (VARCHAR, NOT NULL)`, `productID (VARCHAR, NOT NULL)`, `ecuComponentID (VARCHAR, NOT NULL)`, `sensorComponentID (VARCHAR, NOT NULL)`  
  - PK: `featureID` | FKs: `productID -> dim_product(productID)`, `ecuComponentID -> dim_component(componentID)`, `sensorComponentID -> dim_component(componentID)`
- **`dim_component`**: `componentID (VARCHAR, NOT NULL)`, `componentName (VARCHAR, NOT NULL)`, `componentType (VARCHAR, NOT NULL)`, `productID (VARCHAR, NOT NULL)`, `supplierID (VARCHAR, NOT NULL)`  
  - PK: `componentID` | FKs: `productID -> dim_product(productID)`, `supplierID -> dim_supplier(supplierID)`
- **`dim_customer`**: `customerID (VARCHAR, NOT NULL)`, `customerName (VARCHAR, NOT NULL)`, `customerSegment (VARCHAR, NOT NULL)`, `country (VARCHAR, NOT NULL)`, `region (VARCHAR, NOT NULL)`  
  - PK: `customerID`
- **`dim_plant`**: `plantID (VARCHAR, NOT NULL)`, `plantName (VARCHAR, NOT NULL)`, `country (VARCHAR, NOT NULL)`, `region (VARCHAR, NOT NULL)`, `departmentName (VARCHAR, NOT NULL)`, `businessUnit (VARCHAR, NOT NULL)`  
  - PK: `plantID`
- **`dim_product`**: `productID (VARCHAR, NOT NULL)`, `productName (VARCHAR, NOT NULL)`, `productCategory (VARCHAR, NOT NULL)`, `productVersion (VARCHAR, NOT NULL)`, `storedPlantID (VARCHAR, NOT NULL)`  
  - PK: `productID` | FK: `storedPlantID -> dim_plant(plantID)`
- **`dim_production_line`**: `productionLineID (VARCHAR, NOT NULL)`, `lineName (VARCHAR, NOT NULL)`, `plantID (VARCHAR, NOT NULL)`  
  - PK: `productionLineID` | FK: `plantID -> dim_plant(plantID)`
- **`dim_supplier`**: `supplierID (VARCHAR, NOT NULL)`, `supplierName (VARCHAR, NOT NULL)`, `supplierCountry (VARCHAR, NOT NULL)`, `supplierRating (DECIMAL(3,2), NOT NULL)`  
  - PK: `supplierID`

### Fact Tables

- **`fact_defect`**: `defectID (VARCHAR, NOT NULL)`, `inspectionID (VARCHAR, NOT NULL)`, `batchNumber (VARCHAR, NOT NULL)`, `componentID (VARCHAR, NOT NULL)`, `defectType (VARCHAR, NOT NULL)`, `defectStatus (VARCHAR, NOT NULL)`, `severity (VARCHAR, NOT NULL)`, `defectQuantity (INTEGER, NOT NULL)`, `failureMode (VARCHAR, NOT NULL)`, `correctiveAction (VARCHAR, NOT NULL)`, `detectedDate (TIMESTAMP, NOT NULL)`  
  - PK: `defectID` | FKs: `inspectionID -> fact_quality_inspection(inspectionID)`, `batchNumber -> fact_production_batch(batchNumber)`, `componentID -> dim_component(componentID)`
- **`fact_production_batch`**: `batchNumber (VARCHAR, NOT NULL)`, `workOrderID (VARCHAR, NOT NULL)`, `productID (VARCHAR, NOT NULL)`, `productionLineID (VARCHAR, NOT NULL)`, `plantID (VARCHAR, NOT NULL)`, `productionDate (TIMESTAMP, NOT NULL)`, `productionQuantity (INTEGER, NOT NULL)`, `productionStatus (VARCHAR, NOT NULL)`  
  - PK: `batchNumber` | FKs: `productID -> dim_product(productID)`, `plantID -> dim_plant(plantID)`, `productionLineID -> dim_production_line(productionLineID)`
- **`fact_production_cost`**: `costID (VARCHAR, NOT NULL)`, `batchNumber (VARCHAR, NOT NULL)`, `plantID (VARCHAR, NOT NULL)`, `productID (VARCHAR, NOT NULL)`, `costDate (TIMESTAMP, NOT NULL)`, `materialCost (DECIMAL(12,2), NOT NULL)`, `productionCost (DECIMAL(12,2), NOT NULL)`, `currency (VARCHAR, NOT NULL)`  
  - PK: `costID` | FKs: `batchNumber -> fact_production_batch(batchNumber)`, `plantID -> dim_plant(plantID)`, `productID -> dim_product(productID)`
- **`fact_purchase_order`**: `purchaseOrderID (VARCHAR, NOT NULL)`, `customerID (VARCHAR, NOT NULL)`, `productID (VARCHAR, NOT NULL)`, `shipmentID (VARCHAR, NOT NULL)`, `orderDate (TIMESTAMP, NOT NULL)`, `shipmentDate (TIMESTAMP, NOT NULL)`, `orderQuantity (INTEGER, NOT NULL)`  
  - PK: `purchaseOrderID` | FKs: `customerID -> dim_customer(customerID)`, `productID -> dim_product(productID)`
- **`fact_quality_inspection`**: `inspectionID (VARCHAR, NOT NULL)`, `batchNumber (VARCHAR, NOT NULL)`, `plantID (VARCHAR, NOT NULL)`, `inspectionDate (TIMESTAMP, NOT NULL)`, `defectRate (DECIMAL(6,2), NOT NULL)`  
  - PK: `inspectionID` | FKs: `batchNumber -> fact_production_batch(batchNumber)`, `plantID -> dim_plant(plantID)`
- **`fact_revenue`**: `revenueID (VARCHAR, NOT NULL)`, `purchaseOrderID (VARCHAR, NOT NULL)`, `customerID (VARCHAR, NOT NULL)`, `productID (VARCHAR, NOT NULL)`, `revenueDate (TIMESTAMP, NOT NULL)`, `revenueAmount (DECIMAL(12,2), NOT NULL)`, `currency (VARCHAR, NOT NULL)`  
  - PK: `revenueID` | FKs: `customerID -> dim_customer(customerID)`, `productID -> dim_product(productID)`, `purchaseOrderID -> fact_purchase_order(purchaseOrderID)`
- **`fact_validation_test`**: `testCaseID (VARCHAR, NOT NULL)`, `featureID (VARCHAR, NOT NULL)`, `productID (VARCHAR, NOT NULL)`, `testDate (TIMESTAMP, NOT NULL)`, `testStatus (VARCHAR, NOT NULL)`, `failureMode (VARCHAR, NOT NULL)`  
  - PK: `testCaseID` | FKs: `featureID -> dim_adas_feature(featureID)`, `productID -> dim_product(productID)`
- **`fact_warranty_claim`**: `claimID (VARCHAR, NOT NULL)`, `productID (VARCHAR, NOT NULL)`, `customerID (VARCHAR, NOT NULL)`, `claimDate (TIMESTAMP, NOT NULL)`, `warrantyAmount (DECIMAL(12,2), NOT NULL)`, `currency (VARCHAR, NOT NULL)`, `failureMode (VARCHAR, NOT NULL)`, `claimStatus (VARCHAR, NOT NULL)`  
  - PK: `claimID` | FKs: `productID -> dim_product(productID)`, `customerID -> dim_customer(customerID)`

---

## 7. Read-Only SQL Exploration Query Results (Q1–Q12)

All 12 queries in `database_inspection\exploration_queries.sql` were executed via `database_inspection\run_exploration_queries.js` with `{ access_mode: "READ_ONLY" }` and exited with code `0`.

- **Q1 (Physical Tables):** 15 `BASE TABLE`s in `main`, 0 views.
- **Q2 (Table Row Counts):** `dim_adas_feature` (3), `dim_component` (5), `dim_customer` (2), `dim_plant` (3), `dim_product` (3), `dim_production_line` (3), `dim_supplier` (3), `fact_defect` (5), `fact_production_batch` (6), `fact_production_cost` (5), `fact_purchase_order` (4), `fact_quality_inspection` (5), `fact_revenue` (4), `fact_validation_test` (5), `fact_warranty_claim` (3).
- **Q3 (`fact_production_batch` sample, limit 20):** 6 rows (`BATCH-ACC-2026-02`: 350, `BATCH-ACC-2026-05`: 260, `BATCH-AEB-2026-01`: 500, `BATCH-AEB-2026-04`: 480, `BATCH-LKA-2026-03`: 420, `BATCH-LKA-2026-06`: 390 `In Progress`).
- **Q4 (`information_schema.columns`):** 93 columns across 15 tables.
- **Q5 (Production by Plant):**
  - `PLT-CHN-01` (Chennai Plant): 3 batches, `1,400` units
  - `PLT-PUN-02` (Pune Plant): 2 batches, `740` units
  - `PLT-STR-03` (Stuttgart Plant): 1 batch, `260` units
- **Q6 (Defects by Plant):**
  - Chennai (`PLT-CHN-01`): 3 inspections, `27` defects
  - Pune (`PLT-PUN-02`): 1 inspection, `3` defects
  - Stuttgart (`PLT-STR-03`): 1 inspection, `0` defects
- **Q7 (Defects by Type & Severity):**
  - `Optical Alignment` (`Critical`): `12`
  - `Power Integrity` (`Critical`): `6`
  - `Software Calibration` (`Major`): `5`
  - `Optical Alignment` (`Minor`): `4`
  - `CAN Communication` (`Major`): `3`
- **Q8 (Batches + Inspections):** 6 rows; `BATCH-LKA-2026-06` (`In Progress`) has `inspectionID: null` and `defect_quantity: 0`; `BATCH-ACC-2026-05` has `QI-2026-005`, `defectRate: 0.60`, and `defect_quantity: 0`.
- **Q9 (Supplier Performance):**
  - `SUP-102` (MicroRadar GmbH): rating `4.80`, `2` components
  - `SUP-101` (OptiSense Photonics): rating `4.60`, `1` component
  - `SUP-103` (SiliconDrive Corp): rating `4.40`, `2` components
- **Q10 (ADAS Validation Tests):** 5 tests (`TC_ACC_003` Passed, `TC_ACC_005` Blocked, `TC_AEB_001` Failed, `TC_AEB_004` Passed, `TC_LKA_002` Passed).
- **Q11 (Warranty Claims):** `WC-2026-7001` Open (`18,500.00 EUR`), `WC-2026-7003` In Review (`9,400.00 EUR`), `WC-2026-7002` Closed (`6,200.00 EUR`).
- **Q12 (Cost & Revenue by Product, non-fanout CTEs):**
  - `PRD-ACC-300`: material `116,000.00`, production `170,000.00`, revenue `185,000.00`
  - `PRD-AEB-100`: material `171,500.00`, production `244,000.00`, revenue `456,000.00`
  - `PRD-LKA-200`: material `71,000.00`, production `102,000.00`, revenue `160,000.00`

---

## 8. Deliverables Created

- `database_inspection\create_inspection_db.js`
- `database_inspection\automotive_synthetic_inspection.duckdb`
- `database_inspection\exploration_queries.sql`
- `database_inspection\run_exploration_queries.js`
- `database_inspection\DBeaver_Database_Exploration_Report.md`
