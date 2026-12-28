"""Independent checks on the pipeline outputs.

* Reconciles the data-quality waterfall, the daily, product, customer and
  country summaries back to the line-level totals.
* Recomputes the rolling baseline and spike flags with a plain loop over
  calendar days (no pandas rolling) and compares them with daily_summary.csv.
* If PostgreSQL results exist in data/processed/sql_validation/, compares them
  with the Python results.

Writes data/processed/validation_results.csv and exits with status 1 if any
check fails.
"""
from __future__ import annotations

import math
import statistics
import sys
from datetime import timedelta

import pandas as pd

from common import (BASELINE_WINDOW_DAYS, CLASS_CANCEL, CLASS_EXCLUDED, CLASS_NONMERCH,
                    CLASS_SALE, CLASSIFIED, MIN_BASELINE_OBS, MIN_SPIKE_CANCEL_LINES,
                    PROCESSED_DIR, SHEETS, SPIKE_SD_MULTIPLIER, log)

results: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append({"Check": name, "Result": "PASS" if ok else "FAIL", "Detail": detail})
    print(f"  {'PASS' if ok else 'FAIL'}  {name}  {detail}")


def close(a, b, tol=1e-9) -> bool:
    if a is None or b is None or (isinstance(a, float) and math.isnan(a)) or (isinstance(b, float) and math.isnan(b)):
        return (a is None or (isinstance(a, float) and math.isnan(a))) and \
               (b is None or (isinstance(b, float) and math.isnan(b)))
    return abs(float(a) - float(b)) <= tol * max(1.0, abs(float(a)), abs(float(b)))


def brute_force_spikes(daily: pd.DataFrame) -> pd.DataFrame:
    ratio = dict(zip(daily.Date, daily.CancelToSalesLineRatio))
    lines = dict(zip(daily.Date, daily.CancellationLines))
    rows = []
    for day in daily.Date:
        window = [ratio.get(day - timedelta(days=k)) for k in range(1, BASELINE_WINDOW_DAYS + 1)]
        window = [r for r in window if r is not None and not math.isnan(r)]
        n = len(window)
        if n >= MIN_BASELINE_OBS:
            base = statistics.fmean(window)
            sd = statistics.stdev(window)          # sample SD (n-1)
            thr = base + SPIKE_SD_MULTIPLIER * sd
        else:
            base = sd = thr = float("nan")
        r = ratio[day]
        spike = (n >= MIN_BASELINE_OBS and not math.isnan(r) and r > thr
                 and lines[day] >= MIN_SPIKE_CANCEL_LINES)
        rows.append((day, n, base, sd, thr, spike))
    return pd.DataFrame(rows, columns=["Date", "n", "base", "sd", "thr", "spike"])


