/*
   Customer-level cancellation activity. Lines without a Customer ID stay in all
   overall figures (02-04) but cannot be attributed to a customer, so they are
   excluded here and reported separately.
*/

SET search_path TO retail, public;

DROP TABLE IF EXISTS retail.customer_summary CASCADE;

CREATE TABLE retail.customer_summary AS
WITH
totals AS (
    SELECT count(*) FILTER (WHERE NOT is_cancel) AS total_sales_lines,
           count(*) FILTER (WHERE is_cancel)     AS total_cancellation_lines
    FROM retail.merch_lines                       -- benchmark uses ALL lines
),
main_country AS (
    -- a few customers trade under more than one country: keep the most frequent
    SELECT DISTINCT ON (customer_id) customer_id, country
    FROM (SELECT customer_id, country, count(*) AS n
          FROM retail.merch_lines WHERE customer_id IS NOT NULL
          GROUP BY 1, 2) x
    ORDER BY customer_id, n DESC, country COLLATE "C"
),
per_customer AS (
    SELECT
        customer_id,
        count(*)                FILTER (WHERE NOT is_cancel) AS sales_lines,
        count(*)                FILTER (WHERE is_cancel)     AS cancellation_lines,
        count(DISTINCT invoice) FILTER (WHERE NOT is_cancel) AS sales_invoices,
        count(DISTINCT invoice) FILTER (WHERE is_cancel)     AS cancellation_invoices,
        coalesce(sum(abs_qty)   FILTER (WHERE is_cancel), 0) AS cancellation_units,
        coalesce(sum(abs_value) FILTER (WHERE NOT is_cancel), 0) AS sales_value,
        coalesce(sum(abs_value) FILTER (WHERE is_cancel), 0) AS cancellation_value,
        min(activity_date) AS first_activity,
        max(activity_date) AS last_activity
    FROM retail.merch_lines
    WHERE customer_id IS NOT NULL
    GROUP BY customer_id
)
SELECT
    p.customer_id,
    mc.country,
    p.sales_lines, p.cancellation_lines, p.sales_invoices, p.cancellation_invoices,
    p.cancellation_units, p.sales_value, p.cancellation_value,
    p.cancellation_lines::numeric / NULLIF(p.sales_lines, 0)               AS cancel_to_sales_line_ratio,
    p.cancellation_lines::numeric / t.total_cancellation_lines             AS cancellation_share,
    p.cancellation_lines
      - p.sales_lines * (t.total_cancellation_lines::numeric / t.total_sales_lines) AS excess_cancellation_lines,
    p.first_activity, p.last_activity
FROM per_customer p
JOIN main_country mc USING (customer_id)
CROSS JOIN totals t;

ALTER TABLE retail.customer_summary ADD PRIMARY KEY (customer_id);

-- How significant are lines with no Customer ID?
SELECT
    count(*) FILTER (WHERE NOT is_cancel AND customer_id IS NULL)           AS sales_lines_missing_id,
    round(avg((customer_id IS NULL)::int) FILTER (WHERE NOT is_cancel), 4)  AS share_of_sales_lines,
    count(*) FILTER (WHERE is_cancel AND customer_id IS NULL)               AS cancellation_lines_missing_id,
    round(avg((customer_id IS NULL)::int) FILTER (WHERE is_cancel), 4)      AS share_of_cancellation_lines
FROM retail.merch_lines;

-- Customers with the most excess cancellation lines
SELECT customer_id, country, sales_lines, cancellation_lines, cancellation_invoices,
       round(cancel_to_sales_line_ratio, 4)  AS ratio,
       round(cancellation_share, 4)          AS share,
       round(excess_cancellation_lines, 1)   AS excess_lines,
       round(cancellation_value, 2)          AS cancellation_value_gbp
FROM retail.customer_summary
ORDER BY excess_cancellation_lines DESC
LIMIT 15;

-- Concentration: share of identifiable cancellation lines from the top 10 / top 50 customers
WITH ranked AS (
    SELECT cancellation_lines,
           row_number() OVER (ORDER BY cancellation_lines DESC, customer_id) AS rn,
           sum(cancellation_lines) OVER () AS total
    FROM retail.customer_summary
)
SELECT round(sum(cancellation_lines) FILTER (WHERE rn <= 10)::numeric / max(total), 4) AS top10_share,
       round(sum(cancellation_lines) FILTER (WHERE rn <= 50)::numeric / max(total), 4) AS top50_share,
       count(*) FILTER (WHERE cancellation_lines > 0)                                  AS customers_with_cancellations,
       count(*)                                                                        AS customers
FROM ranked;
