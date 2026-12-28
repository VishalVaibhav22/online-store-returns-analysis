/*
   Reconciliation checks. Every row should return result = 'PASS'.
   The Python pipeline (src/validate_results.py) compares these tables with its
   own outputs as a second, independent implementation.
*/

SET search_path TO retail, public;

WITH
-- the two copies of 1-9 Dec 2010 must be identical row for row (as multisets)
overlap_cmp AS (
    SELECT count(*) AS differing_rows FROM (
        (SELECT invoice, stock_code, description, quantity, invoice_date, price, customer_id, country
           FROM retail.raw_transactions
          WHERE source_sheet = 'Year 2009-2010'
            AND invoice_date >= (SELECT min(invoice_date) FROM retail.raw_transactions WHERE source_sheet = 'Year 2010-2011')
         EXCEPT ALL
         SELECT invoice, stock_code_raw, description, quantity, invoice_date, price, customer_id, country
           FROM retail.transactions_classified
          WHERE class_reason LIKE 'Sheet overlap%')
        UNION ALL
        (SELECT invoice, stock_code_raw, description, quantity, invoice_date, price, customer_id, country
           FROM retail.transactions_classified
          WHERE class_reason LIKE 'Sheet overlap%'
         EXCEPT ALL
         SELECT invoice, stock_code, description, quantity, invoice_date, price, customer_id, country
           FROM retail.raw_transactions
          WHERE source_sheet = 'Year 2009-2010'
            AND invoice_date >= (SELECT min(invoice_date) FROM retail.raw_transactions WHERE source_sheet = 'Year 2010-2011'))
    ) d
),
t AS (
    SELECT count(*) FILTER (WHERE line_class = 'Merchandise sale')         AS sales_lines,
           count(*) FILTER (WHERE line_class = 'Merchandise cancellation') AS cancellation_lines,
           sum(abs(quantity) * price) FILTER (WHERE line_class = 'Merchandise cancellation') AS cancellation_value
    FROM retail.transactions_classified
),
checks(check_name, expected, actual) AS (
    SELECT 'Raw rows loaded (both sheets)', 1067371::numeric, (SELECT count(*) FROM retail.raw_transactions)::numeric
    UNION ALL SELECT 'Sheets loaded', 2, (SELECT count(DISTINCT source_sheet) FROM retail.raw_transactions)
    UNION ALL SELECT 'Every raw row classified', (SELECT count(*) FROM retail.raw_transactions),
                     (SELECT count(*) FROM retail.transactions_classified WHERE line_class IS NOT NULL)
    UNION ALL SELECT 'Overlap copies identical (differing rows)', 0, (SELECT differing_rows FROM overlap_cmp)
    UNION ALL SELECT 'Cancellations are C-invoices with qty<0, price>0 (violations)', 0,
                     (SELECT count(*) FROM retail.transactions_classified
                       WHERE line_class = 'Merchandise cancellation'
                         AND NOT (invoice LIKE 'C%' AND quantity < 0 AND price > 0))
    UNION ALL SELECT 'Sales lines have qty>0, price>0, no C prefix (violations)', 0,
                     (SELECT count(*) FROM retail.transactions_classified
                       WHERE line_class = 'Merchandise sale'
                         AND NOT (invoice NOT LIKE 'C%' AND quantity > 0 AND price > 0))
    UNION ALL SELECT 'Daily table: one row per calendar day',
                     (SELECT (max(activity_date) - min(activity_date) + 1) FROM retail.daily_spikes),
                     (SELECT count(*) FROM retail.daily_spikes)
    UNION ALL SELECT 'Daily sales lines = line total', (SELECT sales_lines FROM t),
                     (SELECT sum(sales_lines) FROM retail.daily_spikes)
    UNION ALL SELECT 'Daily cancellation lines = line total', (SELECT cancellation_lines FROM t),
                     (SELECT sum(cancellation_lines) FROM retail.daily_spikes)
    UNION ALL SELECT 'Daily cancellation value = line total', (SELECT round(cancellation_value, 3) FROM t),
                     (SELECT round(sum(cancellation_value), 3) FROM retail.daily_spikes)
    UNION ALL SELECT 'Ratio NULL exactly on days without sales (mismatches)', 0,
                     (SELECT count(*) FROM retail.daily_spikes
                       WHERE (cancel_to_sales_line_ratio IS NULL) <> (sales_lines = 0))
    UNION ALL SELECT 'Spike days violating a rule', 0,
                     (SELECT count(*) FROM retail.daily_spikes
                       WHERE is_spike AND NOT (cancel_to_sales_line_ratio > threshold
                                               AND cancellation_lines >= 10 AND baseline_obs >= 20))
    UNION ALL SELECT 'Product sales lines = line total', (SELECT sales_lines FROM t),
                     (SELECT sum(sales_lines) FROM retail.product_summary)
    UNION ALL SELECT 'Product cancellation lines = line total', (SELECT cancellation_lines FROM t),
                     (SELECT sum(cancellation_lines) FROM retail.product_summary)
    UNION ALL SELECT 'Product excess lines sum to zero (rounded)', 0,
                     (SELECT round(sum(excess_cancellation_lines), 6) FROM retail.product_summary)
    UNION ALL SELECT 'Ranked products with < 100 sales lines', 0,
                     (SELECT count(*) FROM retail.product_summary WHERE excess_rank IS NOT NULL AND sales_lines < 100)
    UNION ALL SELECT 'Country cancellation lines = line total', (SELECT cancellation_lines FROM t),
                     (SELECT sum(cancellation_lines) FROM retail.country_summary)
    UNION ALL SELECT 'Customer cancellation lines = identified lines',
                     (SELECT count(*) FROM retail.merch_lines WHERE is_cancel AND customer_id IS NOT NULL),
                     (SELECT sum(cancellation_lines) FROM retail.customer_summary)
)
SELECT check_name, expected, actual,
       CASE WHEN expected = actual THEN 'PASS' ELSE 'FAIL' END AS result
FROM checks;
