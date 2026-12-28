/*
   Investigates the three most significant spike days (spike_rank 1-3 in
   retail.daily_spikes): which products, customers, countries and cancellation
   invoices drove each one, and whether whole earlier orders were cancelled.

   These queries describe WHAT happened on each day. They cannot show WHY: the
   dataset has no cancellation reasons. Anything said about causes is a
   hypothesis to verify with the business.
*/

SET search_path TO retail, public;

DROP TABLE IF EXISTS retail.top_spikes CASCADE;
CREATE TABLE retail.top_spikes AS
SELECT spike_rank, activity_date, sales_lines, cancellation_lines, cancellation_value,
       cancel_to_sales_line_ratio, baseline, threshold, z_score
FROM retail.daily_spikes
WHERE spike_rank <= 3;

-- 1. Product breakdown: lines and value, and how concentrated the day was
WITH day_products AS (
    SELECT s.spike_rank, s.activity_date, m.stock_code,
           count(*)                    AS cancellation_lines,
           sum(m.abs_qty)              AS cancellation_units,
           sum(m.abs_value)            AS cancellation_value,
           count(DISTINCT m.invoice)   AS cancellation_invoices,
           count(DISTINCT m.customer_id) AS customers
    FROM retail.top_spikes s
    JOIN retail.merch_lines m ON m.activity_date = s.activity_date AND m.is_cancel
    GROUP BY s.spike_rank, s.activity_date, m.stock_code
),
ranked AS (
    SELECT d.*, p.description,
           d.cancellation_lines::numeric / sum(d.cancellation_lines) OVER w AS share_of_day_lines,
           d.cancellation_value / sum(d.cancellation_value) OVER w            AS share_of_day_value,
           row_number() OVER (PARTITION BY d.spike_rank
                              ORDER BY d.cancellation_lines DESC, d.cancellation_value DESC) AS rank_by_lines,
           row_number() OVER (PARTITION BY d.spike_rank
                              ORDER BY d.cancellation_value DESC)                           AS rank_by_value
    FROM day_products d
    JOIN retail.product_summary p USING (stock_code)
    WINDOW w AS (PARTITION BY d.spike_rank)
)
SELECT spike_rank, activity_date, rank_by_lines, rank_by_value, stock_code, description,
       cancellation_lines, cancellation_units, round(cancellation_value, 2) AS cancellation_value_gbp,
       round(share_of_day_lines, 4) AS share_of_day_lines,
       round(share_of_day_value, 4) AS share_of_day_value
FROM ranked
WHERE rank_by_lines <= 10 OR rank_by_value <= 5
ORDER BY spike_rank, rank_by_lines;

-- Concentration summary per spike: are one or two products responsible?
WITH day_products AS (
    SELECT s.spike_rank, m.stock_code, count(*) AS n
    FROM retail.top_spikes s
    JOIN retail.merch_lines m ON m.activity_date = s.activity_date AND m.is_cancel
    GROUP BY 1, 2
),
r AS (
    SELECT spike_rank, n,
           row_number() OVER (PARTITION BY spike_rank ORDER BY n DESC) AS rn,
           sum(n) OVER (PARTITION BY spike_rank) AS total
    FROM day_products
)
SELECT spike_rank,
       count(*)                                                    AS distinct_products,
       round(max(n)::numeric / max(total), 4)                      AS top1_product_share,
       round(sum(n) FILTER (WHERE rn <= 2)::numeric / max(total), 4) AS top2_product_share,
       round(sum((n::numeric / total) ^ 2), 4)                      AS herfindahl_index
FROM r
GROUP BY spike_rank
ORDER BY spike_rank;

-- 2. Customer breakdown (missing Customer ID shown as its own row)
SELECT s.spike_rank, s.activity_date,
       coalesce(m.customer_id::text, '(missing Customer ID)') AS customer,
       min(m.country)                                          AS country,
       count(*)                                                AS cancellation_lines,
       count(DISTINCT m.invoice)                               AS cancellation_invoices,
       count(DISTINCT m.stock_code)                            AS distinct_products,
       round(sum(m.abs_value), 2)                              AS cancellation_value_gbp,
       round(count(*)::numeric / max(s.cancellation_lines), 4) AS share_of_day_lines
FROM retail.top_spikes s
JOIN retail.merch_lines m ON m.activity_date = s.activity_date AND m.is_cancel
GROUP BY s.spike_rank, s.activity_date, coalesce(m.customer_id::text, '(missing Customer ID)')
ORDER BY s.spike_rank, cancellation_lines DESC;

