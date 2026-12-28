/*
   Cancellation activity by country, with a representation index:
       representation index = share of cancellation lines / share of sales lines
   (> 1 means the country is over-represented in cancellations relative to its
   share of sales lines). Small countries swing easily: read with line counts.
*/

SET search_path TO retail, public;

DROP TABLE IF EXISTS retail.country_summary CASCADE;

CREATE TABLE retail.country_summary AS
WITH
totals AS (
    SELECT count(*) FILTER (WHERE NOT is_cancel) AS total_sales_lines,
           count(*) FILTER (WHERE is_cancel)     AS total_cancellation_lines
    FROM retail.merch_lines
),
per_country AS (
    SELECT
        country,
        count(*)                FILTER (WHERE NOT is_cancel) AS sales_lines,
        count(*)                FILTER (WHERE is_cancel)     AS cancellation_lines,
        count(DISTINCT invoice) FILTER (WHERE is_cancel)     AS cancellation_invoices,
        coalesce(sum(abs_qty)   FILTER (WHERE is_cancel), 0) AS cancellation_units,
        coalesce(sum(abs_value) FILTER (WHERE is_cancel), 0) AS cancellation_value,
        count(DISTINCT customer_id)                          AS identified_customers
    FROM retail.merch_lines
    GROUP BY country
)
SELECT
    p.*,
    p.cancellation_lines::numeric / NULLIF(p.sales_lines, 0)    AS cancel_to_sales_line_ratio,
    p.cancellation_lines::numeric / t.total_cancellation_lines  AS cancellation_share,
    p.sales_lines::numeric / t.total_sales_lines                AS sales_line_share,
    (p.cancellation_lines::numeric / t.total_cancellation_lines)
      / NULLIF(p.sales_lines::numeric / t.total_sales_lines, 0) AS representation_index,
    p.cancellation_lines
      - p.sales_lines * (t.total_cancellation_lines::numeric / t.total_sales_lines) AS excess_cancellation_lines
FROM per_country p
CROSS JOIN totals t;

ALTER TABLE retail.country_summary ADD PRIMARY KEY (country);

SELECT country, sales_lines, cancellation_lines,
       round(cancel_to_sales_line_ratio, 4) AS ratio,
       round(cancellation_share, 4)         AS cancellation_share,
       round(sales_line_share, 4)           AS sales_line_share,
       round(representation_index, 2)       AS representation_index,
       round(excess_cancellation_lines, 1)  AS excess_lines,
       round(cancellation_value, 2)         AS cancellation_value_gbp
FROM retail.country_summary
ORDER BY cancellation_lines DESC;
