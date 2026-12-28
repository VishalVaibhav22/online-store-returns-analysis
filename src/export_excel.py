"""Build excel/Returns_Spike_Tracker.xlsx from the pipeline outputs.

Inputs are the aggregated CSVs written by clean_data.py, detect_spikes.py and
build_summaries.py (no raw rows go into the workbook). Every derived metric in
the workbook (ratios, rolling baseline, threshold, spike flag, ranks, shares,
expected / excess lines) is an Excel formula, so the workbook recalculates if
the parameters on the README sheet are changed. Daily, product, customer and
country counts are inputs (blue text); they are aggregates of the cleaned data.

    python src/export_excel.py
"""
from __future__ import annotations

import datetime as dt

import pandas as pd
import xlsxwriter

from common import (BASELINE_WINDOW_DAYS, EXCEL_OUT, MIN_BASELINE_OBS,
                    MIN_PRODUCT_SALES_LINES, MIN_SPIKE_CANCEL_LINES, PROCESSED_DIR,
                    SPIKE_SD_MULTIPLIER, log)

FONT = "Arial"
NAVY, TEAL, AMBER, GREY = "#1B2A41", "#2F7F7A", "#D9822B", "#5F6B7A"
SPIKE_FILL, TOP_FILL, INPUT_FILL = "#FBE7D3", "#E2EFED", "#FFF8DC"
INPUT_BLUE = "#0000FF"



def read(name, **kw):
    return pd.read_csv(PROCESSED_DIR / name, **kw)


class Book:
    """Thin wrapper holding the workbook and a cache of formats."""

    def __init__(self, path):
        self.wb = xlsxwriter.Workbook(str(path), {"nan_inf_to_errors": False})
        self.wb.set_properties({"title": "Online Store Returns Analysis",
                                "subject": "Retail cancellation analytics, UCI Online Retail II 2009-2011"})
        self._fmt = {}

    def f(self, **props):
        base = {"font_name": FONT, "font_size": 10, "valign": "top"}
        base.update(props)
        key = tuple(sorted(base.items()))
        if key not in self._fmt:
            self._fmt[key] = self.wb.add_format(base)
        return self._fmt[key]


# number formats
SPIKE_WIDTHS = [7, 12, 10, 9, 10, 10, 8, 11, 9, 10, 13, 46, 9, 9, 11, 9, 16, 10, 12, 12, 12, 12]
GBP = "£#,##0.00"
INT = "#,##0"
PCT = "0.00%"
PCT1 = "0.0%"
DEC1 = "#,##0.0"
DEC2 = "0.00"
DATE = "dd mmm yyyy"


def title(ws, b, text, sub=None):
    ws.write(0, 0, text, b.f(bold=True, font_size=14, font_color=NAVY))
    if sub:
        ws.write(1, 0, sub, b.f(font_color=GREY, italic=True))


def header_fmt(b):
    return b.f(bold=True, font_color="#FFFFFF", bg_color=NAVY, text_wrap=True, valign="vcenter", border=1,
               border_color="#D0D5DB")


def table(ws, b, name, first_row, first_col, headers, n_rows, widths=None, style="Table Style Light 1"):
    """Create an Excel table (with filter buttons) whose cells are written afterwards."""
    last_row = first_row + max(n_rows, 1)
    ws.add_table(first_row, first_col, last_row, first_col + len(headers) - 1, {
        "name": name, "style": style, "autofilter": True,
        "columns": [{"header": h, "header_format": header_fmt(b)} for h in headers]})
    ws.set_row(first_row, 30)
    if widths:
        for i, w in enumerate(widths):
            ws.set_column(first_col + i, first_col + i, w)
    return first_row + 1, last_row


def val(x):
    """Cached value for a formula cell ('' for missing)."""
    if x is None or (isinstance(x, float) and pd.isna(x)):
        return ""
    if isinstance(x, (bool,)):
        return "TRUE" if x else "FALSE"
    return x


def as_date(s):
    return dt.datetime.strptime(str(s)[:10], "%Y-%m-%d")