-- 3. Country breakdown: share of the day's cancellations vs share of its sales
WITH by_country AS (
    SELECT s.spike_rank, s.activity_date, m.country,
           count(*) FILTER (WHERE m.is_cancel)     AS cancellation_lines,
           count(*) FILTER (WHERE NOT m.is_cancel) AS sales_lines
    FROM retail.top_spikes s
    JOIN retail.merch_lines m ON m.activity_date = s.activity_date
    GROUP BY 1, 2, 3
)
SELECT spike_rank, activity_date, country, cancellation_lines, sales_lines,
       round(cancellation_lines::numeric / sum(cancellation_lines) OVER (PARTITION BY spike_rank), 4) AS share_of_day_cancellations,
       round(sales_lines::numeric / NULLIF(sum(sales_lines) OVER (PARTITION BY spike_rank), 0), 4)    AS share_of_day_sales
FROM by_country
WHERE cancellation_lines > 0
ORDER BY spike_rank, cancellation_lines DESC;

-- 4. Were whole earlier orders cancelled?
--    For each cancellation line, find the most recent earlier (or same-time)
--    sales line for the same customer and product. The source order of a
--    cancellation invoice is the sales invoice most of its lines match.
--    This is an inference: the data has no explicit cancellation-to-order link.
DROP TABLE IF EXISTS retail.cancellation_order_match CASCADE;
CREATE TABLE retail.cancellation_order_match AS
WITH matched AS (
    SELECT c.invoice, c.customer_id, c.country, c.stock_code, c.invoice_date,
           s.invoice AS source_invoice,
           extract(epoch FROM c.invoice_date - s.invoice_date) / 86400.0 AS lag_days
    FROM retail.merch_lines c
    LEFT JOIN LATERAL (
        SELECT x.invoice, x.invoice_date
        FROM retail.merch_lines x
        WHERE NOT x.is_cancel
          AND x.customer_id = c.customer_id
          AND x.stock_code  = c.stock_code
          AND x.invoice_date <= c.invoice_date
        ORDER BY x.invoice_date DESC, x.invoice DESC   -- same tie-break as Python
        LIMIT 1
    ) s ON true
    WHERE c.is_cancel AND c.customer_id IS NOT NULL
),
source_pick AS (
    SELECT DISTINCT ON (invoice) invoice, source_invoice
    FROM (SELECT invoice, source_invoice, count(*) AS n
          FROM matched WHERE source_invoice IS NOT NULL GROUP BY 1, 2) z
    ORDER BY invoice, n DESC, source_invoice
),
source_size AS (
    SELECT invoice AS source_invoice, count(DISTINCT stock_code) AS source_invoice_products
    FROM retail.merch_lines WHERE NOT is_cancel GROUP BY 1
)
SELECT m.invoice,
       min(m.customer_id)               AS customer_id,
       min(m.country)                   AS country,
       min(m.invoice_date)              AS cancellation_time,
       count(*)                         AS cancellation_lines,
       sp.source_invoice,
       ss.source_invoice_products,
       count(DISTINCT m.stock_code) FILTER (WHERE m.source_invoice = sp.source_invoice) AS products_matched_to_source,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY m.lag_days) AS median_lag_days
FROM matched m
LEFT JOIN source_pick sp USING (invoice)
LEFT JOIN source_size ss ON ss.source_invoice = sp.source_invoice
GROUP BY m.invoice, sp.source_invoice, ss.source_invoice_products;

-- Cancellation invoices on the three spike days and the orders they reverse
SELECT s.spike_rank, o.invoice, o.customer_id, o.country,
       to_char(o.cancellation_time, 'HH24:MI') AS time,
       o.cancellation_lines, o.source_invoice, o.source_invoice_products,
       round(o.products_matched_to_source::numeric / NULLIF(o.source_invoice_products, 0), 3) AS share_of_source_order,
       o.products_matched_to_source >= o.source_invoice_products                            AS whole_order_cancelled,
       round(o.median_lag_days::numeric, 1)                                                 AS median_lag_days
FROM retail.top_spikes s
JOIN retail.cancellation_order_match o ON o.cancellation_time::date = s.activity_date
ORDER BY s.spike_rank, o.cancellation_lines DESC;

-- Whole-order cancellations: spike days vs the whole period (share of lines)
SELECT 'All days' AS scope,
       round(sum(cancellation_lines) FILTER (WHERE products_matched_to_source >= source_invoice_products)::numeric
             / sum(cancellation_lines), 4) AS share_of_lines_in_whole_order_cancellations
FROM retail.cancellation_order_match
UNION ALL
SELECT 'Spike ' || s.spike_rank || ' (' || s.activity_date || ')',
       round(sum(o.cancellation_lines) FILTER (WHERE o.products_matched_to_source >= o.source_invoice_products)::numeric
             / sum(o.cancellation_lines), 4)
FROM retail.top_spikes s
JOIN retail.cancellation_order_match o ON o.cancellation_time::date = s.activity_date
GROUP BY s.spike_rank, s.activity_date
ORDER BY scope;
