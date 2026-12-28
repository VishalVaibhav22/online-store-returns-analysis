"""Daily cancellation summary and rolling-baseline spike detection.

Input : data/processed/transactions_classified.parquet
Output: data/processed/daily_summary.csv  (one row per calendar day, Dec 2009 - Dec 2011)

Method (also in docs/methodology.md and sql/03_daily_spikes.sql):
  ratio_d     = cancellation lines_d / sales lines_d      (null when sales lines_d = 0)
  window_d    = the 28 calendar days d-28 ... d-1         (the current day is excluded)
  baseline_d  = mean of the non-null ratios in window_d
  sd_d        = sample standard deviation (n-1) of those ratios
  threshold_d = baseline_d + 2 * sd_d
  spike_d     = ratio_d > threshold_d
                AND cancellation lines_d >= 10
                AND at least 20 non-null ratios in window_d
"""
from __future__ import annotations

import pandas as pd

from common import (BASELINE_WINDOW_DAYS, CLASS_CANCEL, CLASS_SALE, CLASSIFIED,
                    MIN_BASELINE_OBS, MIN_SPIKE_CANCEL_LINES, PROCESSED_DIR,
                    SPIKE_SD_MULTIPLIER, log)


def merchandise_lines() -> pd.DataFrame:
    df = pd.read_parquet(CLASSIFIED)
    m = df[df.LineClass.isin([CLASS_SALE, CLASS_CANCEL])].copy()
    m["IsCancel"] = m.LineClass == CLASS_CANCEL
    m["AbsQty"] = m["Quantity"].abs().astype("int64")
    m["AbsValue"] = m["AbsQty"] * m["Price"]          # unrounded; rounded only for display
    return m


def daily_summary(m: pd.DataFrame) -> pd.DataFrame:
    sales = m[~m.IsCancel].groupby("InvoiceDay").agg(
        SalesLines=("Invoice", "size"),
        SalesInvoices=("Invoice", "nunique"),
        SalesUnits=("AbsQty", "sum"),
        SalesValue=("AbsValue", "sum"))
    canc = m[m.IsCancel].groupby("InvoiceDay").agg(
        CancellationLines=("Invoice", "size"),
        CancellationInvoices=("Invoice", "nunique"),
        CancellationUnits=("AbsQty", "sum"),
        CancellationValue=("AbsValue", "sum"))

    # every calendar day in the period, including days with no trading
    days = pd.date_range(m.InvoiceDay.min(), m.InvoiceDay.max(), freq="D", name="Date")
    d = pd.DataFrame(index=days).join(sales).join(canc).fillna(0)
    int_cols = ["SalesLines", "SalesInvoices", "SalesUnits",
                "CancellationLines", "CancellationInvoices", "CancellationUnits"]
    d[int_cols] = d[int_cols].astype("int64")

    # same-day ratio; null (not zero) when there were no sales lines
    d["CancelToSalesLineRatio"] = (d.CancellationLines / d.SalesLines).where(d.SalesLines > 0)

    # rolling statistics over the PRECEDING 28 calendar days. A time-based window
    # ('28D') on a complete daily index counts calendar days, not trading days;
    # closed='left' excludes the current day. Null ratios are ignored by
    # mean/std/count, so non-trading days simply do not contribute.
    roll = d["CancelToSalesLineRatio"].rolling(f"{BASELINE_WINDOW_DAYS}D", closed="left")
    d["BaselineObs"] = roll.count().fillna(0).astype("int64")
    d["Baseline"] = roll.mean()
    d["BaselineSD"] = roll.std(ddof=1)
    enough = d["BaselineObs"] >= MIN_BASELINE_OBS
    d.loc[~enough, ["Baseline", "BaselineSD"]] = float("nan")
    d["Threshold"] = d["Baseline"] + SPIKE_SD_MULTIPLIER * d["BaselineSD"]

    d["IsSpike"] = (enough
                    & d["CancelToSalesLineRatio"].notna()
                    & (d["CancelToSalesLineRatio"] > d["Threshold"])
                    & (d["CancellationLines"] >= MIN_SPIKE_CANCEL_LINES))
    # size of the deviation, used to rank spikes
    d["ZScore"] = (d["CancelToSalesLineRatio"] - d["Baseline"]) / d["BaselineSD"]
    d["ExpectedCancellationLinesAtBaseline"] = d["Baseline"] * d["SalesLines"]
    d["ExcessCancellationLinesVsBaseline"] = d["CancellationLines"] - d["ExpectedCancellationLinesAtBaseline"]
    d["DayOfWeek"] = d.index.day_name()

    # rank flagged days: primary = excess cancellation lines over the baseline
    # expectation (combines volume and deviation), tie-break = z-score
    spikes = d[d.IsSpike].sort_values(["ExcessCancellationLinesVsBaseline", "ZScore"],
                                      ascending=False)
    d["SpikeRank"] = pd.Series(range(1, len(spikes) + 1), index=spikes.index)
    d["SpikeRank"] = d["SpikeRank"].astype("Int64")
    return d.reset_index()


def main() -> None:
    m = merchandise_lines()
    d = daily_summary(m)
    d.to_csv(PROCESSED_DIR / "daily_summary.csv", index=False, date_format="%Y-%m-%d")
    s = d[d.IsSpike].sort_values("SpikeRank")
    log(f"{len(d)} calendar days, {int(d.SalesLines.gt(0).sum())} trading days, "
        f"{int(d.BaselineObs.ge(MIN_BASELINE_OBS).sum())} days with a valid baseline, "
        f"{len(s)} spike days")
    cols = ["Date", "DayOfWeek", "SalesLines", "CancellationLines", "CancelToSalesLineRatio",
            "Baseline", "Threshold", "ZScore", "ExcessCancellationLinesVsBaseline", "SpikeRank"]
    print(s[cols].to_string(index=False))


if __name__ == "__main__":
    main()