def sheet_readme(b, daily_rows, n_products):
    ws = b.wb.add_worksheet("README")
    ws.hide_gridlines(2)
    ws.set_column(0, 0, 34)
    ws.set_column(1, 1, 16)
    ws.set_column(2, 2, 90)
    title(ws, b, "ONLINE STORE RETURNS ANALYSIS",
          "Retail Cancellation Analytics | UCI Online Retail II | 2009–2011")
    wrap = b.f(text_wrap=True)
    bold = b.f(bold=True, font_color=NAVY, font_size=11)
    ws.merge_range(3, 0, 3, 2,
                   "Purpose: find days when cancellation activity rose well above its recent normal level, and "
                   "show which products, customers and countries drove it. Cancellation invoices (prefixed 'C') "
                   "are used as a proxy for return-related activity; they are not verified physical returns, and "
                   "the metric is not a return rate.", b.f(text_wrap=True))
    ws.set_row(3, 44)

    r = 5
    ws.write(r, 0, "Key figures (formulas)", bold)
    d0, d1 = 2, daily_rows + 1  # Daily_Summary data rows (Excel 1-based)

    def dsum(col):
        return f"SUM(Daily_Summary!${col}${d0}:${col}${d1})"

    key = [
        ("Calendar days", f"=COUNT(Daily_Summary!$A${d0}:$A${d1})", INT, None),
        ("Trading days (at least one sale line)", f"=COUNTIF(Daily_Summary!$C${d0}:$C${d1},\">0\")", INT, None),
        ("Merchandise sales lines", f"={dsum('C')}", INT, "TotalSalesLines"),
        ("Merchandise cancellation lines", f"={dsum('F')}", INT, "TotalCancellationLines"),
        ("Unique sales invoices", f"={dsum('D')}", INT, None),
        ("Unique cancellation invoices", f"={dsum('G')}", INT, None),
        ("Cancellation value (GBP)", f"={dsum('I')}", GBP, None),
        ("Cancellation-to-Sales Line Ratio (all days)", "=TotalCancellationLines/TotalSalesLines", PCT, "OverallRatio"),
        ("Flagged spike days", f"=COUNTIF(Daily_Summary!$O${d0}:$O${d1},TRUE)", INT, None),
        ("Products eligible for ranking", f"=COUNTIF(Product_Summary!$O:$O,TRUE)", INT, None),
    ]
    for i, (label, formula, fmt, name) in enumerate(key):
        ws.write(r + 1 + i, 0, label, b.f())
        ws.write_formula(r + 1 + i, 1, formula, b.f(num_format=fmt, bold=True, font_color=NAVY))
        if name:
            b.wb.define_name(name, f"=README!$B${r + 2 + i}")
    ws.write(r + 1, 2, "Totals are sums of Daily_Summary; the ratio is total cancellation lines / total sales lines.",
             b.f(font_color=GREY, italic=True))

    r = r + len(key) + 2
    ws.write(r, 0, "Parameters (editable inputs)", bold)
    params = [
        ("Baseline window (calendar days)", BASELINE_WINDOW_DAYS, None,
         "Fixed at 28: the Daily_Summary formulas reference the 28 rows above each day (one row per calendar "
         "day). Changing this cell does not change the window."),
        ("Minimum valid baseline observations", MIN_BASELINE_OBS, "MinBaselineObs",
         "A baseline is only calculated when the previous 28 days contain at least this many days with sales."),
        ("Threshold multiplier (sample SD)", SPIKE_SD_MULTIPLIER, "SDMultiplier",
         "Spike threshold = baseline + multiplier × sample standard deviation of the previous 28 days' ratios."),
        ("Minimum cancellation lines on a spike day", MIN_SPIKE_CANCEL_LINES, "MinSpikeLines",
         "Stops very quiet days being flagged on a high ratio from a handful of lines."),
        ("Minimum sales lines for product ranking", MIN_PRODUCT_SALES_LINES, "MinProductSalesLines",
         "Products with fewer sales lines are shown but not ranked."),
    ]
    for i, (label, value, name, note) in enumerate(params):
        rr = r + 1 + i
        ws.write(rr, 0, label, b.f())
        ws.write_number(rr, 1, value, b.f(font_color=INPUT_BLUE, bg_color=INPUT_FILL, bold=True, border=1,
                                          border_color="#D0D5DB", num_format="0.0" if value % 1 else "0"))
        ws.write(rr, 2, note, b.f(font_color=GREY, text_wrap=True))
        if name:
            b.wb.define_name(name, f"=README!$B${rr + 1}")

    r = r + len(params) + 2
    ws.write(r, 0, "Sheets", bold)
    sheets = [
        ("Data_Quality", "Row-count waterfall from raw rows to analysed lines, data-quality checks, classification "
                         "rules and the duplicate sensitivity test."),
        ("Daily_Summary", "One row per calendar day (including days without trading): sales and cancellation "
                          "activity, rolling 28-day baseline, threshold and spike flag. Spike days are shaded amber."),
        ("Spike_Analysis", "Trend chart, all flagged spike days ranked, and the investigation of the three most "
                           "significant spikes (observations, then labelled hypotheses)."),
        ("Product_Summary", f"All {n_products:,} merchandise products: cancellation ratio, share, expected and "
                            "excess cancellation lines, and the excess ranking (top 10 shaded)."),
        ("Customer_Summary", "Identified customers only (rows without a Customer ID cannot be attributed)."),
        ("Country_Summary", "Countries with ratio, share of cancellation lines and representation index."),
        ("Metrics_Glossary", "Definitions and formulas for every metric, with the matching Power BI measure."),
        ("Chart_Data", "Hidden helper ranges for the trend chart (#N/A values are intentional chart gaps)."),
    ]
    for i, (s, desc) in enumerate(sheets):
        ws.write_url(r + 1 + i, 0, f"internal:'{s}'!A1", b.f(font_color=TEAL, underline=1), string=s)
        ws.merge_range(r + 1 + i, 1, r + 1 + i, 2, desc, wrap)
        ws.set_row(r + 1 + i, 28)

    r = r + len(sheets) + 2
    ws.write(r, 0, "How to read the formatting", bold)
    ws.write(r + 1, 0, "Blue text on cream", b.f(font_color=INPUT_BLUE, bg_color=INPUT_FILL, bold=True))
    ws.merge_range(r + 1, 1, r + 1, 2, "Editable parameter", wrap)
    ws.write(r + 2, 0, "Blue text", b.f(font_color=INPUT_BLUE))
    ws.merge_range(r + 2, 1, r + 2, 2, "Aggregated input values from the Python pipeline (counts, values)", wrap)
    ws.write(r + 3, 0, "Black text", b.f())
    ws.merge_range(r + 3, 1, r + 3, 2, "Excel formula", wrap)
    ws.write(r + 4, 0, "Amber shading", b.f(bg_color=SPIKE_FILL))
    ws.merge_range(r + 4, 1, r + 4, 2, "Flagged spike day", wrap)
    ws.write(r + 5, 0, "Teal shading", b.f(bg_color=TOP_FILL))
    ws.merge_range(r + 5, 1, r + 5, 2, "Top 10 product by excess cancellation lines", wrap)

    r = r + 7
    ws.write(r, 0, "Source and build", bold)
    notes = [
        "Data: UCI Machine Learning Repository, 'Online Retail II' (Chen, 2019), sheets 'Year 2009-2010' and "
        "'Year 2010-2011' of online_retail_II.xlsx: a UK-based online gift retailer, 1 Dec 2009 to 9 Dec 2011. "
        "https://archive.ics.uci.edu/dataset/502/online+retail+ii (CC BY 4.0).",
        "1–9 Dec 2010 appears in both sheets with identical rows; it is counted once. Postage, fees, manual "
        "adjustments, discounts, samples, gift vouchers, bad-debt adjustments and test lines are excluded from "
        "merchandise metrics but kept in the audit trail (see Data_Quality).",
        "Counts are lines (invoice × product rows), not units or orders. Exact duplicate lines are kept "
        "(evidence suggests genuine repeated scans); removing them leaves all 31 spike days and the top 10 "
        "unchanged (Data_Quality, sensitivity test).",
        "Built from data/processed/*.csv; rebuild with python src/run_pipeline.py.",
    ]
    for i, n in enumerate(notes):
        ws.merge_range(r + 1 + i, 0, r + 1 + i, 2, n, wrap)
        ws.set_row(r + 1 + i, 30)
    ws.activate()
    return ws


