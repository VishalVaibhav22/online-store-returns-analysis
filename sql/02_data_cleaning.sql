/*
   Classifies every raw row into exactly one line class and records the reason.
   Nothing is deleted. Rules are evaluated top to bottom; the first match wins.
   They mirror src/clean_data.py and are documented in docs/methodology.md.

     1  Sheet overlap duplicate (2010-2011 sheet repeats 1-9 Dec 2010) -> Excluded
     2  Invoice number not matching ^[CA]?[0-9]{6}$                     -> Excluded
     3  Missing invoice date                                            -> Excluded
     4  Test product (TEST001, TEST002 ...)                             -> Excluded
     5  Invoice prefixed 'A' (bad debt adjustment)                      -> Non-merchandise
     6  Non-merchandise stock code or gift voucher                      -> Non-merchandise
     7  'C' invoice: qty >= 0 -> Excluded; price <= 0 -> Excluded;
                     otherwise                                          -> Merchandise cancellation
     8  Other invoices: qty < 0, qty = 0, price = 0, price < 0 or
        missing description -> Excluded; otherwise                      -> Merchandise sale
*/

SET search_path TO retail, public;

DROP TABLE IF EXISTS retail.transactions_classified CASCADE;

CREATE TABLE retail.transactions_classified AS
WITH
-- The overlap window is derived from the data rather than hard-coded:
-- from the first timestamp of the 2010-2011 sheet to the last timestamp of the
-- 2009-2010 sheet. 08_validation.sql proves the two copies are identical.
overlap_window AS (
    SELECT
        (SELECT min(invoice_date) FROM retail.raw_transactions
          WHERE source_sheet = 'Year 2010-2011') AS window_start,
        (SELECT max(invoice_date) FROM retail.raw_transactions
          WHERE source_sheet = 'Year 2009-2010') AS window_end
),
flagged AS (
    SELECT
        r.*,
        -- Codes differing only by letter case (85034A / 85034a) are the same
        -- product, so classification and grouping use the upper-cased code.
        upper(r.stock_code)                                               AS stock_code_norm,
        (r.source_sheet = 'Year 2010-2011'
            AND r.invoice_date BETWEEN w.window_start AND w.window_end)   AS is_overlap,
        r.invoice LIKE 'C%'                                               AS is_cancellation_invoice,
        r.invoice ~ '^[CA]?[0-9]{6}$'                                     AS is_valid_invoice,
        upper(r.stock_code) ~ '^[0-9]{5}[A-Z]{0,2}$'                      AS is_standard_stock_code,
        CASE
            WHEN r.invoice LIKE 'A%'                          THEN 'Bad debt adjustment'
            WHEN upper(r.stock_code) ~ '^GIFT_[0-9]{4}_[0-9]+$'
              OR r.description ~* 'gift voucher'               THEN 'Gift voucher'
            ELSE nm.non_merch_type
        END                                                               AS non_merch_candidate
    FROM retail.raw_transactions r
    CROSS JOIN overlap_window w
    LEFT JOIN retail.non_merch_codes nm ON nm.stock_code = upper(r.stock_code)
),
classified AS (
    SELECT
        f.*,
        CASE
            WHEN is_overlap                                   THEN 'Excluded / anomalous'
            WHEN NOT is_valid_invoice                         THEN 'Excluded / anomalous'
            WHEN invoice_date IS NULL                         THEN 'Excluded / anomalous'
            WHEN stock_code_norm ~ '^TEST[0-9]+$'             THEN 'Excluded / anomalous'
            WHEN non_merch_candidate IS NOT NULL              THEN 'Non-merchandise'
            WHEN is_cancellation_invoice AND quantity >= 0    THEN 'Excluded / anomalous'
            WHEN is_cancellation_invoice AND price <= 0       THEN 'Excluded / anomalous'
            WHEN is_cancellation_invoice                      THEN 'Merchandise cancellation'
            WHEN quantity < 0                                 THEN 'Excluded / anomalous'
            WHEN quantity = 0                                 THEN 'Excluded / anomalous'
            WHEN price = 0                                    THEN 'Excluded / anomalous'
            WHEN price < 0                                    THEN 'Excluded / anomalous'
            WHEN description IS NULL OR btrim(description) = '' THEN 'Excluded / anomalous'
            ELSE 'Merchandise sale'
        END AS line_class,
        CASE
            WHEN is_overlap                                   THEN 'Sheet overlap: duplicate of 2009-2010 sheet (1-9 Dec 2010)'
            WHEN NOT is_valid_invoice                         THEN 'Invalid invoice number format'
            WHEN invoice_date IS NULL                         THEN 'Invalid or missing invoice date'
            WHEN stock_code_norm ~ '^TEST[0-9]+$'             THEN 'Test product'
            WHEN non_merch_candidate IS NOT NULL              THEN non_merch_candidate
            WHEN is_cancellation_invoice AND quantity >= 0    THEN 'Cancellation invoice with non-negative quantity'
            WHEN is_cancellation_invoice AND price <= 0       THEN 'Cancellation invoice with zero or negative price'
            WHEN is_cancellation_invoice                      THEN ''
            WHEN quantity < 0                                 THEN 'Negative quantity outside a cancellation invoice (stock adjustment)'
            WHEN quantity = 0                                 THEN 'Zero quantity'
            WHEN price = 0                                    THEN 'Zero price (stock adjustment or free item)'
            WHEN price < 0                                    THEN 'Negative price'
            WHEN description IS NULL OR btrim(description) = '' THEN 'Missing description'
            ELSE ''
        END AS class_reason
    FROM flagged f
)
SELECT
    source_sheet,
    source_row,
    invoice,
    stock_code_norm                                    AS stock_code,
    stock_code                                         AS stock_code_raw,
    description,
    quantity,
    price,
    quantity * price                                   AS line_value,        -- unrounded GBP
    invoice_date,
    invoice_date::date                                 AS activity_date,     -- explicit date part
    customer_id,
    country,
    line_class,
    class_reason,
    CASE WHEN line_class = 'Non-merchandise' THEN non_merch_candidate END AS non_merch_type,
    is_cancellation_invoice,
    customer_id IS NULL                                AS is_missing_customer_id,
    description IS NULL                                AS is_missing_description,
    is_standard_stock_code,
    -- An exact repeat of an earlier row (all eight source columns, NULLs treated
    -- as equal by PARTITION BY). Flagged, NOT removed: they behave like repeated
    -- basket lines (evidence in docs/methodology.md).
    CASE WHEN is_overlap THEN false
         ELSE row_number() OVER (
                PARTITION BY is_overlap, invoice, stock_code /* raw */, description, quantity,
                             invoice_date, price, customer_id, country
                ORDER BY source_sheet, source_row) > 1
    END                                                AS is_exact_duplicate,
    abs(quantity) >= 10000                             AS is_extreme_quantity
