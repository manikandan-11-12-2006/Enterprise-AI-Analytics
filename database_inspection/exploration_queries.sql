-- Enterprise AI Analytics (EAA) - Safe Read-Only DuckDB Exploration Queries
-- Database: automotive_synthetic_inspection.duckdb (Read-Only)
-- Note: Do NOT run INSERT, UPDATE, DELETE, DROP, or ALTER statements.

-- 1. List all physical tables
SELECT table_schema, table_name, table_type
FROM information_schema.tables
WHERE table_schema = 'main'
ORDER BY table_name;

-- 2. Count records in every table (exact counts via union or per-table)
SELECT 'dim_adas_feature' AS table_name, COUNT(*) AS row_count FROM dim_adas_feature
UNION ALL SELECT 'dim_component', COUNT(*) FROM dim_component
UNION ALL SELECT 'dim_customer', COUNT(*) FROM dim_customer
UNION ALL SELECT 'dim_plant', COUNT(*) FROM dim_plant
UNION ALL SELECT 'dim_product', COUNT(*) FROM dim_product
UNION ALL SELECT 'dim_production_line', COUNT(*) FROM dim_production_line
UNION ALL SELECT 'dim_supplier', COUNT(*) FROM dim_supplier
UNION ALL SELECT 'fact_defect', COUNT(*) FROM fact_defect
UNION ALL SELECT 'fact_production_batch', COUNT(*) FROM fact_production_batch
UNION ALL SELECT 'fact_production_cost', COUNT(*) FROM fact_production_cost
UNION ALL SELECT 'fact_purchase_order', COUNT(*) FROM fact_purchase_order
UNION ALL SELECT 'fact_quality_inspection', COUNT(*) FROM fact_quality_inspection
UNION ALL SELECT 'fact_revenue', COUNT(*) FROM fact_revenue
UNION ALL SELECT 'fact_validation_test', COUNT(*) FROM fact_validation_test
UNION ALL SELECT 'fact_warranty_claim', COUNT(*) FROM fact_warranty_claim
ORDER BY table_name;

-- 3. Display first 20 records from fact_production_batch (adjust table name as needed)
SELECT * FROM fact_production_batch ORDER BY batchNumber LIMIT 20;

-- 4. Inspect column names and data types across all tables
SELECT table_name, ordinal_position, column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema = 'main'
ORDER BY table_name, ordinal_position;

-- 5. Production quantity by plant (Grain: Plant aggregated from fact_production_batch)
SELECT p.plantID, p.plantName, p.country,
       COUNT(b.batchNumber) AS batch_count,
       SUM(b.productionQuantity) AS total_production_quantity
FROM fact_production_batch b
JOIN dim_plant p ON b.plantID = p.plantID
GROUP BY p.plantID, p.plantName, p.country
ORDER BY total_production_quantity DESC;

-- 6. Defect quantity by plant (Grain: Plant aggregated from fact_defect via fact_quality_inspection)
SELECT p.plantID, p.plantName,
       COUNT(DISTINCT qi.inspectionID) AS inspection_count,
       COALESCE(SUM(d.defectQuantity), 0) AS total_defect_quantity
FROM fact_quality_inspection qi
JOIN dim_plant p ON qi.plantID = p.plantID
LEFT JOIN fact_defect d ON qi.inspectionID = d.inspectionID
GROUP BY p.plantID, p.plantName
ORDER BY total_defect_quantity DESC;

-- 7. Defect quantity by defect type (Grain: Defect type & severity)
SELECT defectType, severity,
       COUNT(*) AS defect_records,
       SUM(defectQuantity) AS total_defect_quantity
FROM fact_defect
GROUP BY defectType, severity
ORDER BY total_defect_quantity DESC;

-- 8. Production batches and their associated quality inspections (Grain: Batch / Inspection)
SELECT b.batchNumber, p.plantName, b.productID, b.productionQuantity,
       qi.inspectionID, qi.inspectionDate,
       qi.defectRate AS stored_inspection_defect_rate,
       COALESCE(SUM(d.defectQuantity), 0) AS defect_quantity
FROM fact_production_batch b
JOIN dim_plant p ON b.plantID = p.plantID
LEFT JOIN fact_quality_inspection qi ON b.batchNumber = qi.batchNumber
LEFT JOIN fact_defect d ON qi.inspectionID = d.inspectionID
GROUP BY b.batchNumber, p.plantName, b.productID, b.productionQuantity,
         qi.inspectionID, qi.inspectionDate, qi.defectRate
ORDER BY b.batchNumber;

-- 9. Supplier performance (Grain: Supplier)
SELECT s.supplierID, s.supplierName, s.supplierCountry, s.supplierRating,
       COUNT(c.componentID) AS supplied_component_count
FROM dim_supplier s
LEFT JOIN dim_component c ON s.supplierID = c.supplierID
GROUP BY s.supplierID, s.supplierName, s.supplierCountry, s.supplierRating
ORDER BY s.supplierRating DESC;

-- 10. ADAS validation results (Grain: Validation test case)
SELECT vt.testCaseID, af.featureName, p.productName,
       vt.testStatus, vt.failureMode, vt.testDate
FROM fact_validation_test vt
JOIN dim_adas_feature af ON vt.featureID = af.featureID
JOIN dim_product p ON vt.productID = p.productID
ORDER BY vt.testCaseID;

-- 11. Warranty claims (Grain: Warranty claim)
SELECT wc.claimID, p.productName, c.customerName,
       wc.failureMode, wc.claimStatus, wc.warrantyAmount, wc.currency, wc.claimDate
FROM fact_warranty_claim wc
JOIN dim_product p ON wc.productID = p.productID
JOIN dim_customer c ON wc.customerID = c.customerID
ORDER BY wc.warrantyAmount DESC;

-- 12. Production cost and revenue by product (Grain: Product, non-fanout CTEs)
WITH cost_by_prod AS (
  SELECT productID,
         SUM(materialCost) AS total_material_cost,
         SUM(productionCost) AS total_production_cost
  FROM fact_production_cost
  GROUP BY productID
),
rev_by_prod AS (
  SELECT productID,
         SUM(revenueAmount) AS total_revenue
  FROM fact_revenue
  GROUP BY productID
)
SELECT p.productID, p.productName,
       COALESCE(c.total_material_cost, 0) AS material_cost,
       COALESCE(c.total_production_cost, 0) AS production_cost,
       COALESCE(r.total_revenue, 0) AS revenue
FROM dim_product p
LEFT JOIN cost_by_prod c ON p.productID = c.productID
LEFT JOIN rev_by_prod r ON p.productID = r.productID
ORDER BY p.productID;