def sheet_data_quality(b):
    ws = b.wb.add_worksheet("Data_Quality")
    ws.hide_gridlines(2)
    title(ws, b, "Data quality and cleaning audit",
          "No rows are deleted from the source file: every raw row is classified and the reason recorded.")
    stages = read("data_quality_stages.csv")
    checks = read("data_quality_checks.csv")
    rules = read("classification_rules.csv")
    sens = read("sensitivity_duplicates.csv")

    # waterfall --------------------------------------------------------------
    r0 = 3
    ws.write(r0 - 1, 0, "Row-count waterfall", b.f(bold=True, font_color=NAVY, font_size=11))
    first, last = table(ws, b, "DQ_Waterfall", r0, 0,
                        ["Step", "Stage", "Description", "Rows", "Share of raw rows"], len(stages),
                        [7, 30, 62, 14, 14])
    raw_row = None
    subtotal_from = None
    for i, s in stages.iterrows():
        rr = first + i
        ex = rr + 1  # Excel row number
        ws.write_number(rr, 0, int(s.Step), b.f())
        ws.write(rr, 1, s.Stage, b.f(bold=s.Stage in ("Subtotal", "Result")))
        ws.write(rr, 2, s.Description, b.f(text_wrap=True, bold=s.Stage in ("Subtotal", "Result")))
        num = b.f(num_format=INT + ";-" + INT, bold=s.Stage in ("Subtotal", "Result"))
        if s.Description == "Both sheets combined":
            ws.write_formula(rr, 3, f"=D{ex - 2}+D{ex - 1}", num, int(s.Rows))
            raw_row, subtotal_from = ex, ex
        elif s.Stage == "Subtotal":
            ws.write_formula(rr, 3, f"=D{subtotal_from}+SUM(D{subtotal_from + 1}:D{ex - 1})", num, int(s.Rows))
            subtotal_from = ex
        elif s.Description == "Merchandise lines used in the analysis":
            ws.write_formula(rr, 3, f"=D{ex - 2}+D{ex - 1}", num, int(s.Rows))
            used_row = ex
        else:
            ws.write_number(rr, 3, int(s.Rows), b.f(num_format=INT + ";-" + INT, font_color=INPUT_BLUE))
        if raw_row and ex >= raw_row:
            ws.write_formula(rr, 4, f"=ABS(D{ex})/$D${raw_row}", b.f(num_format="0.00%"))
    rr = last + 1
    ws.write(rr, 2, "Check: merchandise lines before checks − exclusions − lines used (must be 0)",
             b.f(italic=True, font_color=GREY))
    ws.write_formula(rr, 3, f"=D{subtotal_from}+D{subtotal_from + 1}+D{subtotal_from + 2}-D{used_row}",
                     b.f(num_format=INT, bold=True), 0)

    # checks -------------------------------------------------------------------
    r1 = rr + 3
    ws.write(r1 - 1, 0, "Data-quality checks", b.f(bold=True, font_color=NAVY, font_size=11))
    first, last = table(ws, b, "DQ_Checks", r1, 0, ["#", "Check", "Value", "Out of", "Share"], len(checks))
    for i, c in checks.iterrows():
        rr = first + i
        ws.write_number(rr, 0, i + 1, b.f())
        ws.write(rr, 1, c.Check, b.f(text_wrap=True))
        v = c.Value
        try:
            v = float(v)
            ws.write_number(rr, 2, v, b.f(num_format=INT, font_color=INPUT_BLUE))
        except ValueError:
            ws.write(rr, 2, v, b.f(font_color=INPUT_BLUE))
        if pd.notna(c["Out of"]):
            ws.write_number(rr, 3, float(c["Out of"]), b.f(num_format=INT, font_color=INPUT_BLUE))
            ws.write_formula(rr, 4, f"=C{rr + 1}/D{rr + 1}", b.f(num_format="0.00%"), float(c.Share))
    ws.set_column(1, 1, 62)

    # rules ------------------------------------------------------------------
    r2 = last + 3
    ws.write(r2 - 1, 0, "Classification rules (applied in this order; first match wins)",
             b.f(bold=True, font_color=NAVY, font_size=11))
    first, last = table(ws, b, "DQ_Rules", r2, 0, ["Rule", "Condition", "Resulting class"], len(rules))
    for i, c in rules.iterrows():
        ws.write(first + i, 0, str(c.Rule), b.f())
        ws.write(first + i, 1, c.Condition, b.f(text_wrap=True))
        ws.write(first + i, 2, c["Resulting class"], b.f())

    # sensitivity ------------------------------------------------------------
    r3 = last + 3
    ws.write(r3 - 1, 0, "Sensitivity test: exact duplicate lines kept vs removed",
             b.f(bold=True, font_color=NAVY, font_size=11))
    first, last = table(ws, b, "DQ_Sensitivity", r3, 0, ["Measure", "Duplicates kept (main analysis)",
                                                         "Duplicates removed"], len(sens))
    for i, c in sens.iterrows():
        ws.write(first + i, 0, c.Measure, b.f(text_wrap=True))
        for j, col in enumerate(["Duplicates kept (main analysis)", "Duplicates removed"]):
            v = c[col]
            if pd.isna(v):
                ws.write(first + i, 1 + j, "(none)", b.f(font_color=GREY))
                continue
            try:
                fv = float(v)
                fmt = PCT if fv < 1 else INT
                ws.write_number(first + i, 1 + j, fv, b.f(num_format=fmt, font_color=INPUT_BLUE))
            except ValueError:
                ws.write(first + i, 1 + j, v, b.f(font_color=INPUT_BLUE, text_wrap=True))
    ws.freeze_panes(1, 0)


DAILY_HEADERS = ["Date", "Day", "Sales lines", "Sales invoices", "Sales value (GBP)", "Cancellation lines",
                 "Cancellation invoices", "Cancellation units", "Cancellation value (GBP)",
                 "Cancellation-to-Sales Line Ratio", "Baseline observations", "28-day baseline",
                 "Baseline SD", "Spike threshold", "Spike day", "Z score", "Expected cancellation lines at baseline",
                 "Excess cancellation lines vs baseline", "Spike rank"]


def sheet_daily(b, d):
    ws = b.wb.add_worksheet("Daily_Summary")
    n = len(d)
    first, last = table(ws, b, "Daily", 0, 0, DAILY_HEADERS, n,
                        [12, 10, 10, 10, 13, 11, 11, 11, 13, 13, 11, 11, 10, 11, 9, 8, 13, 13, 8])
    s, e = 2, n + 1  # Excel rows of the data
    inp = lambda fmt: b.f(num_format=fmt, font_color=INPUT_BLUE)
    for i, row in d.iterrows():
        rr = first + i
        x = rr + 1
        ws.write_datetime(rr, 0, as_date(row.Date), inp(DATE))
        ws.write(rr, 1, row.DayOfWeek, b.f(font_color=INPUT_BLUE))
        ws.write_number(rr, 2, row.SalesLines, inp(INT))
        ws.write_number(rr, 3, row.SalesInvoices, inp(INT))
        ws.write_number(rr, 4, row.SalesValue, inp(GBP))
        ws.write_number(rr, 5, row.CancellationLines, inp(INT))
        ws.write_number(rr, 6, row.CancellationInvoices, inp(INT))
        ws.write_number(rr, 7, row.CancellationUnits, inp(INT))
        ws.write_number(rr, 8, row.CancellationValue, inp(GBP))
        ws.write_formula(rr, 9, f'=IF(C{x}>0,F{x}/C{x},"")', b.f(num_format=PCT), val(row.CancelToSalesLineRatio))
        a, z = max(s, x - BASELINE_WINDOW_DAYS), x - 1
        if x == s:
            ws.write_formula(rr, 10, "=0", b.f(num_format="0"), 0)
        else:
            ws.write_formula(rr, 10, f"=COUNT(J{a}:J{z})", b.f(num_format="0"), int(row.BaselineObs))
        if x == s:
            ws.write_formula(rr, 11, '=""', b.f(), "")
            ws.write_formula(rr, 12, '=""', b.f(), "")
        else:
            ws.write_formula(rr, 11, f'=IF(K{x}>=MinBaselineObs,AVERAGE(J{a}:J{z}),"")', b.f(num_format=PCT),
                             val(row.Baseline))
            ws.write_formula(rr, 12, f'=IF(K{x}>=MinBaselineObs,STDEV(J{a}:J{z}),"")', b.f(num_format=PCT),
                             val(row.BaselineSD))
        ws.write_formula(rr, 13, f'=IF(L{x}="","",L{x}+SDMultiplier*M{x})', b.f(num_format=PCT), val(row.Threshold))
        ws.write_formula(rr, 14, f'=IF(OR(N{x}="",J{x}=""),FALSE,AND(J{x}>N{x},F{x}>=MinSpikeLines))',
                         b.f(align="center"), val(bool(row.IsSpike)))
        ws.write_formula(rr, 15, f'=IF(OR(L{x}="",J{x}=""),"",(J{x}-L{x})/M{x})', b.f(num_format=DEC2),
                         val(row.ZScore))
        ws.write_formula(rr, 16, f'=IF(L{x}="","",L{x}*C{x})', b.f(num_format=DEC1),
                         val(row.ExpectedCancellationLinesAtBaseline))
        ws.write_formula(rr, 17, f'=IF(L{x}="","",F{x}-Q{x})', b.f(num_format=DEC1),
                         val(row.ExcessCancellationLinesVsBaseline))
        ws.write_formula(rr, 18, f'=IF(O{x},1+SUMPRODUCT(($O${s}:$O${e}=TRUE)*($R${s}:$R${e}>R{x})),"")',
                         b.f(num_format="0", bold=True), val(row.SpikeRank))
    ws.conditional_format(f"A{s}:S{e}", {"type": "formula", "criteria": f"=$O{s}=TRUE",
                                          "format": b.wb.add_format({"bg_color": SPIKE_FILL})})
    ws.conditional_format(f"S{s}:S{e}", {"type": "cell", "criteria": "<=", "value": 3,
                                          "format": b.wb.add_format({"font_color": "#B5461F", "bold": True})})
    ws.freeze_panes(1, 1)
    for c, note in [(9, "Cancellation lines / sales lines for the day. Blank when there were no sales lines "
                        "(not zero)."),
                    (10, "Days with a valid ratio among the previous 28 calendar days (the current day is "
                         "excluded)."),
                    (11, "Mean of the valid ratios in the previous 28 calendar days. Needs at least "
                         "MinBaselineObs (README) observations."),
                    (12, "Sample standard deviation (STDEV) of the same ratios."),
                    (13, "Baseline + SDMultiplier × Baseline SD."),
                    (14, "TRUE when the ratio is above the threshold AND there are at least MinSpikeLines "
                         "cancellation lines."),
                    (18, "Spike days ranked by excess cancellation lines vs baseline (largest = 1).")]:
        ws.write_comment(0, c, note, {"x_scale": 2, "y_scale": 1.2})
    return s, e


