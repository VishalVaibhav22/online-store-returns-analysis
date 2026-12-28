# Methodology

This document defines every rule and metric used in the Online Store Returns Analysis project. The same logic is implemented four times: Python (`src/`, the reference), PostgreSQL (`sql/`), Power BI (M and DAX in `returns_spike_tracker.SemanticModel/`) and Excel formulas (`excel/Returns_Spike_Tracker.xlsx`). `src/validate_results.py` checks the Python outputs internally and against the SQL results; the Excel and Power BI figures were reconciled with the Python outputs during development.

## 1. Source data

- File: `online_retail_II.xlsx` (UCI Machine Learning Repository, "Online Retail II"), never modified. SHA-256 `bcbe73b35f5b7babf197fb0cb983a11f5d9ff929078d4aa53d171b1f2df2e980`.
- Two sheets: `Year 2009-2010` (525,461 rows) and `Year 2010-2011` (541,910 rows); 1,067,371 rows in total.
- Columns: Invoice, StockCode, Description, Quantity, InvoiceDate, Price (GBP), Customer ID, Country.
- Period: 2009-12-01 07:45 to 2011-12-09 12:50, a UK-based online retailer of gifts and homewares whose customers are largely wholesalers.

## 2. Cleaning: classify, don't delete

Every raw row gets exactly one class and, if it is not a sale or cancellation, a reason. Nothing is dropped from the audit trail. Rules apply in this order; the first match wins.

| # | Condition | Class |
|---|---|---|
| 1 | Row is the second copy of 1–9 Dec 2010 (the two sheets overlap; the 22,523 rows in that window are proven identical as a multiset of all eight columns, otherwise the script stops) | Excluded / anomalous |
| 2 | Invoice not of the form `[C or A] + 6 digits` | Excluded / anomalous |
| 3 | Missing or invalid invoice date | Excluded / anomalous |
| 4 | Stock code `TEST…` (test products) | Excluded / anomalous |
| 5 | Invoice prefixed `A` (bad-debt adjustment) | Non-merchandise |
| 6 | Service or adjustment stock code (postage POST/DOT/C2/C3/23444, manual M/ADJUST, discount D, samples S, bank charges, Amazon fee, CRUK commission, bad debt B, image licence 23702) or gift voucher (`GIFT_…` code or "gift voucher" description) | Non-merchandise, with the specific reason |
| 7a | `C` invoice with quantity ≥ 0 | Excluded / anomalous |
| 7b | `C` invoice with price ≤ 0 | Excluded / anomalous |
| 7c | `C` invoice, quantity < 0, price > 0 | **Merchandise cancellation** |
| 8a | Negative quantity on a normal invoice: all 3,391 such rows have zero price and no customer; descriptions are notes like "damaged", "check" | Excluded (stock adjustment) |
| 8b–8e | Zero quantity, zero price, negative price, missing description | Excluded / anomalous |
| 8f | Positive quantity and price, valid product | **Merchandise sale** |

**Waterfall** (from `data/processed/data_quality_stages.csv`): 1,067,371 raw rows, minus 22,523 overlap copies and 17 test lines, gives 1,044,831 unique valid lines. Minus 5,882 non-merchandise lines gives 1,038,949. Minus 3,391 negative-quantity stock adjustments and 2,580 zero-price lines leaves **1,015,005 sales lines + 17,973 cancellation lines = 1,032,978 lines analysed**.

**Deliberate non-actions:**
- **Duplicates kept.** After the overlap is removed, 11,812 rows repeat an earlier row in all eight columns. They are flagged (`IsExactDuplicate`) but kept. Copies sit a median of 9 rows apart and only 14% are adjacent. 21,234 invoice–product pairs appear on more than one line, and about half of those repeats have *different* quantities. This looks like separate scans of the same item, not a system writing the same row twice. Removing them leaves all 31 spike days, the top three and the top 10 products unchanged (`data/processed/sensitivity_duplicates.csv`).
- **No pattern filter on stock codes.** About 0.57% of rows have codes that are not "5 digits + optional letters", but many are genuine products (for example `DCGS…` gift sets, `PADS`). Only the explicit service-code list above is excluded.
- **Missing Customer ID kept.** 22.8% of raw rows have no Customer ID. Those lines count in all company, daily, product and country metrics; they are excluded only from customer-level analysis. Only 332 cancellation lines (1.8%) lack a customer.
- **Stock codes upper-cased.** 3,345 lines use lower-case variants of codes (for example `85049a`). Power BI's engine is case-insensitive, so keeping both forms would break product keys; no cancellations are affected.
- **Extreme quantities flagged, not removed.** 13 merchandise lines have |quantity| ≥ 10,000, including two sale-and-same-day-cancellation pairs (74,215 and 80,995 units). They add about £246k of cancellation value, which is why spikes are detected on **lines**, not value.

## 3. Core metric

**Cancellation-to-Sales Line Ratio** = cancellation lines ÷ sales lines in the same period. A line is one invoice × product row. The ratio is blank (null), not zero, when there are no sales lines.

