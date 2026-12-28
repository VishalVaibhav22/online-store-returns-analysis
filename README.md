# Online Store Returns Analysis

Detects days when order cancellations rose well above their recent normal level in two years of online retail data, and shows which products, customers and countries drove them. The same logic is implemented in Python, PostgreSQL, Excel formulas and a Power BI semantic model.

## Business problem

A retailer cannot follow up every cancellation, but a sudden jump usually has a single cause worth finding: a faulty product line, a bulk customer reversal or an administrative clean-up. The project answers two questions: *which days were unusual?* and *what was different about them?*

Cancellation invoices (prefixed `C`) are used as a **proxy for return-related activity**. They are not verified physical returns. The headline metric is therefore the **Cancellation-to-Sales Line Ratio**, not a return rate.

## Dataset

[Online Retail II](https://archive.ics.uci.edu/dataset/502/online+retail+ii) from the UCI Machine Learning Repository: transactions of a UK-based online gift retailer, 1 Dec 2009 to 9 Dec 2011, in two sheets (`Year 2009-2010`, `Year 2010-2011`). There are 1,067,371 rows in total.

> Chen, D. (2019). *Online Retail II* [Dataset]. UCI Machine Learning Repository. https://archive.ics.uci.edu/dataset/502/online+retail+ii. Licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

The dataset is not included in this repository. Download it from the UCI page and place `online_retail_II.xlsx` in the project root. The scripts read it but never modify it.

## Tech stack

Python (pandas, NumPy, openpyxl, XlsxWriter) · PostgreSQL · Excel · Power BI (PBIP project with a TMDL model, DAX and Power Query)

## Methodology

1. **Classify every row; delete nothing.** Each row becomes a merchandise sale, a merchandise cancellation, non-merchandise (postage, fees, manual adjustments, gift vouchers) or excluded (stock adjustments, zero prices, test lines), with a recorded reason. The two sheets overlap on 1–9 Dec 2010. The 22,523 rows in that window are identical in both sheets and are counted once.
2. **Daily ratio** = cancellation lines ÷ sales lines, over a complete calendar. It is null, not zero, on days without sales.
3. **Baseline** = mean of the valid ratios over the previous 28 calendar days, if at least 20 exist. **Threshold** = baseline + 2 × sample SD. **Spike day** = ratio above the threshold *and* at least 10 cancellation lines.
4. **Products, customers and countries:** expected cancellation lines = sales lines × overall ratio. Products are ranked by excess over expected, among those with at least 100 sales lines.
5. **Spike investigation:** each of the three largest spikes is broken down by product, customer, country and invoice. Cancellations are matched to earlier orders to find whole-order reversals.

`src/validate_results.py` checks the Python outputs internally and against the SQL results. Full rules and caveats are in [docs/methodology.md](docs/methodology.md).

## Dashboard

![Power BI dashboard](assets/dashboard.png)

*One-page Power BI report: KPIs, the daily ratio against its rolling baseline with spike days marked, the top products by excess cancellations, the ranked spike days and the country breakdown.*

## Key findings

- **Scale:** 1,015,005 sales lines and 17,973 cancellation lines (7,405 cancellation invoices). The overall ratio is **1.77%**.
- **31 spike days** out of 739 calendar days. Together they hold 15.1% of all cancellation lines.
- **The three largest spikes have different shapes:**
  - **6 Oct 2011:** 7.66% against a 1.55% baseline, spread across 174 products. 79% of the lines were raised after 18:00.
  - **14 May 2010:** 17.9% against 2.2%, concentrated in the cherry-lights range.
  - **12 Oct 2011:** 7.67% against 1.88%. Two customers reversing large orders account for over 90% of the lines.
- **Products:** the top 10 products by excess carry 1,467 cancellation lines (8.2% of all), which is 1,215 more than the overall ratio predicts. Regency Cakestand 3 Tier leads with a ratio of 8.6%, about 4.9 times the overall rate.
- **Countries:** Germany is over-represented in cancellations (representation index 3.1 on 15,811 sales lines). The USA's high index (17.6) rests on 404 sales lines and is driven mostly by one customer.

Recommendations and labelled hypotheses: [docs/business_recommendation.md](docs/business_recommendation.md).

## How to run

Requires Python 3.11+ (tested with 3.13 on Windows).

```bash
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python src/run_pipeline.py        # clean -> spikes -> summaries -> Excel -> validation
```

The first run parses the 45 MB workbook and caches it as Parquet in `data/processed/`. Outputs are written to `data/processed/*.csv` and `excel/Returns_Spike_Tracker.xlsx`.

**PostgreSQL (optional).** Requires `psql` on the PATH, or set the `PSQL` environment variable to its full path. Create an empty database first; the script then creates the `retail` schema in it.

```bash
python src/run_sql.py --host localhost --port 5432 --user postgres --dbname returns_spike
python src/validate_results.py    # now also compares SQL with Python
```

**Power BI.** Open `returns_spike_tracker.pbip` in Power BI Desktop. Go to *Transform data > Edit parameters* and set `ProjectFolder` to the folder that contains `online_retail_II.xlsx`; the path must end with a backslash. Then click **Refresh**, which takes about 10 minutes. The project is stored without cached data.

## Repository structure

```text
returns_spike_tracker.pbip            Power BI project (open this)
returns_spike_tracker.Report/         report definition (PBIR)
returns_spike_tracker.SemanticModel/  semantic model (TMDL: Power Query, DAX measures)
src/                                  Python pipeline and PostgreSQL runner
sql/                                  PostgreSQL scripts 01-08 (schema, cleaning, spikes, analysis, validation)
excel/Returns_Spike_Tracker.xlsx      workbook with live formulas
docs/                                 methodology and business recommendation
assets/dashboard.png                  dashboard screenshot
```

## Limitations

- Cancellations are a proxy. A return made without a `C` invoice cannot be seen, and a `C` invoice that is an order correction cannot be told apart from a genuine return.
- Lines count products, not units or value. Value figures are distorted by a few extreme lines; for example, two same-day sale-and-cancel pairs add about £246k.
- A same-day ratio does not link a cancellation to the sale it reverses. Order matching covers only customers with an ID.
- A rolling baseline absorbs a sustained shift after about four weeks. No spike can be flagged where the baseline is missing: the first weeks of the data and the weeks after each Christmas closure.
- Daily ratios are right-skewed, so some flags are expected by chance. Treat a flag as a prompt for review, not proof of an incident.
- The data contains no cancellation reasons, so the causes in the recommendation are hypotheses.