def sheet_chart_data(b, s, e):
    ws = b.wb.add_worksheet("Chart_Data")
    ws.write_row(0, 0, ["Date", "Daily ratio", "28-day baseline", "Spike threshold", "Spike day ratio"],
                 header_fmt(b))
    ws.write(0, 6, "Helper for the Spike_Analysis chart. #N/A is intentional: Excel charts skip #N/A, while "
                   "blank text would be drawn as zero.", b.f(italic=True, font_color=GREY))
    for x in range(s, e + 1):
        rr = x - 1
        ws.write_formula(rr, 0, f"=Daily_Summary!A{x}", b.f(num_format=DATE))
        ws.write_formula(rr, 1, f'=IF(Daily_Summary!J{x}="",NA(),Daily_Summary!J{x})', b.f(num_format=PCT))
        ws.write_formula(rr, 2, f'=IF(Daily_Summary!L{x}="",NA(),Daily_Summary!L{x})', b.f(num_format=PCT))
        ws.write_formula(rr, 3, f'=IF(Daily_Summary!N{x}="",NA(),Daily_Summary!N{x})', b.f(num_format=PCT))
        ws.write_formula(rr, 4, f'=IF(Daily_Summary!O{x},Daily_Summary!J{x},NA())', b.f(num_format=PCT))
    ws.set_column(0, 4, 13)
    ws.hide()


def spike_narratives(spikes, products, customers, countries, invoices):
    """Observed facts (computed) and hypotheses (labelled) for the three most significant spikes."""
    out = {}
    for rank in (1, 2, 3):
        sp = spikes[spikes.SpikeRank == rank].iloc[0]
        inv = invoices[invoices.SpikeRank == rank]
        prod = products[products.SpikeRank == rank]
        cust = customers[customers.SpikeRank == rank]
        ctry = countries[countries.SpikeRank == rank]
        lines = int(sp.CancellationLines)
        whole = inv[inv.IsWholeOrderCancellation == True]  # noqa: E712
        evening = inv[inv.Time >= "18:00"].Lines.sum()
        top_c = cust.iloc[0]
        dom = ctry.iloc[0]
        facts = [
            f"{lines} cancellation lines against {int(sp.SalesLines):,} sales lines: ratio "
            f"{sp.CancelToSalesLineRatio:.2%} vs a 28-day baseline of {sp.Baseline:.2%} (threshold "
            f"{sp.Threshold:.2%}, z = {sp.ZScore:.2f}); {sp.ExcessCancellationLinesVsBaseline:.0f} lines above "
            f"the baseline expectation.",
            f"{len(inv)} cancellation invoices covering {int(sp.DistinctProductsCancelled)} different products. "
            f"The most-cancelled product ({prod.iloc[0].Description.strip().title()}) accounts for only "
            f"{prod.iloc[0].ShareOfDayLines:.1%} of the day's lines.",
            f"Largest customer: {top_c.Customer} ({top_c.Country}) with {int(top_c.CancellationLines)} lines "
            f"({top_c.ShareOfDayLines:.1%}). {dom.Country} accounts for {dom.ShareOfDayCancellationLines:.1%} of "
            f"the day's cancellation lines and {dom.ShareOfDaySalesLines:.1%} of its sales lines.",
            f"{len(whole)} cancellation invoices reverse an entire earlier order ({whole.Lines.sum()} lines, "
            f"{whole.Lines.sum() / lines:.1%} of the day). Median time from the matched sale to the "
            f"cancellation: {sp.MedianLagDaysToCancellation:.1f} days.",
        ]
        if rank == 1:
            facts.append(f"{evening} of {lines} lines ({evening / lines:.0%}) were on cancellation invoices "
                         f"raised after 18:00, in a cluster of invoices between "
                         f"{inv[inv.Time >= '18:00'].Time.min()} and {inv[inv.Time >= '18:00'].Time.max()}.")
            hyp = ("Hypothesis (not verified): a broad operational or administrative event rather than a product "
                   "problem. Cancellations are spread thinly across many products and customers, most were "
                   "raised in one evening batch, and several reverse whole orders placed weeks earlier. This "
                   "pattern is consistent with a batch clean-up of unfulfilled or disputed orders. Confirm with "
                   "order-management or warehouse logs for that evening.")
        elif rank == 2:
            fam = prod[prod.StockCode.str.startswith("79323")]
            facts.append(f"Cherry-lights family (stock codes 79323*): {int(fam.CancellationLines.sum())} lines "
                         f"({fam.CancellationLines.sum() / lines:.1%} of the day) across {len(fam)} colour "
                         f"variants. Monthly sales lines for White and Pink Cherry Lights fell from 43 in April "
                         f"2010 to 1 in May 2010, while their cancellation lines rose to 119 in May.")
            hyp = ("Hypothesis (not verified): the cherry-lights range was withdrawn or became unavailable "
                   "(for example a supplier, stock or safety issue), and open orders for it were cancelled. "
                   "Sales of the family stop at the same time as its cancellations peak. A large same-day "
                   "whole-order cancellation by one customer adds to the spike. Confirm with product and "
                   "purchasing records for May 2010.")
        else:
            facts.append("Customer 12607 (USA) cancelled all 101 lines of order 570467 two days after placing "
                         "it; customer 14911 (EIRE) cancelled 43 lines of a 120-line order from 18 days earlier. "
                         "Together these two customers account for over 90% of the day's cancellation lines.")
            hyp = ("Hypothesis (not verified): customer-specific bulk cancellations, not a product or "
                   "company-wide issue. The day would not be a spike without the two large wholesale-style "
                   "orders being reversed. Possible reasons include order errors, export or shipping issues "
                   "for non-UK customers, or a change of mind on a large order. Confirm with customer-service "
                   "records.")
        out[rank] = (facts, hyp)
    return out