def main() -> int:
    df = pd.read_parquet(CLASSIFIED)
    daily = pd.read_csv(PROCESSED_DIR / "daily_summary.csv", parse_dates=["Date"])
    prod = pd.read_csv(PROCESSED_DIR / "product_summary.csv", dtype={"StockCode": str})
    cust = pd.read_csv(PROCESSED_DIR / "customer_summary.csv")
    ctry = pd.read_csv(PROCESSED_DIR / "country_summary.csv")
    stages = pd.read_csv(PROCESSED_DIR / "data_quality_stages.csv")

    sales = df[df.LineClass == CLASS_SALE]
    canc = df[df.LineClass == CLASS_CANCEL]
    n_sales, n_canc = len(sales), len(canc)

    log("1. Source coverage and classification")
    check("Both yearly sheets processed", set(df.SourceSheet) == set(SHEETS),
          ", ".join(f"{s}: {int((df.SourceSheet == s).sum()):,}" for s in SHEETS))
    check("Every raw row classified exactly once",
          df.LineClass.isin([CLASS_SALE, CLASS_CANCEL, CLASS_NONMERCH, CLASS_EXCLUDED]).all()
          and len(df) == 1_067_371, f"{len(df):,} rows")
    used = df[df.ClassReason != "Sheet overlap: duplicate of 2009-2010 sheet (1-9 Dec 2010)"]
    check("Date range after de-overlap",
          used.InvoiceDate.min() == pd.Timestamp("2009-12-01 07:45")
          and used.InvoiceDate.max() == pd.Timestamp("2011-12-09 12:50"),
          f"{used.InvoiceDate.min()} to {used.InvoiceDate.max()}")
    check("All merchandise cancellations are C-invoices with qty < 0 and price > 0",
          bool(canc.Invoice.str.startswith("C").all() and (canc.Quantity < 0).all() and (canc.Price > 0).all()))
    check("No sales line is a C-invoice, or has qty <= 0 or price <= 0",
          bool((~sales.Invoice.str.startswith("C")).all() and (sales.Quantity > 0).all() and (sales.Price > 0).all()))
    check("Every excluded or non-merchandise line has a reason",
          bool((df.loc[df.LineClass.isin([CLASS_EXCLUDED, CLASS_NONMERCH]), "ClassReason"] != "").all()))
    check("Data-quality waterfall ends on analysis total",
          int(stages.iloc[-1].Rows) == n_sales + n_canc, f"{n_sales + n_canc:,}")

    log("2. Daily summary")
    check("Daily summary covers every calendar day",
          len(daily) == (daily.Date.max() - daily.Date.min()).days + 1, f"{len(daily)} days")
    check("Daily sales lines reconcile", int(daily.SalesLines.sum()) == n_sales)
    check("Daily cancellation lines reconcile", int(daily.CancellationLines.sum()) == n_canc)
    check("Daily cancellation units reconcile",
          int(daily.CancellationUnits.sum()) == int(canc.Quantity.abs().sum()))
    exp_val = float((canc.Quantity.abs() * canc.Price).sum())
    check("Daily cancellation value reconciles", close(daily.CancellationValue.sum(), exp_val, 1e-9),
          f"GBP {exp_val:,.2f}")
    check("Ratio is null exactly when there are no sales lines",
          bool((daily.CancelToSalesLineRatio.isna() == (daily.SalesLines == 0)).all()))

    bf = brute_force_spikes(daily)
    m = daily.merge(bf, on="Date")
    check("Baseline observation counts match loop", bool((m.BaselineObs == m.n).all()))
    check("Baseline matches loop",
          all(close(a, b, 1e-9) for a, b in zip(m.Baseline, m.base)))
    check("Sample SD matches loop",
          all(close(a, b, 1e-9) for a, b in zip(m.BaselineSD, m.sd)))
    check("Threshold matches loop", all(close(a, b, 1e-9) for a, b in zip(m.Threshold, m.thr)))
    check("Spike flags match loop", bool((m.IsSpike == m.spike).all()),
          f"{int(m.IsSpike.sum())} spike days")
    s = daily[daily.IsSpike]
    check("Every spike day satisfies all three rules",
          bool(((s.CancelToSalesLineRatio > s.Threshold) & (s.CancellationLines >= MIN_SPIKE_CANCEL_LINES)
                & (s.BaselineObs >= MIN_BASELINE_OBS)).all()))

    log("3. Summary reconciliation")
    check("Product sales lines reconcile", int(prod.SalesLines.sum()) == n_sales)
    check("Product cancellation lines reconcile", int(prod.CancellationLines.sum()) == n_canc)
    check("Product cancellation shares sum to 100%", close(prod.CancellationShare.sum(), 1.0, 1e-9))
    check("Product excess cancellation lines sum to zero", abs(prod.ExcessCancellationLines.sum()) < 1e-6,
          f"{prod.ExcessCancellationLines.sum():.2e}")
    check("Ranked products all have >= 100 sales lines",
          bool((prod.dropna(subset=["ExcessRank"]).SalesLines >= 100).all()))
    check("Country lines reconcile",
          int(ctry.SalesLines.sum()) == n_sales and int(ctry.CancellationLines.sum()) == n_canc)
    ident_sales = int(sales.CustomerID.notna().sum())
    ident_canc = int(canc.CustomerID.notna().sum())
    check("Customer lines reconcile to identified-customer lines",
          int(cust.SalesLines.sum()) == ident_sales and int(cust.CancellationLines.sum()) == ident_canc,
          f"{ident_sales:,} sales / {ident_canc:,} cancellation lines with a Customer ID")

    sql_dir = PROCESSED_DIR / "sql_validation"
    if sql_dir.exists() and any(sql_dir.glob("*.csv")):
        log("4. PostgreSQL vs Python")
        compare_sql(sql_dir, df, daily, prod, ctry)
    else:
        results.append({"Check": "PostgreSQL comparison", "Result": "NOT RUN",
                        "Detail": "no files in data/processed/sql_validation/"})
        print("  NOT RUN  PostgreSQL comparison (no SQL result files found)")

    out = pd.DataFrame(results)
    out.to_csv(PROCESSED_DIR / "validation_results.csv", index=False)
    n_fail = int((out.Result == "FAIL").sum())
    log(f"{(out.Result == 'PASS').sum()} passed, {n_fail} failed")
    return 1 if n_fail else 0


