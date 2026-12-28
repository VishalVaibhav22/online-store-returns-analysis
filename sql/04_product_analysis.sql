/*
   Product summary per StockCode with one canonical Description, and the top 10
   products by excess cancellation lines.

   Overall ratio            = all cancellation lines / all sales lines
   Expected cancellations   = product sales lines * overall ratio
   Excess cancellations     = actual cancellation lines - expected
   Cancellation share       = product cancellation lines / all cancellation lines
   Main ranking             = products with >= 100 sales lines, by excess desc
*/

SET search_path TO retail, public;

DROP TABLE IF EXISTS retail.product_summary CASCADE;

CREATE TABLE retail.product_summary AS
WITH
-- A stock code can carry several descriptions (spelling variants). Use the most
-- frequent description on sales lines; for codes never sold, fall back to the
-- cancellation lines. Ties break alphabetically (byte order, COLLATE "C").
desc_counts AS (
    SELECT stock_code,
           btrim(description, E' \t\r\n') AS description,
           CASE WHEN is_cancel THEN 1 ELSE 0 END AS prio,
           count(*) AS n
    FROM retail.merch_lines
    WHERE description IS NOT NULL
    GROUP BY 1, 2, 3
),
canonical AS (
    SELECT DISTINCT ON (stock_code) stock_code, description
    FROM desc_counts
    ORDER BY stock_code, prio, n DESC, description COLLATE "C"
),
totals AS (
    SELECT count(*) FILTER (WHERE NOT is_cancel) AS total_sales_lines,
           count(*) FILTER (WHERE is_cancel)     AS total_cancellation_lines
    FROM retail.merch_lines
),
per_product AS (
    SELECT
        stock_code,
        count(*)                  FILTER (WHERE NOT is_cancel) AS sales_lines,
        count(*)                  FILTER (WHERE is_cancel)     AS cancellation_lines,
        count(DISTINCT invoice)   FILTER (WHERE NOT is_cancel) AS sales_invoices,
        count(DISTINCT invoice)   FILTER (WHERE is_cancel)     AS cancellation_invoices,
        coalesce(sum(abs_qty)     FILTER (WHERE NOT is_cancel), 0) AS sales_units,
        coalesce(sum(abs_qty)     FILTER (WHERE is_cancel), 0)     AS cancellation_units,
        coalesce(sum(abs_value)   FILTER (WHERE NOT is_cancel), 0) AS sales_value,
        coalesce(sum(abs_value)   FILTER (WHERE is_cancel), 0)     AS cancellation_value
    FROM retail.merch_lines
    GROUP BY stock_code
),
scored AS (
    SELECT
        p.stock_code,
        c.description,
        p.sales_lines, p.cancellation_lines,
        p.sales_invoices, p.cancellation_invoices,
        p.sales_units, p.cancellation_units,
        p.sales_value, p.cancellation_value,
        p.cancellation_lines::numeric / NULLIF(p.sales_lines, 0)                 AS cancel_to_sales_line_ratio,
        p.cancellation_lines::numeric / t.total_cancellation_lines               AS cancellation_share,
        p.sales_lines * (t.total_cancellation_lines::numeric / t.total_sales_lines) AS expected_cancellation_lines,
        p.cancellation_lines
          - p.sales_lines * (t.total_cancellation_lines::numeric / t.total_sales_lines) AS excess_cancellation_lines,
        p.sales_lines >= 100                                                     AS eligible_for_ranking
    FROM per_product p
    JOIN canonical c USING (stock_code)
    CROSS JOIN totals t
)
SELECT
    s.*,
    CASE WHEN s.eligible_for_ranking THEN
        row_number() OVER (PARTITION BY s.eligible_for_ranking
                           ORDER BY s.excess_cancellation_lines DESC,
                                    s.cancellation_lines DESC,
                                    s.stock_code COLLATE "C")
    END AS excess_rank
FROM scored s;

ALTER TABLE retail.product_summary ADD PRIMARY KEY (stock_code);

-- Top 10 products by excess cancellation lines (>= 100 sales lines)
SELECT excess_rank, stock_code, description, sales_lines, cancellation_lines,
       round(cancel_to_sales_line_ratio, 4)   AS ratio,
       round(cancellation_share, 4)           AS cancellation_share,
       round(expected_cancellation_lines, 1)  AS expected_lines,
       round(excess_cancellation_lines, 1)    AS excess_lines,
       round(cancellation_value, 2)           AS cancellation_value_gbp
FROM retail.product_summary
WHERE excess_rank <= 10
ORDER BY excess_rank;

-- How much of all cancellation activity do the top 10 account for?
SELECT count(*)                         AS products,
       sum(cancellation_lines)          AS cancellation_lines,
       round(sum(cancellation_share), 4) AS share_of_all_cancellation_lines,
       round(sum(excess_cancellation_lines), 1) AS excess_lines
FROM retail.product_summary
WHERE excess_rank <= 10;