def sheet_spikes(b, s, e, n_spikes):
    ws = b.wb.add_worksheet("Spike_Analysis")
    ws.hide_gridlines(2)
    title(ws, b, "Spike analysis",
          "A spike day has a ratio above its 28-day baseline + 2 SD and at least 10 cancellation lines. "
          "Causes below are hypotheses for investigation, not proven explanations.")
    spikes = read("spike_days.csv", dtype={"TopProductCode": str, "TopCustomer": str})
    products = read("spike_top3_products.csv", dtype={"StockCode": str})
    customers = read("spike_top3_customers.csv", dtype={"Customer": str})
    countries = read("spike_top3_countries.csv")
    invoices = read("spike_top3_invoices.csv", dtype={"Invoice": str, "SourceInvoice": str, "Customer": str})

    chart = b.wb.add_chart({"type": "line"})
    for col, name, colour, dash, width in [(1, "Daily ratio", TEAL, None, 1.0),
                                           (2, "28-day baseline", GREY, None, 1.75),
                                           (3, "Spike threshold (baseline + 2 SD)", NAVY, "dash", 1.0)]:
        line = {"color": colour, "width": width}
        if dash:
            line["dash_type"] = dash
        chart.add_series({"name": name, "categories": ["Chart_Data", s - 1, 0, e - 1, 0],
                          "values": ["Chart_Data", s - 1, col, e - 1, col], "line": line})
    chart.add_series({"name": "Flagged spike day", "categories": ["Chart_Data", s - 1, 0, e - 1, 0],
                      "values": ["Chart_Data", s - 1, 4, e - 1, 4], "line": {"none": True},
                      "marker": {"type": "circle", "size": 6, "fill": {"color": AMBER},
                                 "border": {"color": AMBER}}})
    chart.set_title({"name": "Daily Cancellation-to-Sales Line Ratio vs rolling 28-day baseline",
                     "name_font": {"name": FONT, "size": 11, "bold": True, "color": NAVY}, "overlay": False})
    chart.set_x_axis({"date_axis": True, "num_format": "mmm yyyy", "major_unit": 3, "major_unit_type": "months",
                      "num_font": {"name": FONT, "size": 8, "color": GREY}, "line": {"color": "#BFC5CC"}})
    chart.set_y_axis({"num_format": "0%", "num_font": {"name": FONT, "size": 8, "color": GREY},
                      "major_gridlines": {"visible": True, "line": {"color": "#EEF0F2"}}, "line": {"none": True},
                      "max": 0.2})
    chart.set_legend({"position": "top", "font": {"name": FONT, "size": 8}})
    chart.show_na_as_empty_cell()
    chart.set_size({"width": 1180, "height": 330})
    chart.set_chartarea({"border": {"none": True}})
    ws.insert_chart(2, 0, chart, {"x_offset": 4, "y_offset": 6})
    ws.write(20, 0, "Gaps in the lines are days without trading (no ratio) or without a valid baseline "
                    "(start of the data and after the Christmas closures).", b.f(italic=True, font_color=GREY))

    # ranked spike table -----------------------------------------------------
    r0 = 22
    ws.write(r0 - 1, 0, "All flagged spike days, ranked by excess cancellation lines vs baseline",
             b.f(bold=True, font_color=NAVY, font_size=11))
    headers = ["Rank", "Date", "Day", "Ratio", "28-day baseline", "Threshold", "Z score", "Cancellation lines",
               "Sales lines", "Excess vs baseline", "Cancellation value (GBP)", "Top contributing product",
               "Top product lines", "Top product share", "Top customer", "Top customer share",
               "Dominant country", "Dominant country share", "Whole-order cancellation invoices",
               "Median days from sale to cancellation"]
    first, last = table(ws, b, "SpikeDays", r0, 0, headers, len(spikes),
                        SPIKE_WIDTHS)
    D = lambda col, x: (f"=INDEX(Daily_Summary!${col}${s}:${col}${e},"
                        f"MATCH($B{x},Daily_Summary!$A${s}:$A${e},0))")
    for i, sp in spikes.iterrows():
        rr = first + i
        x = rr + 1
        ws.write_formula(rr, 0, D("S", x), b.f(num_format="0", bold=True), int(sp.SpikeRank))
        ws.write_datetime(rr, 1, as_date(sp.Date), b.f(num_format=DATE, font_color=INPUT_BLUE))
        ws.write_formula(rr, 2, f'=TEXT(B{x},"dddd")', b.f(), sp.DayOfWeek)
        for col, src, fmt, v in [(3, "J", PCT, sp.CancelToSalesLineRatio), (4, "L", PCT, sp.Baseline),
                                 (5, "N", PCT, sp.Threshold), (6, "P", DEC2, sp.ZScore),
                                 (7, "F", INT, sp.CancellationLines), (8, "C", INT, sp.SalesLines),
                                 (9, "R", DEC1, sp.ExcessCancellationLinesVsBaseline),
                                 (10, "I", GBP, sp.CancellationValue)]:
            ws.write_formula(rr, col, D(src, x), b.f(num_format=fmt), float(v))
        ws.write(rr, 11, f"{sp.TopProduct.strip()} ({sp.TopProductCode})", b.f(font_color=INPUT_BLUE))
        ws.write_number(rr, 12, sp.TopProductCancellationLines, b.f(num_format=INT, font_color=INPUT_BLUE))
        ws.write_formula(rr, 13, f"=M{x}/H{x}", b.f(num_format=PCT1), float(sp.TopProductShareOfDay))
        ws.write(rr, 14, str(sp.TopCustomer), b.f(font_color=INPUT_BLUE))
        ws.write_number(rr, 15, sp.TopCustomerShareOfDay, b.f(num_format=PCT1, font_color=INPUT_BLUE))
        ws.write(rr, 16, sp.DominantCountry, b.f(font_color=INPUT_BLUE))
        ws.write_number(rr, 17, sp.DominantCountryShareOfDay, b.f(num_format=PCT1, font_color=INPUT_BLUE))
        ws.write_number(rr, 18, sp.WholeOrderCancellationInvoices, b.f(num_format=INT, font_color=INPUT_BLUE))
        ws.write_number(rr, 19, sp.MedianLagDaysToCancellation, b.f(num_format=DEC1, font_color=INPUT_BLUE))
    ws.conditional_format(first, 0, first + 2, len(headers) - 1,
                          {"type": "no_errors", "format": b.wb.add_format({"bg_color": SPIKE_FILL})})
    ws.write(last + 1, 0, f"Check: spike days in Daily_Summary minus rows in this table (must be 0)",
             b.f(italic=True, font_color=GREY))
    ws.write_formula(last + 1, 7, f"=COUNTIF(Daily_Summary!$O${s}:$O${e},TRUE)-ROWS(A{first + 1}:A{last + 1})",
                     b.f(bold=True), 0)
    ws.write(last + 2, 0, "Daily figures are looked up from Daily_Summary. Product, customer and country "
                          "attribution comes from the transaction-level pipeline (src/build_summaries.py).",
             b.f(italic=True, font_color=GREY))

    # top-3 investigations -----------------------------------------------------
    narratives = spike_narratives(spikes, products, customers, countries, invoices)
    r = last + 5
    wrap = b.f(text_wrap=True)
    for rank in (1, 2, 3):
        sp = spikes[spikes.SpikeRank == rank].iloc[0]
        facts, hyp = narratives[rank]
        ws.merge_range(r, 0, r, 13, f"Spike #{rank}: {as_date(sp.Date):%A %d %B %Y}",
                       b.f(bold=True, font_color="#FFFFFF", bg_color=NAVY, font_size=11))
        r += 1
        ws.write(r, 0, "Observed", b.f(bold=True, font_color=NAVY))
        r += 1
        for fct in facts:
            ws.merge_range(r, 0, r, 13, "•  " + fct, wrap)
            ws.set_row(r, 28)
            r += 1
        ws.merge_range(r, 0, r, 13, hyp, b.f(text_wrap=True, italic=True, bg_color=SPIKE_FILL,
                                            font_color="#7A3E0C"))
        ws.set_row(r, 44)
        r += 2

        def block(df, cols, heads, fmts, label, top, wants):
            """Small table; each field spans as many sheet columns as it needs to reach its width."""
            nonlocal r
            spans, c0 = [], 0
            for w in wants:
                c1, acc = c0, SPIKE_WIDTHS[c0]
                while acc < w:
                    c1 += 1
                    acc += SPIKE_WIDTHS[c1]
                spans.append((c0, c1))
                c0 = c1 + 1

            def put(rr, span, value, fmt):
                if span[0] == span[1]:
                    ws.write(rr, span[0], value, fmt)
                else:
                    ws.merge_range(rr, span[0], rr, span[1], value, fmt)

            ws.write(r, 0, label, b.f(bold=True, font_color=NAVY))
            r += 1
            for span, h in zip(spans, heads):
                put(r, span, h, header_fmt(b))
            ws.set_row(r, 28)
            r += 1
            for _, row in df.head(top).iterrows():
                for span, c, fmt in zip(spans, cols, fmts):
                    v = row[c]
                    if isinstance(v, (bool,)) or str(v) in ("True", "False"):
                        put(r, span, "Yes" if str(v) == "True" else "No", b.f(font_color=INPUT_BLUE))
                    elif isinstance(v, str):
                        put(r, span, v.strip(), b.f(font_color=INPUT_BLUE))
                    elif pd.isna(v):
                        put(r, span, "", b.f())
                    else:
                        put(r, span, float(v), b.f(num_format=fmt, font_color=INPUT_BLUE))
                r += 1
            r += 1

        block(products[products.SpikeRank == rank],
              ["StockCode", "Description", "CancellationLines", "ShareOfDayLines", "CancellationUnits",
               "CancellationValue", "Customers"],
              ["Stock code", "Product", "Cancellation lines", "Share of day", "Units", "Value (GBP)", "Customers"],
              ["@", "@", INT, PCT1, INT, GBP, INT], "Top products (by cancellation lines)", 10,
              [7, 40, 10, 9, 9, 10, 8])
        block(customers[customers.SpikeRank == rank],
              ["Customer", "Country", "CancellationLines", "ShareOfDayLines", "CancellationInvoices",
               "CancellationValue", "DistinctProducts"],
              ["Customer", "Country", "Cancellation lines", "Share of day", "Invoices", "Value (GBP)", "Products"],
              ["@", "@", INT, PCT1, INT, GBP, INT], "Top customers", 8, [7, 20, 10, 9, 9, 10, 8])
        block(countries[countries.SpikeRank == rank],
              ["Country", "CancellationLines", "ShareOfDayCancellationLines", "SalesLinesOnDay",
               "ShareOfDaySalesLines", "CancellationValue", "Customers"],
              ["Country", "Cancellation lines", "Share of day's cancellations", "Sales lines that day",
               "Share of day's sales", "Value (GBP)", "Customers"],
              ["@", INT, PCT1, INT, PCT1, GBP, INT], "Countries", 10, [18, 10, 9, 10, 10, 10, 8])
        block(invoices[invoices.SpikeRank == rank],
              ["Invoice", "Customer", "Country", "Time", "Lines", "Value", "SourceInvoice",
               "ShareOfSourceOrderCancelled", "IsWholeOrderCancellation", "MedianLagDays"],
              ["Cancellation invoice", "Customer", "Country", "Time", "Lines", "Value (GBP)", "Matched sale invoice",
               "Share of that order cancelled", "Whole order?", "Median days since sale"],
              ["@", "@", "@", "@", INT, GBP, "@", PCT1, "@", DEC1], "Largest cancellation invoices", 8,
              [12, 10, 16, 8, 8, 10, 11, 12, 9, 10])
        r += 1
    ws.write(r, 0, "Order matching: each cancelled line is matched to the latest earlier sale of the same product "
                   "to the same customer (lines without a Customer ID cannot be matched).",
             b.f(italic=True, font_color=GREY))
    ws.freeze_panes(1, 0)