def compare_sql(sql_dir, df, daily, prod, ctry) -> None:
    f = sql_dir / "class_counts.csv"
    if f.exists():
        q = pd.read_csv(f).set_index("line_class")["lines"]
        p = df.LineClass.value_counts()
        check("SQL line-class counts equal Python",
              all(int(q.get(k, -1)) == int(v) for k, v in p.items()),
              "; ".join(f"{k}: {int(v):,}" for k, v in p.items()))
    f = sql_dir / "daily_spikes.csv"
    if f.exists():
        q = pd.read_csv(f, parse_dates=["activity_date"]).rename(columns={"activity_date": "Date"})
        q["is_spike"] = q["is_spike"].map({"t": True, "f": False, True: True, False: False})
        m = daily.merge(q, on="Date", how="outer", indicator=True)
        check("SQL daily table has the same days", bool((m._merge == "both").all()), f"{len(q)} days")
        check("SQL daily lines equal Python",
              bool((m.SalesLines == m.sales_lines).all() and (m.CancellationLines == m.cancellation_lines).all()))
        check("SQL daily cancellation value equals Python",
              all(close(a, b, 1e-9) for a, b in zip(m.CancellationValue, m.cancellation_value)))
        check("SQL baseline equals Python", all(close(a, b, 1e-9) for a, b in zip(m.Baseline, m.baseline)))
        check("SQL threshold equals Python", all(close(a, b, 1e-9) for a, b in zip(m.Threshold, m.threshold)))
        check("SQL spike flags equal Python", bool((m.IsSpike == m.is_spike).all()),
              f"SQL {int(q.is_spike.sum())} vs Python {int(daily.IsSpike.sum())}")
    f = sql_dir / "product_top10.csv"
    if f.exists():
        q = pd.read_csv(f, dtype={"stock_code": str})
        p = prod.dropna(subset=["ExcessRank"]).head(10)
        check("SQL top-10 products equal Python (codes and order)",
              list(q.stock_code) == list(p.StockCode), ", ".join(q.stock_code))
        check("SQL top-10 excess cancellation lines equal Python",
              all(close(a, b, 1e-9) for a, b in zip(q.excess_cancellation_lines, p.ExcessCancellationLines)))
    f = sql_dir / "country_summary.csv"
    if f.exists():
        q = pd.read_csv(f).set_index("country")
        p = ctry.set_index("Country")
        check("SQL country cancellation lines equal Python",
              all(int(q.loc[c, "cancellation_lines"]) == int(p.loc[c, "CancellationLines"]) for c in p.index))
    f = sql_dir / "order_match.csv"
    if f.exists():
        q = pd.read_csv(f, dtype={"invoice": str, "source_invoice": str})
        q["whole_order"] = q["whole_order"].map({"t": True, "f": False, True: True, False: False})
        p = pd.read_csv(PROCESSED_DIR / "cancellation_invoice_matching.csv",
                        dtype={"Invoice": str, "SourceInvoice": str})
        mm = p.merge(q, left_on="Invoice", right_on="invoice", how="outer", indicator=True)
        same_src = mm.SourceInvoice.fillna("") == mm.source_invoice.fillna("")
        check("SQL order matching covers the same cancellation invoices", bool((mm._merge == "both").all()),
              f"{len(q):,} invoices")
        check("SQL matched source invoice equals Python", bool(same_src.all()),
              f"{int((~same_src).sum())} differ")
        check("SQL whole-order flags equal Python",
              bool((mm.IsWholeOrderCancellation.fillna(False).astype(bool) == mm.whole_order).all()))
    f = sql_dir / "validation_totals.csv"
    if f.exists():
        q = pd.read_csv(f)
        check("SQL 08_validation.sql reconciliation checks all pass",
              bool((q.result == "PASS").all()), f"{len(q)} checks")


if __name__ == "__main__":
    sys.exit(main())