The metric is **not a return rate**. A cancellation can refer to a sale from a different day, and cancellation invoices are not verified physical returns. It measures cancellation activity relative to trading activity. Overall value: 17,973 ÷ 1,015,005 = **1.77%**.

## 4. Spike detection

1. Build a daily table for **every calendar day** from 1 Dec 2009 to 9 Dec 2011: 739 days, including 135 days without any sales (mostly Saturdays and the Christmas closures).
2. Daily ratio as above; null on days without sales.
3. **Baseline** for day *d* = mean of the valid (non-null) daily ratios on days *d−28 … d−1*. The current day is excluded, so a spike cannot inflate its own baseline. The window is 28 *calendar* days, so non-trading days simply contribute nothing.
4. **Baseline SD** = sample standard deviation (n − 1) of the same ratios.
5. The baseline and SD are only calculated when the window holds **at least 20 valid observations**. 76 trading days have no baseline: the first weeks of the data and the weeks after each Christmas closure.
6. **Threshold** = baseline + 2 × SD.
7. **Spike day** = ratio > threshold **and** at least **10 cancellation lines**. The second rule stops quiet days being flagged from a handful of lines.
8. **Ranking:** excess cancellation lines vs baseline = cancellation lines − baseline × sales lines. Ties are broken by z-score = (ratio − baseline) ÷ SD.

Result: **31 spike days** (15 in 2010, 16 in 2011), with 2,720 cancellation lines (15.1% of all) and about 1,977 lines above their baselines. The rule is applied as specified; no spikes were added or removed by hand.

Implementations: pandas `rolling("28D", closed="left")`; SQL window `RANGE BETWEEN INTERVAL '28 days' PRECEDING AND INTERVAL '1 day' PRECEDING`; DAX `FILTER` over the date range *d−28 … d−1* in the calculated table `Daily Spikes`; Excel `COUNT/AVERAGE/STDEV` over the 28 rows above each day (one row per calendar day). Python is also checked against a plain loop.

## 5. Product analysis

- Product = upper-cased stock code. Display name = most frequent description on its sales lines (ties alphabetical). A code is appended when two products share a description.
- Expected cancellation lines = product sales lines × overall ratio (1.77%). Excess = actual − expected. Share = product cancellation lines ÷ all cancellation lines.
- Ranking only for products with **≥ 100 sales lines** (2,275 of 4,736 products), so that a few lines on a rarely sold product cannot top the list. Ties are broken by cancellation lines, then stock code.
- The top 10 account for 1,467 cancellation lines (8.2% of all) and 1,215 excess lines.

## 6. Customer and country analysis

- **Customers:** identified customers only (5,875; 2,445 have at least one cancellation). The main country is the one with the most lines. The top 10 customers hold 10.8% of identified cancellation lines.
- **Countries:** ratio, share of cancellation lines, share of sales lines and **representation index** = share of cancellation lines ÷ share of sales lines. Small countries are volatile; the USA (404 sales lines, index 17.6) is driven mostly by one customer.

## 7. Spike investigation

For the three highest-ranked spikes: cancellation lines by product, customer, country and invoice, with each one's share of the day. Concentration is measured by the top contributor's share and a Herfindahl index (SQL).

**Order matching:** each cancelled line with a Customer ID is matched to the latest earlier sale of the same product to the same customer (pandas `merge_asof`, SQL `LATERAL … ORDER BY invoice_date DESC, invoice DESC`). From the matches:
- source invoice per cancellation invoice = the most common match, ties to the lowest invoice number;
- share of that order cancelled;
- whole-order flag = every product of the source order cancelled;
- lag from sale to cancellation.

Overall, 91% of identified cancellation lines find a match. 341 of 7,282 matched cancellation invoices (4.7%) reverse a whole order, covering 11.3% of lines. The median lag is 9.1 days, and 7.9% of invoices come within a day of the sale.

Findings are written in two parts: **observed** facts, and **hypotheses** that are explicitly labelled as not verified. The data contains no reasons for cancellations.

## 8. Limitations

- Cancellations are a proxy. Returns handled without a `C` invoice, or `C` invoices that are not returns (order corrections, credit notes), cannot be told apart.
- Lines count products, not units or value. A 1-unit line and a 1,000-unit line weigh the same. Value is reported but distorted by a few extreme lines.
- Same-day ratios do not link cancellations to the sales they reverse. Order matching (section 7) partly addresses this, for identified customers.
- A rolling baseline adapts to sustained shifts: a level change becomes the new normal after about four weeks. Detection is impossible where the baseline is missing (section 4.5).
- The ±2 SD rule assumes roughly symmetric day-to-day variation. Daily ratios are right-skewed, so some flags are expected by chance: about 2.3% of eligible days under a normal model. Treat flags as prompts for review, not proof of an incident.

## 9. Parameters

All parameters are defined once per implementation: `src/common.py`, the named cells on the Excel `README` sheet, and constants in the DAX and SQL. The values follow the project brief: 28-day window, 20 minimum observations, 2 SD, 10 minimum cancellation lines, 100 minimum sales lines for product ranking.