def sheet_products(b):
    ws = b.wb.add_worksheet("Product_Summary")
    p = read("product_summary.csv", dtype={"StockCode": str, "Description": str})
    p = p.sort_values(["EligibleForRanking", "ExcessRank", "ExcessCancellationLines", "StockCode"],
                      ascending=[False, True, False, True], kind="mergesort").reset_index(drop=True)
    for c in ["SalesInvoices", "SalesUnits", "SalesValue", "CancellationInvoices", "CancellationUnits",
              "CancellationValue"]:
        p[c] = p[c].fillna(0)
    title(ws, b, "Product summary",
          "Expected cancellation lines = product sales lines × overall ratio (README). Excess = actual − expected. "
          "Ranking only for products with at least MinProductSalesLines sales lines; ties broken by cancellation "
          "lines, then stock code.")
    r0 = 20
    headers = ["Stock code", "Product", "Sales lines", "Cancellation lines", "Sales invoices", "Sales units",
               "Sales value (GBP)", "Cancellation invoices", "Cancellation units", "Cancellation value (GBP)",
               "Cancellation-to-Sales Line Ratio", "Share of all cancellation lines", "Expected cancellation lines",
               "Excess cancellation lines", "Eligible for ranking", "Excess rank"]
    first, last = table(ws, b, "Products", r0, 0, headers, len(p),
                        [10, 36, 9, 11, 9, 9, 13, 11, 11, 13, 12, 12, 11, 11, 10, 8])
    s, e = first + 1, last + 1
    inp = lambda fmt: b.f(num_format=fmt, font_color=INPUT_BLUE)
    for i, row in p.iterrows():
        rr = first + i
        x = rr + 1
        ws.write_string(rr, 0, row.StockCode, b.f(font_color=INPUT_BLUE))
        ws.write_string(rr, 1, (row.Description or "").strip(), b.f(font_color=INPUT_BLUE))
        for col, c, fmt in [(2, "SalesLines", INT), (3, "CancellationLines", INT), (4, "SalesInvoices", INT),
                            (5, "SalesUnits", INT), (6, "SalesValue", GBP), (7, "CancellationInvoices", INT),
                            (8, "CancellationUnits", INT), (9, "CancellationValue", GBP)]:
            ws.write_number(rr, col, float(row[c]), inp(fmt))
        ws.write_formula(rr, 10, f'=IF(C{x}>0,D{x}/C{x},"")', b.f(num_format=PCT), val(row.CancelToSalesLineRatio))
        ws.write_formula(rr, 11, f"=D{x}/TotalCancellationLines", b.f(num_format="0.000%"),
                         float(row.CancellationShare))
        ws.write_formula(rr, 12, f"=C{x}*OverallRatio", b.f(num_format=DEC1), float(row.ExpectedCancellationLines))
        ws.write_formula(rr, 13, f"=D{x}-M{x}", b.f(num_format=DEC1), float(row.ExcessCancellationLines))
        ws.write_formula(rr, 14, f"=C{x}>=MinProductSalesLines", b.f(align="center"),
                         val(bool(row.EligibleForRanking)))
        O, N, Dc, A = (f"$O${s}:$O${e}", f"$N${s}:$N${e}", f"$D${s}:$D${e}", f"$A${s}:$A${e}")
        rank = (f'=IF(O{x},1+SUMPRODUCT(({O}=TRUE)*({N}>N{x}))'
                f'+SUMPRODUCT(({O}=TRUE)*({N}=N{x})*({Dc}>D{x}))'
                f'+SUMPRODUCT(({O}=TRUE)*({N}=N{x})*({Dc}=D{x})*({A}<A{x})),"")')
        ws.write_formula(rr, 15, rank, b.f(num_format="0", bold=True), val(row.ExcessRank))
    ws.conditional_format(f"A{s}:P{e}", {"type": "formula", "criteria": f"=AND($O{s},$P{s}<=10)",
                                          "format": b.wb.add_format({"bg_color": TOP_FILL, "bold": True})})
    ws.write(last + 1, 0, "Check: total cancellation lines in this table − README total (must be 0)",
             b.f(italic=True, font_color=GREY))
    ws.write_formula(last + 1, 3, f"=SUM(D{s}:D{e})-TotalCancellationLines", b.f(bold=True), 0)

    chart = b.wb.add_chart({"type": "bar"})
    chart.add_series({"name": "Excess cancellation lines",
                      "categories": ["Product_Summary", first, 1, first + 9, 1],
                      "values": ["Product_Summary", first, 13, first + 9, 13],
                      "fill": {"color": TEAL}, "border": {"none": True}, "gap": 60,
                      "data_labels": {"value": True, "num_format": "0", "font": {"name": FONT, "size": 8}}})
    chart.set_title({"name": "Top 10 products by excess cancellation lines",
                     "name_font": {"name": FONT, "size": 11, "bold": True, "color": NAVY}, "overlay": False})
    chart.set_y_axis({"reverse": True, "num_font": {"name": FONT, "size": 8, "color": NAVY},
                      "line": {"color": "#BFC5CC"}})
    chart.set_x_axis({"visible": False, "major_gridlines": {"visible": False}})
    chart.set_legend({"none": True})
    chart.set_size({"width": 820, "height": 330})
    chart.set_chartarea({"border": {"none": True}})
    ws.insert_chart(2, 0, chart, {"x_offset": 4, "y_offset": 4})
    ws.write(19, 0, "The chart reads the first ten rows of the table (sorted by excess rank when built).",
             b.f(italic=True, font_color=GREY))
    ws.freeze_panes(r0 + 1, 2)


