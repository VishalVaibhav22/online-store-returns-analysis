"""Product, customer and country summaries plus the spike investigation tables.

Input : data/processed/transactions_classified.parquet, data/processed/daily_summary.csv
Output (data/processed/):
  product_summary.csv        all merchandise stock codes, ranked by excess cancellation lines
  customer_summary.csv       identifiable customers only (missing Customer ID excluded)
  country_summary.csv
  spike_days.csv             every flagged day with its top product, customer and country
  spike_top3_products.csv    product breakdown for the three most significant spikes
  spike_top3_customers.csv   customer breakdown (missing Customer ID shown as its own row)
  spike_top3_countries.csv   country breakdown, with each country's share of that day's sales
  spike_top3_invoices.csv    cancellation invoices on the three days
  cancellation_invoice_matching.csv  each cancellation invoice matched to its likely source order
  top10_products_monthly.csv monthly sales and cancellation lines for the top 10 products
  sensitivity_duplicates.csv results with and without exact-duplicate lines
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from common import MIN_PRODUCT_SALES_LINES, PROCESSED_DIR, log
from detect_spikes import daily_summary, merchandise_lines

MISSING_CUSTOMER = "(missing Customer ID)"


def canonical_descriptions(m: pd.DataFrame) -> pd.Series:
    """One description per StockCode: the most frequent on sales lines (ties:
    alphabetical), falling back to cancellation lines for codes never sold."""
    d = m.dropna(subset=["Description"]).copy()
    d["Description"] = d["Description"].str.strip()
    d["prio"] = np.where(d.IsCancel, 1, 0)
    counts = (d.groupby(["StockCode", "prio", "Description"]).size()
              .rename("n").reset_index()
              .sort_values(["StockCode", "prio", "n", "Description"],
                           ascending=[True, True, False, True]))
    return counts.drop_duplicates("StockCode").set_index("StockCode")["Description"]


def add_ratio_cols(t: pd.DataFrame, overall_ratio: float, total_cancel: int) -> pd.DataFrame:
    t["CancelToSalesLineRatio"] = (t.CancellationLines / t.SalesLines).where(t.SalesLines > 0)
    t["CancellationShare"] = t.CancellationLines / total_cancel
    t["ExpectedCancellationLines"] = t.SalesLines * overall_ratio
    t["ExcessCancellationLines"] = t.CancellationLines - t.ExpectedCancellationLines
    return t


def base_agg(m: pd.DataFrame, keys) -> pd.DataFrame:
    t = (m.assign(SalesLines=~m.IsCancel, CancellationLines=m.IsCancel)
         .groupby(keys, dropna=False)[["SalesLines", "CancellationLines"]].sum()
         .astype("int64"))
    sales, canc = m[~m.IsCancel], m[m.IsCancel]
    t = t.join(sales.groupby(keys, dropna=False).agg(
        SalesInvoices=("Invoice", "nunique"), SalesUnits=("AbsQty", "sum"),
        SalesValue=("AbsValue", "sum")))
    t = t.join(canc.groupby(keys, dropna=False).agg(
        CancellationInvoices=("Invoice", "nunique"), CancellationUnits=("AbsQty", "sum"),
        CancellationValue=("AbsValue", "sum")))
    return t.fillna(0)


def product_summary(m, overall_ratio, total_cancel):
    t = base_agg(m, "StockCode")
    t.insert(0, "Description", canonical_descriptions(m).reindex(t.index))
    t = add_ratio_cols(t, overall_ratio, total_cancel)
    t["EligibleForRanking"] = t.SalesLines >= MIN_PRODUCT_SALES_LINES
    # deterministic order: excess desc, cancellation lines desc, stock code asc
    elig = (t[t.EligibleForRanking].reset_index()
            .sort_values(["ExcessCancellationLines", "CancellationLines", "StockCode"],
                         ascending=[False, False, True], kind="mergesort")
            .set_index("StockCode"))
    t["ExcessRank"] = pd.Series(range(1, len(elig) + 1), index=elig.index)
    t["ExcessRank"] = t["ExcessRank"].astype("Int64")
    t = t.reset_index().sort_values(["ExcessRank", "ExcessCancellationLines"],
                                    ascending=[True, False], na_position="last")
    return t


def customer_summary(m, overall_ratio, total_cancel):
    c = m[m.CustomerID.notna()]
    t = base_agg(c, "CustomerID")
    # a few customers appear under more than one country; report the most frequent
    country = (c.groupby(["CustomerID", "Country"]).size().rename("n").reset_index()
               .sort_values(["CustomerID", "n", "Country"], ascending=[True, False, True])
               .drop_duplicates("CustomerID").set_index("CustomerID")["Country"])
    t.insert(0, "Country", country.reindex(t.index))
    t = add_ratio_cols(t, overall_ratio, total_cancel)
    t["FirstPurchase"] = c.groupby("CustomerID").InvoiceDay.min()
    t["LastActivity"] = c.groupby("CustomerID").InvoiceDay.max()
    return t.reset_index().sort_values("ExcessCancellationLines", ascending=False)


def country_summary(m, overall_ratio, total_cancel):
    t = base_agg(m, "Country")
    t = add_ratio_cols(t, overall_ratio, total_cancel)
    t["SalesLineShare"] = t.SalesLines / t.SalesLines.sum()
    # >1 means the country's share of cancellations exceeds its share of sales lines
    t["RepresentationIndex"] = (t.CancellationShare / t.SalesLineShare).where(t.SalesLineShare > 0)
    t["IdentifiedCustomers"] = m[m.CustomerID.notna()].groupby("Country").CustomerID.nunique()
    t["IdentifiedCustomers"] = t["IdentifiedCustomers"].fillna(0).astype("int64")
    return t.reset_index().sort_values("CancellationLines", ascending=False)


def top_contributors(m: pd.DataFrame, spike_days: pd.DatetimeIndex, desc: pd.Series) -> pd.DataFrame:
    rows = []
    for day in spike_days:
        c = m[m.IsCancel & (m.InvoiceDay == day)]
        p = c.groupby("StockCode").agg(lines=("Invoice", "size"), value=("AbsValue", "sum"))
        p = p.sort_values(["lines", "value"], ascending=False)
        k = c.assign(Cust=c.CustomerID.astype("string").fillna(MISSING_CUSTOMER))
        cu = k.groupby("Cust").agg(lines=("Invoice", "size"), value=("AbsValue", "sum"))
        cu = cu.sort_values(["lines", "value"], ascending=False)
        co = c.groupby("Country").agg(lines=("Invoice", "size")).sort_values("lines", ascending=False)
        top_code = p.index[0]
        rows.append({
            "Date": day,
            "TopProductCode": top_code,
            "TopProduct": desc.get(top_code, top_code),
            "TopProductCancellationLines": int(p.lines.iloc[0]),
            "TopProductShareOfDay": p.lines.iloc[0] / len(c),
            "TopCustomer": cu.index[0],
            "TopCustomerCancellationLines": int(cu.lines.iloc[0]),
            "TopCustomerShareOfDay": cu.lines.iloc[0] / len(c),
            "DominantCountry": co.index[0],
            "DominantCountryShareOfDay": co.lines.iloc[0] / len(c),
            "CancellationInvoicesOnDay": c.Invoice.nunique(),
            "DistinctProductsCancelled": c.StockCode.nunique(),
        })
    return pd.DataFrame(rows)


def spike_breakdowns(m, top3, desc):
    prods, custs, ctrys, invs = [], [], [], []
    for rank, day in zip(top3.SpikeRank, top3.Date):
        day_all = m[m.InvoiceDay == day]
        c = day_all[day_all.IsCancel]
        s = day_all[~day_all.IsCancel]
        n = len(c)
        v = c.AbsValue.sum()

        p = c.groupby("StockCode").agg(CancellationLines=("Invoice", "size"),
                                       CancellationUnits=("AbsQty", "sum"),
                                       CancellationValue=("AbsValue", "sum"),
                                       CancellationInvoices=("Invoice", "nunique"),
                                       Customers=("CustomerID", "nunique"))
        p.insert(0, "Description", desc.reindex(p.index))
        p["ShareOfDayLines"] = p.CancellationLines / n
        p["ShareOfDayValue"] = p.CancellationValue / v
        p = p.sort_values(["CancellationLines", "CancellationValue"], ascending=False).reset_index()
        p.insert(0, "SpikeRank", rank)
        p.insert(1, "Date", day)
        p["RankByLines"] = range(1, len(p) + 1)
        p["RankByValue"] = p.CancellationValue.rank(ascending=False, method="first").astype(int)
        prods.append(p)

        k = c.assign(Customer=c.CustomerID.astype("string").fillna(MISSING_CUSTOMER))
        cu = k.groupby(["Customer"]).agg(Country=("Country", "first"),
                                         CancellationLines=("Invoice", "size"),
                                         CancellationInvoices=("Invoice", "nunique"),
                                         CancellationUnits=("AbsQty", "sum"),
                                         CancellationValue=("AbsValue", "sum"),
                                         DistinctProducts=("StockCode", "nunique"))
        cu["ShareOfDayLines"] = cu.CancellationLines / n
        cu["ShareOfDayValue"] = cu.CancellationValue / v
        cu = cu.sort_values(["CancellationLines", "CancellationValue"], ascending=False).reset_index()
        cu.insert(0, "SpikeRank", rank); cu.insert(1, "Date", day)
        custs.append(cu)

        co = c.groupby("Country").agg(CancellationLines=("Invoice", "size"),
                                      CancellationValue=("AbsValue", "sum"),
                                      Customers=("CustomerID", "nunique"))
        sl = s.groupby("Country").size().rename("SalesLinesOnDay")
        co = co.join(sl, how="outer").fillna(0)
        co["ShareOfDayCancellationLines"] = co.CancellationLines / n
        co["ShareOfDaySalesLines"] = co.SalesLinesOnDay / len(s)
        co = co[co.CancellationLines > 0].sort_values("CancellationLines", ascending=False).reset_index()
        co.insert(0, "SpikeRank", rank); co.insert(1, "Date", day)
        ctrys.append(co)

        iv = k.groupby("Invoice").agg(Customer=("Customer", "first"), Country=("Country", "first"),
                                      Time=("InvoiceDate", "min"), Lines=("Invoice", "size"),
                                      Units=("AbsQty", "sum"), Value=("AbsValue", "sum"))
        iv["ShareOfDayLines"] = iv.Lines / n
        iv["Time"] = iv["Time"].dt.strftime("%H:%M")
        iv = iv.sort_values("Lines", ascending=False).reset_index()
        iv.insert(0, "SpikeRank", rank); iv.insert(1, "Date", day)
        invs.append(iv)
    return (pd.concat(prods), pd.concat(custs), pd.concat(ctrys), pd.concat(invs))


def order_matching(m: pd.DataFrame) -> pd.DataFrame:
    """Link each cancellation invoice to the order it most likely reverses.

    For every cancellation line with a Customer ID, find the most recent earlier
    (or same-time) sales line for the same customer and stock code. The source
    order of a cancellation invoice is the sales invoice matched by most of its
    lines. This is an inference from matching keys - the dataset has no explicit
    link between a cancellation and its original order.
    """
    c = m[m.IsCancel & m.CustomerID.notna()].sort_values("InvoiceDate")
    # ties at the same timestamp: merge_asof takes the last row, i.e. the
    # highest invoice number (SQL: ORDER BY invoice_date DESC, invoice DESC)
    s = (m[~m.IsCancel & m.CustomerID.notna()].sort_values(["InvoiceDate", "Invoice"])
         [["CustomerID", "StockCode", "InvoiceDate", "Invoice"]]
         .rename(columns={"InvoiceDate": "SaleTime", "Invoice": "SourceInvoice"}))
    j = pd.merge_asof(c[["CustomerID", "StockCode", "InvoiceDate", "Invoice", "Country"]], s,
                      left_on="InvoiceDate", right_on="SaleTime",
                      by=["CustomerID", "StockCode"], direction="backward")
    j["LagDays"] = (j.InvoiceDate - j.SaleTime).dt.total_seconds() / 86400

    def mode_or_none(v):
        # most frequent source invoice; ties -> lowest invoice number (as in SQL)
        v = v.dropna()
        if not len(v):
            return None
        vc = v.value_counts()
        return min(vc[vc == vc.max()].index)

    inv = j.groupby("Invoice").agg(
        CustomerID=("CustomerID", "first"), Country=("Country", "first"),
        CancellationTime=("InvoiceDate", "min"), CancellationLines=("Invoice", "size"),
        DistinctProducts=("StockCode", "nunique"), MatchedLines=("SourceInvoice", "count"),
        SourceInvoice=("SourceInvoice", mode_or_none), MedianLagDays=("LagDays", "median"))
    src_codes = (m[~m.IsCancel].groupby("Invoice").StockCode.nunique()
                 .rename("SourceInvoiceProducts"))
    inv = inv.join(src_codes, on="SourceInvoice")
    # distinct products of the cancellation that were matched to the source invoice
    on_src = j[j.SourceInvoice.notna()]
    on_src = on_src[on_src.SourceInvoice == on_src.Invoice.map(inv.SourceInvoice)]
    inv["ProductsMatchedToSource"] = on_src.groupby("Invoice").StockCode.nunique()
    inv["ProductsMatchedToSource"] = inv["ProductsMatchedToSource"].fillna(0).astype("int64")
    inv["ShareOfSourceOrderCancelled"] = inv.ProductsMatchedToSource / inv.SourceInvoiceProducts
    inv["IsWholeOrderCancellation"] = inv.ShareOfSourceOrderCancelled >= 1
    inv["CancellationDay"] = inv.CancellationTime.dt.normalize()
    return inv.reset_index()


def top_product_monthly(m: pd.DataFrame, products: pd.DataFrame, n: int = 10) -> pd.DataFrame:
    codes = list(products.dropna(subset=["ExcessRank"]).head(n).StockCode)
    t = m[m.StockCode.isin(codes)].assign(Month=lambda x: x.InvoiceDay.dt.to_period("M").astype(str))
    g = (t.assign(SalesLines=~t.IsCancel, CancellationLines=t.IsCancel)
         .groupby(["StockCode", "Month"])[["SalesLines", "CancellationLines"]].sum().reset_index())
    g = g.merge(products[["StockCode", "Description", "ExcessRank"]], on="StockCode")
    return g.sort_values(["ExcessRank", "Month"])


def sensitivity(m: pd.DataFrame, daily: pd.DataFrame, products: pd.DataFrame) -> pd.DataFrame:
    """Re-run the core results without exact-duplicate lines."""
    m2 = m[~m.IsExactDuplicate]
    d2 = daily_summary(m2)
    r2 = (m2.IsCancel.sum() / (~m2.IsCancel).sum())
    p2 = product_summary(m2, r2, int(m2.IsCancel.sum()))
    top_a = list(products.dropna(subset=["ExcessRank"]).head(10).StockCode)
    top_b = list(p2.dropna(subset=["ExcessRank"]).head(10).StockCode)
    spikes_a = set(daily[daily.IsSpike].Date)
    spikes_b = set(d2[d2.IsSpike].Date)
    top3_a = list(daily[daily.IsSpike].sort_values("SpikeRank").Date.head(3))
    top3_b = list(d2[d2.IsSpike].sort_values("SpikeRank").Date.head(3))
    fmt = lambda xs: ", ".join(pd.Timestamp(x).strftime("%Y-%m-%d") for x in xs)
    rows = [
        ("Sales lines", int((~m.IsCancel).sum()), int((~m2.IsCancel).sum())),
        ("Cancellation lines", int(m.IsCancel.sum()), int(m2.IsCancel.sum())),
        ("Overall cancellation-to-sales line ratio",
         m.IsCancel.sum() / (~m.IsCancel).sum(), r2),
        ("Spike days flagged", len(spikes_a), len(spikes_b)),
        ("Spike days in both runs", len(spikes_a & spikes_b), len(spikes_a & spikes_b)),
        ("Three most significant spikes", fmt(top3_a), fmt(top3_b)),
        ("Top 10 products in both runs", len(set(top_a) & set(top_b)), len(set(top_a) & set(top_b))),
        ("Spike days only with duplicates kept", fmt(sorted(spikes_a - spikes_b)), ""),
        ("Spike days only with duplicates removed", "", fmt(sorted(spikes_b - spikes_a))),
    ]
    return pd.DataFrame(rows, columns=["Measure", "Duplicates kept (main analysis)",
                                       "Duplicates removed"])


def main() -> None:
    m = merchandise_lines()
    total_cancel = int(m.IsCancel.sum())
    total_sales = int((~m.IsCancel).sum())
    overall_ratio = total_cancel / total_sales
    log(f"Overall cancellation-to-sales line ratio: {total_cancel:,} / {total_sales:,} = {overall_ratio:.4%}")

    daily = pd.read_csv(PROCESSED_DIR / "daily_summary.csv", parse_dates=["Date"])
    desc = canonical_descriptions(m)

    products = product_summary(m, overall_ratio, total_cancel)
    customers = customer_summary(m, overall_ratio, total_cancel)
    countries = country_summary(m, overall_ratio, total_cancel)

    spikes = daily[daily.IsSpike].sort_values("SpikeRank")
    contrib = top_contributors(m, pd.DatetimeIndex(spikes.Date), desc)
    spike_days = spikes[["SpikeRank", "Date", "DayOfWeek", "SalesLines", "CancellationLines",
                         "CancellationInvoices", "CancellationUnits", "CancellationValue",
                         "CancelToSalesLineRatio", "Baseline", "BaselineSD", "Threshold", "ZScore",
                         "ExcessCancellationLinesVsBaseline"]].merge(contrib, on="Date")

    top3 = spikes.head(3)
    p3, c3, k3, i3 = spike_breakdowns(m, top3, desc)
    sens = sensitivity(m, daily, products)

    match = order_matching(m)
    i3 = i3.merge(match[["Invoice", "SourceInvoice", "SourceInvoiceProducts",
                         "ShareOfSourceOrderCancelled", "IsWholeOrderCancellation",
                         "MedianLagDays"]], on="Invoice", how="left")
    by_day = match.groupby("CancellationDay").agg(
        WholeOrderCancellationInvoices=("IsWholeOrderCancellation", "sum"),
        MedianLagDaysToCancellation=("MedianLagDays", "median"))
    spike_days = spike_days.merge(by_day, left_on="Date", right_index=True, how="left")
    monthly = top_product_monthly(m, products)

    out = {
        "cancellation_invoice_matching.csv": match.drop(columns=["CancellationDay"]),
        "top10_products_monthly.csv": monthly,
        "product_summary.csv": products, "customer_summary.csv": customers,
        "country_summary.csv": countries, "spike_days.csv": spike_days,
        "spike_top3_products.csv": p3, "spike_top3_customers.csv": c3,
        "spike_top3_countries.csv": k3, "spike_top3_invoices.csv": i3,
        "sensitivity_duplicates.csv": sens,
    }
    for name, t in out.items():
        t.to_csv(PROCESSED_DIR / name, index=False, date_format="%Y-%m-%d")
    log("Wrote " + ", ".join(out))

    cols = ["ExcessRank", "StockCode", "Description", "SalesLines", "CancellationLines",
            "CancelToSalesLineRatio", "CancellationShare", "ExpectedCancellationLines",
            "ExcessCancellationLines", "CancellationValue"]
    print(products.head(10)[cols].to_string(index=False))
    print(sens.to_string(index=False))


if __name__ == "__main__":
    main()