FROM classified;

ALTER TABLE retail.transactions_classified
    ADD CONSTRAINT pk_transactions_classified PRIMARY KEY (source_sheet, source_row);
CREATE INDEX ix_tc_class_date ON retail.transactions_classified (line_class, activity_date);
CREATE INDEX ix_tc_stock      ON retail.transactions_classified (stock_code);
CREATE INDEX ix_tc_customer   ON retail.transactions_classified (customer_id);
-- supports the "latest earlier sale of this product to this customer" lookup in 07
CREATE INDEX ix_tc_cust_stock_time
    ON retail.transactions_classified (customer_id, stock_code, invoice_date);
ANALYZE retail.transactions_classified;

-- Convenience view: merchandise lines only, with absolute units and value.
CREATE OR REPLACE VIEW retail.merch_lines AS
SELECT
    t.*,
    (line_class = 'Merchandise cancellation') AS is_cancel,
    abs(quantity)                              AS abs_qty,
    abs(quantity) * price                      AS abs_value
FROM retail.transactions_classified t
WHERE line_class IN ('Merchandise sale', 'Merchandise cancellation');

-- Data-quality waterfall: record counts at every stage
SELECT line_class, class_reason, count(*) AS lines
FROM retail.transactions_classified
GROUP BY line_class, class_reason
ORDER BY CASE line_class WHEN 'Excluded / anomalous' THEN 1 WHEN 'Non-merchandise' THEN 2
                         WHEN 'Merchandise cancellation' THEN 3 ELSE 4 END,
         lines DESC;