def sheet_customers(b):
    ws = b.wb.add_worksheet("Customer_Summary")
    c = read("customer_summary.csv").sort_values(["ExcessCancellationLines", "CustomerID"],
                                                 ascending=[False, True]).reset_index(drop=True)
    for col in ["SalesInvoices", "CancellationInvoices", "SalesValue", "CancellationValue"]:
        c[col] = c[col].fillna(0)
    title(ws, b, "Customer summary (identified customers)",
          "Rows without a Customer ID cannot be attributed and are excluded here; see the check below the table. "
          "Expected = sales lines × overall ratio.")
    r0 = 3
    headers = ["Customer ID", "Main country", "Sales lines", "Cancellation lines", "Sales invoices",
               "Sales value (GBP)", "Cancellation invoices", "Cancellation value (GBP)",
               "Cancellation-to-Sales Line Ratio", "Share of all cancellation lines", "Expected cancellation lines",
               "Excess cancellation lines", "First purchase", "Last activity"]
    first, last = table(ws, b, "Customers", r0, 0, headers, len(c),
                        [11, 18, 9, 11, 9, 13, 11, 13, 12, 12, 11, 11, 12, 12])
    s, e = first + 1, last + 1
    inp = lambda fmt: b.f(num_format=fmt, font_color=INPUT_BLUE)
    for i, row in c.iterrows():
        rr = first + i
        x = rr + 1
        ws.write_number(rr, 0, int(row.CustomerID), inp("0"))
        ws.write(rr, 1, row.Country, b.f(font_color=INPUT_BLUE))
        for col, k, fmt in [(2, "SalesLines", INT), (3, "CancellationLines", INT), (4, "SalesInvoices", INT),
                            (5, "SalesValue", GBP), (6, "CancellationInvoices", INT), (7, "CancellationValue", GBP)]:
            ws.write_number(rr, col, float(row[k]), inp(fmt))
        ws.write_formula(rr, 8, f'=IF(C{x}>0,D{x}/C{x},"")', b.f(num_format=PCT), val(row.CancelToSalesLineRatio))
        ws.write_formula(rr, 9, f"=D{x}/TotalCancellationLines", b.f(num_format="0.000%"),
                         float(row.CancellationShare))
        ws.write_formula(rr, 10, f"=C{x}*OverallRatio", b.f(num_format=DEC1), float(row.ExpectedCancellationLines))
        ws.write_formula(rr, 11, f"=D{x}-K{x}", b.f(num_format=DEC1), float(row.ExcessCancellationLines))
        for col, k in [(12, "FirstPurchase"), (13, "LastActivity")]:
            if pd.notna(row[k]):
                ws.write_datetime(rr, col, as_date(row[k]), inp(DATE))
    ws.conditional_format(f"L{s}:L{e}", {"type": "data_bar", "bar_color": "#F2C9A0", "bar_solid": True,
                                          "min_type": "num", "min_value": 0})
    ws.write(last + 1, 0, "Cancellation lines without a Customer ID (total − identified)",
             b.f(italic=True, font_color=GREY))
    ws.write_formula(last + 1, 3, f"=TotalCancellationLines-SUM(D{s}:D{e})", b.f(bold=True, num_format=INT), 332)
    ws.write(last + 2, 0, "Top 10 customers' share of identified cancellation lines",
             b.f(italic=True, font_color=GREY))
    ws.write_formula(last + 2, 3, f"=SUMPRODUCT(LARGE(D{s}:D{e},{{1,2,3,4,5,6,7,8,9,10}}))/SUM(D{s}:D{e})",
                     b.f(bold=True, num_format=PCT1))
    ws.freeze_panes(r0 + 1, 1)


def sheet_countries(b):
    ws = b.wb.add_worksheet("Country_Summary")
    c = read("country_summary.csv").sort_values(["CancellationLines", "Country"],
                                                ascending=[False, True]).reset_index(drop=True)
    title(ws, b, "Country summary",
          "Representation index = share of cancellation lines / share of sales lines (above 1 = more cancellation "
          "activity than the country's sales volume would suggest). Small countries are volatile.")
    r0 = 3
    headers = ["Country", "Sales lines", "Cancellation lines", "Sales invoices", "Sales value (GBP)",
               "Cancellation invoices", "Cancellation value (GBP)", "Cancellation-to-Sales Line Ratio",
               "Share of all cancellation lines", "Share of all sales lines", "Representation index",
               "Expected cancellation lines", "Excess cancellation lines", "Identified customers"]
    first, last = table(ws, b, "Countries", r0, 0, headers, len(c),
                        [22, 10, 11, 9, 14, 11, 13, 12, 12, 12, 12, 11, 11, 11])
    s, e = first + 1, last + 1
    inp = lambda fmt: b.f(num_format=fmt, font_color=INPUT_BLUE)
    for i, row in c.iterrows():
        rr = first + i
        x = rr + 1
        ws.write(rr, 0, row.Country, b.f(font_color=INPUT_BLUE))
        for col, k, fmt in [(1, "SalesLines", INT), (2, "CancellationLines", INT), (3, "SalesInvoices", INT),
                            (4, "SalesValue", GBP), (5, "CancellationInvoices", INT), (6, "CancellationValue", GBP),
                            (13, "IdentifiedCustomers", INT)]:
            ws.write_number(rr, col, float(0 if pd.isna(row[k]) else row[k]), inp(fmt))
        ws.write_formula(rr, 7, f'=IF(B{x}>0,C{x}/B{x},"")', b.f(num_format=PCT), val(row.CancelToSalesLineRatio))
        ws.write_formula(rr, 8, f"=C{x}/TotalCancellationLines", b.f(num_format=PCT), float(row.CancellationShare))
        ws.write_formula(rr, 9, f"=B{x}/TotalSalesLines", b.f(num_format=PCT), float(row.SalesLineShare))
        ws.write_formula(rr, 10, f'=IF(J{x}>0,I{x}/J{x},"")', b.f(num_format=DEC2), val(row.RepresentationIndex))
        ws.write_formula(rr, 11, f"=B{x}*OverallRatio", b.f(num_format=DEC1), float(row.ExpectedCancellationLines))
        ws.write_formula(rr, 12, f"=C{x}-L{x}", b.f(num_format=DEC1), float(row.ExcessCancellationLines))
    ws.conditional_format(f"K{s}:K{e}", {"type": "cell", "criteria": ">=", "value": 1.5,
                                          "format": b.wb.add_format({"bg_color": SPIKE_FILL, "bold": True})})
    ws.write(last + 1, 0, "Check: cancellation lines − README total (must be 0)", b.f(italic=True, font_color=GREY))
    ws.write_formula(last + 1, 2, f"=SUM(C{s}:C{e})-TotalCancellationLines", b.f(bold=True), 0)
    ws.freeze_panes(r0 + 1, 1)


