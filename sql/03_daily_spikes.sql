/*
   One row per CALENDAR day (including days with no trading) with sales and
   cancellation activity, the rolling 28-day baseline and the spike flag.

   Cancellation-to-Sales Line Ratio (day d) = cancellation lines / sales lines
       NULL (never 0) when the day has no sales lines.
       This is a same-day activity ratio, not an order-level return rate:
       a cancellation is often recorded days or weeks after the original sale.

   Baseline (d)   = AVG of non-NULL ratios over the preceding 28 calendar days
                    (d-28 ... d-1; the current day is excluded)
   SD (d)         = sample standard deviation (stddev_samp, n-1) of the same values
   Threshold (d)  = Baseline + 2 * SD
   Spike (d)      = ratio > threshold AND cancellation lines >= 10
                    AND at least 20 non-NULL ratios in the window
*/

SET search_path TO retail, public;

DROP TABLE IF EXISTS retail.daily_spikes CASCADE;

CREATE TABLE retail.daily_spikes AS
WITH
calendar AS (
    -- every calendar day from the first to the last merchandise activity date
    SELECT gs::date AS activity_date
    FROM (SELECT min(activity_date) AS d0, max(activity_date) AS d1 FROM retail.merch_lines) b,
         generate_series(b.d0, b.d1, interval '1 day') AS gs
),
daily AS (
    SELECT
        c.activity_date,
        count(m.invoice)        FILTER (WHERE NOT m.is_cancel)  AS sales_lines,
        count(m.invoice)        FILTER (WHERE m.is_cancel)      AS cancellation_lines,
        count(DISTINCT m.invoice) FILTER (WHERE NOT m.is_cancel) AS sales_invoices,
        count(DISTINCT m.invoice) FILTER (WHERE m.is_cancel)    AS cancellation_invoices,
        coalesce(sum(m.abs_qty)   FILTER (WHERE NOT m.is_cancel), 0) AS sales_units,
        coalesce(sum(m.abs_qty)   FILTER (WHERE m.is_cancel), 0)     AS cancellation_units,
        coalesce(sum(m.abs_value) FILTER (WHERE NOT m.is_cancel), 0) AS sales_value,
        coalesce(sum(m.abs_value) FILTER (WHERE m.is_cancel), 0)     AS cancellation_value
    FROM calendar c
    LEFT JOIN retail.merch_lines m ON m.activity_date = c.activity_date
    GROUP BY c.activity_date
),
with_ratio AS (
    SELECT
        d.*,
        -- NULLIF avoids division by zero and yields NULL on non-trading days
        d.cancellation_lines::numeric / NULLIF(d.sales_lines, 0) AS cancel_to_sales_line_ratio
    FROM daily d
),
rolling AS (
    SELECT
        w.*,
        -- RANGE with interval offsets = calendar days, independent of gaps.
        -- Aggregates ignore NULL ratios, so non-trading days do not count.
        count(cancel_to_sales_line_ratio) OVER win       AS baseline_obs,
        avg(cancel_to_sales_line_ratio) OVER win         AS baseline_raw,
        stddev_samp(cancel_to_sales_line_ratio) OVER win AS baseline_sd_raw
    FROM with_ratio w
    WINDOW win AS (ORDER BY activity_date
                   RANGE BETWEEN INTERVAL '28 days' PRECEDING
                             AND INTERVAL '1 day'  PRECEDING)
),
scored AS (
    SELECT
        r.activity_date,
        trim(to_char(r.activity_date, 'Day'))                         AS day_of_week,
        r.sales_lines, r.cancellation_lines,
        r.sales_invoices, r.cancellation_invoices,
        r.sales_units, r.cancellation_units,
        r.sales_value, r.cancellation_value,
        r.cancel_to_sales_line_ratio,
        r.baseline_obs,
        CASE WHEN r.baseline_obs >= 20 THEN r.baseline_raw END        AS baseline,
        CASE WHEN r.baseline_obs >= 20 THEN r.baseline_sd_raw END     AS baseline_sd
    FROM rolling r
),
flagged AS (
    SELECT
        s.*,
        s.baseline + 2 * s.baseline_sd                                AS threshold,
        coalesce(s.baseline_obs >= 20
                 AND s.cancel_to_sales_line_ratio > s.baseline + 2 * s.baseline_sd
                 AND s.cancellation_lines >= 10, false)               AS is_spike,
        (s.cancel_to_sales_line_ratio - s.baseline) / NULLIF(s.baseline_sd, 0) AS z_score,
        s.cancellation_lines - s.baseline * s.sales_lines             AS excess_cancellation_lines_vs_baseline
    FROM scored s
)
SELECT
    f.*,
    -- rank flagged days by excess cancellation lines over the baseline
    -- expectation (volume and deviation together); z-score breaks ties
    CASE WHEN f.is_spike THEN
        row_number() OVER (PARTITION BY f.is_spike
                           ORDER BY f.excess_cancellation_lines_vs_baseline DESC, f.z_score DESC)
    END AS spike_rank
FROM flagged f
ORDER BY f.activity_date;

ALTER TABLE retail.daily_spikes ADD PRIMARY KEY (activity_date);

-- Flagged spike days, most significant first
SELECT spike_rank, activity_date, day_of_week, sales_lines, cancellation_lines,
       round(cancel_to_sales_line_ratio, 4) AS ratio,
       round(baseline, 4)  AS baseline,
       round(threshold, 4) AS threshold,
       round(z_score, 2)   AS z_score,
       round(excess_cancellation_lines_vs_baseline, 1) AS excess_lines,
       round(cancellation_value, 2) AS cancellation_value_gbp
FROM retail.daily_spikes
WHERE is_spike
ORDER BY spike_rank;