GLOSSARY = [
    ("Sales line", "One invoice × product row on a normal (non-'C') invoice with positive quantity and price.",
     "Count of rows with class 'Merchandise sale'", "Sales Lines",
     "Lines, not orders or units."),
    ("Cancellation line", "One invoice × product row on an invoice whose number starts with 'C', negative "
                          "quantity, positive price, merchandise product.",
     "Count of rows with class 'Merchandise cancellation'", "Cancellation Lines",
     "Proxy for return-related activity; not a verified physical return."),
    ("Unique sales / cancellation invoices", "Distinct invoice numbers among sales / cancellation lines.",
     "DISTINCTCOUNT(Invoice)", "Unique Sales Invoices / Unique Cancellation Invoices", ""),
    ("Cancellation value (GBP)", "Value of cancelled merchandise.", "Σ |quantity| × unit price",
     "Cancellation Value", "Two extreme pairs (74,215 and 80,995 units, sold and cancelled the same day) add "
                           "about £246k; use lines for spike detection."),
    ("Cancellation units", "Units on cancellation lines.", "Σ |quantity|", "Cancellation Units", ""),
    ("Cancellation-to-Sales Line Ratio", "Cancellation activity relative to sales activity in the same period.",
     "Cancellation lines / sales lines; blank when there are no sales lines",
     "Cancellation-to-Sales Line Ratio", "Not a return rate: cancellations are not linked one-to-one to the "
                                         "period's sales."),
    ("Baseline observations", "Valid daily ratios in the 28 calendar days before the day.",
     "COUNT of ratios in days d−28 … d−1", "(Daily Spikes table)", "Non-trading days do not count."),
    ("28-day baseline", "Recent normal level of the daily ratio.",
     "Mean of valid ratios in days d−28 … d−1, only if at least 20 observations", "28-Day Baseline",
     "Current day excluded, so a spike does not raise its own baseline."),
    ("Baseline SD", "Day-to-day variability in the window.", "Sample standard deviation (n − 1) of the same ratios",
     "(Daily Spikes table)", ""),
    ("Spike threshold", "Level above which a day is unusual.", "Baseline + 2 × baseline SD", "Spike Threshold", ""),
    ("Spike day", "A day with unusually high cancellation activity.",
     "Ratio > threshold AND cancellation lines ≥ 10 AND baseline available", "Flagged Spike Days",
     "No spike can be flagged in the first weeks of the data or just after the Christmas closures."),
    ("Z score", "Size of the deviation in standard deviations.", "(ratio − baseline) / baseline SD",
     "(Daily Spikes table)", ""),
    ("Excess cancellation lines vs baseline", "Cancellation lines above what the baseline ratio would predict "
                                              "for that day's sales volume.",
     "Cancellation lines − baseline × sales lines", "Spike Excess Lines", "Used to rank spike days."),
    ("Spike rank", "Order of spike days by excess cancellation lines vs baseline (1 = largest).",
     "Rank of excess among spike days", "Spike Rank", ""),
    ("Overall ratio (benchmark)", "Company-wide ratio over the whole period.", "Total cancellation lines / total "
                                                                               "sales lines = 1.77%",
     "Benchmark Ratio", ""),
    ("Expected cancellation lines (product, customer, country)", "Cancellation lines expected if the item "
                                                                 "behaved like the company average.",
     "Sales lines × overall ratio", "Expected Cancellation Lines", ""),
    ("Excess cancellation lines", "Cancellation lines above the expectation.", "Actual − expected",
     "Excess Cancellation Lines", "Combines volume and rate, so it favours large products with high ratios."),
    ("Share of all cancellation lines", "Contribution to total cancellation activity.",
     "Item cancellation lines / total cancellation lines", "Cancellation Share", ""),
    ("Eligible for ranking", "Enough sales volume for a stable ratio.", "Sales lines ≥ 100", "(Products table)", ""),
    ("Excess rank", "Product ranking by excess cancellation lines.", "Rank of excess among eligible products; ties "
                                                                     "by cancellation lines, then stock code",
     "Excess Rank (Products)", ""),
    ("Representation index", "Whether a country's cancellation share is out of line with its sales share.",
     "Share of cancellation lines / share of sales lines", "Representation Index", "Above 1 = over-represented."),
    ("Whole-order cancellation", "A cancellation invoice that reverses every product of the matched earlier "
                                 "order.", "Matched to the latest earlier sale of the same product to the same "
                                           "customer", "(Python / SQL only)", "Needs a Customer ID."),
    ("Exact duplicate line", "A row identical to an earlier row in all eight source columns.",
     "Flagged, kept", "(Python / SQL only)", "Kept: removing them does not change the spikes or top 10."),
]


def sheet_glossary(b):
    ws = b.wb.add_worksheet("Metrics_Glossary")
    ws.hide_gridlines(2)
    title(ws, b, "Metrics glossary", "Every metric used in the workbook, SQL scripts and Power BI report.")
    first, last = table(ws, b, "Glossary", 3, 0, ["Metric", "Definition", "Calculation", "Power BI measure",
                                                  "Caveat"], len(GLOSSARY), [30, 50, 44, 28, 46])
    wrap = b.f(text_wrap=True)
    for i, row in enumerate(GLOSSARY):
        ws.write(first + i, 0, row[0], b.f(bold=True, text_wrap=True, font_color=NAVY))
        for j in range(1, 5):
            ws.write(first + i, j, row[j], wrap)
    ws.freeze_panes(4, 1)


def main():
    EXCEL_OUT.parent.mkdir(parents=True, exist_ok=True)
    daily = read("daily_summary.csv")
    n_products = len(read("product_summary.csv", usecols=["StockCode"]))
    b = Book(EXCEL_OUT)
    # sheets in display order; formulas may reference sheets created later
    sheet_readme(b, len(daily), n_products)
    sheet_data_quality(b)
    s, e = sheet_daily(b, daily)
    sheet_spikes(b, s, e, int(daily.IsSpike.sum()))
    sheet_products(b)
    sheet_customers(b)
    sheet_countries(b)
    sheet_glossary(b)
    sheet_chart_data(b, s, e)
    b.wb.close()
    log(f"wrote {EXCEL_OUT}")


if __name__ == "__main__":
    main()
