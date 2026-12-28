"""Classify every raw transaction line and record why lines are excluded.

Input : online_retail_II.xlsx (both sheets, via common.load_raw)
Output: data/processed/transactions_classified.parquet  (all 1,067,371 rows, with flags)
        data/processed/data_quality_stages.csv           (record counts at every stage)
        data/processed/data_quality_checks.csv           (individual data-quality checks)

No row is deleted. Each row receives exactly one LineClass and, when it is not
a merchandise sale or cancellation, a ClassReason explaining why. Rules are
evaluated in the order listed in RULES_DOC below; the first matching rule wins.
The same rules are implemented in sql/02_data_cleaning.sql.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from common import (CLASS_CANCEL, CLASS_EXCLUDED, CLASS_NONMERCH, CLASS_SALE,
                    CLASSIFIED, PROCESSED_DIR, SHEETS, SOURCE_COLUMNS, load_raw, log)

# Non-merchandise stock codes, identified by profiling every code that does not
# follow the 5-digit (+ optional letters) product pattern, plus the 5-digit codes
# whose descriptions show they are services.
NON_MERCH_CODES = {
    "POST": "Postage and carriage",
    "DOT": "Postage and carriage",
    "C2": "Postage and carriage",
    "C3": "Postage and carriage",
    "23444": "Postage and carriage",       # 'Next Day Carriage' (5-digit code, but a delivery charge)
    "M": "Manual adjustment",             # also 'm' (codes are upper-cased first)
    "ADJUST": "Manual adjustment",
    "ADJUST2": "Manual adjustment",
    "D": "Discount",
    "S": "Samples",
    "BANK CHARGES": "Bank charges",
    "AMAZONFEE": "Marketplace fee",
    "CRUK": "Charity commission",
    "B": "Bad debt adjustment",
    "23702": "Service (image licence)",    # 'High Resolution Image'
    "GIFT": "Gift voucher",
}
GIFT_VOUCHER_CODE_PATTERN = r"^GIFT_\d{4}_\d+$"   # applied to the upper-cased code
GIFT_VOUCHER_DESC_PATTERN = r"(?i)gift voucher"
TEST_CODE_PATTERN = r"^TEST\d+$"
VALID_INVOICE_PATTERN = r"^[CA]?\d{6}$"
STANDARD_CODE_PATTERN = r"^\d{5}[A-Za-z]{0,2}$"
EXTREME_QTY = 10_000   # |Quantity| at or above this is flagged for review (not excluded)

REASON_OVERLAP = "Sheet overlap: duplicate of 2009-2010 sheet (1-9 Dec 2010)"
REASON_BAD_INVOICE = "Invalid invoice number format"
REASON_BAD_DATE = "Invalid or missing invoice date"
REASON_TEST = "Test product"
REASON_C_NONNEG_QTY = "Cancellation invoice with non-negative quantity"
REASON_C_NONPOS_PRICE = "Cancellation invoice with zero or negative price"
REASON_NEG_QTY = "Negative quantity outside a cancellation invoice (stock adjustment)"
REASON_ZERO_QTY = "Zero quantity"
REASON_ZERO_PRICE = "Zero price (stock adjustment or free item)"
REASON_NEG_PRICE = "Negative price"
REASON_MISSING_DESC = "Missing description"

RULES_DOC = [
    ("1", REASON_OVERLAP, CLASS_EXCLUDED),
    ("2", REASON_BAD_INVOICE, CLASS_EXCLUDED),
    ("3", REASON_BAD_DATE, CLASS_EXCLUDED),
    ("4", REASON_TEST, CLASS_EXCLUDED),
    ("5", "Invoice prefixed 'A' (bad debt adjustment)", CLASS_NONMERCH),
    ("6", "Non-merchandise stock code or gift voucher", CLASS_NONMERCH),
    ("7a", REASON_C_NONNEG_QTY, CLASS_EXCLUDED),
    ("7b", REASON_C_NONPOS_PRICE, CLASS_EXCLUDED),
    ("7c", "Cancellation invoice, negative quantity, positive price", CLASS_CANCEL),
    ("8a", REASON_NEG_QTY, CLASS_EXCLUDED),
    ("8b", REASON_ZERO_QTY, CLASS_EXCLUDED),
    ("8c", REASON_ZERO_PRICE, CLASS_EXCLUDED),
    ("8d", REASON_NEG_PRICE, CLASS_EXCLUDED),
    ("8e", REASON_MISSING_DESC, CLASS_EXCLUDED),
    ("8f", "Positive quantity, positive price, valid product", CLASS_SALE),
]


def overlap_mask(df: pd.DataFrame) -> tuple[pd.Series, dict]:
    """Rows of the 2010-2011 sheet that repeat the end of the 2009-2010 sheet.

    The overlap window is derived from the data, and the two copies are proven
    identical (as multisets of all eight source columns) before anything is
    flagged. If they were not identical the script stops rather than guessing.
    """
    cols = SOURCE_COLUMNS
    s1 = df["SourceSheet"] == SHEETS[0]
    s2 = df["SourceSheet"] == SHEETS[1]
    win_start = df.loc[s2, "InvoiceDate"].min()
    win_end = df.loc[s1, "InvoiceDate"].max()
    in_win = df["InvoiceDate"].between(win_start, win_end)
    a = df.loc[s1 & in_win, cols]
    b = df.loc[s2 & in_win, cols]
    ha = pd.util.hash_pandas_object(a, index=False).sort_values().to_numpy()
    hb = pd.util.hash_pandas_object(b, index=False).sort_values().to_numpy()
    identical = len(ha) == len(hb) and bool(np.array_equal(ha, hb))
    if not identical:
        raise RuntimeError("Sheets overlap but the overlapping rows differ; review manually.")
    info = {"window_start": win_start, "window_end": win_end,
            "rows_sheet1": len(a), "rows_sheet2": len(b), "identical": identical}
    return (s2 & in_win), info


def classify(df: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    df = df.copy()
    is_overlap, overlap_info = overlap_mask(df)

    inv = df["Invoice"].fillna("")
    # Stock codes that differ only by letter case (85034A / 85034a) are the same
    # product (same or near-identical description), so
    # codes are upper-cased before classification. The original is kept in
    # StockCodeRaw. Upper-casing also keeps Power BI keys valid, because the
    # VertiPaq engine compares text case-insensitively.
    code = df["StockCode"].fillna("").str.upper()
    desc = df["Description"]
    qty = df["Quantity"]
    price = df["Price"]

    is_c = inv.str.startswith("C")
    is_a = inv.str.startswith("A")
    valid_inv = inv.str.match(VALID_INVOICE_PATTERN)
    valid_date = df["InvoiceDate"].notna()
    is_test = code.str.match(TEST_CODE_PATTERN)
    is_voucher = code.str.match(GIFT_VOUCHER_CODE_PATTERN) | desc.str.contains(
        GIFT_VOUCHER_DESC_PATTERN, na=False)
    nonmerch_type = code.map(NON_MERCH_CODES)
    nonmerch_type = nonmerch_type.where(~is_voucher, "Gift voucher")
    nonmerch_type = nonmerch_type.where(~is_a, "Bad debt adjustment")
    is_nonmerch = nonmerch_type.notna()

    conditions = [
        (is_overlap, CLASS_EXCLUDED, REASON_OVERLAP),
        (~valid_inv, CLASS_EXCLUDED, REASON_BAD_INVOICE),
        (~valid_date, CLASS_EXCLUDED, REASON_BAD_DATE),
        (is_test, CLASS_EXCLUDED, REASON_TEST),
        (is_nonmerch, CLASS_NONMERCH, None),           # reason = NonMerchType
        (is_c & (qty >= 0), CLASS_EXCLUDED, REASON_C_NONNEG_QTY),
        (is_c & (price <= 0), CLASS_EXCLUDED, REASON_C_NONPOS_PRICE),
        (is_c, CLASS_CANCEL, ""),
        (qty < 0, CLASS_EXCLUDED, REASON_NEG_QTY),
        (qty == 0, CLASS_EXCLUDED, REASON_ZERO_QTY),
        (price == 0, CLASS_EXCLUDED, REASON_ZERO_PRICE),
        (price < 0, CLASS_EXCLUDED, REASON_NEG_PRICE),
        (desc.isna() | (desc.str.strip() == ""), CLASS_EXCLUDED, REASON_MISSING_DESC),
    ]
    line_class = pd.Series(CLASS_SALE, index=df.index, dtype="object")
    reason = pd.Series("", index=df.index, dtype="object")
    decided = pd.Series(False, index=df.index)
    for cond, cls, why in conditions:
        hit = cond.fillna(False).astype(bool) & ~decided
        line_class[hit] = cls
        reason[hit] = nonmerch_type[hit] if why is None else why
        decided |= hit

    df["LineClass"] = line_class
    df["ClassReason"] = reason
    df["NonMerchType"] = nonmerch_type.where(line_class == CLASS_NONMERCH)

    # Informational flags (they do not change the class)
    df["IsCancellationInvoice"] = is_c
    df["IsMissingCustomerID"] = df["CustomerID"].isna()
    df["IsMissingDescription"] = desc.isna()
    df["IsStandardStockCode"] = code.str.match(STANDARD_CODE_PATTERN)
    df["IsExtremeQuantity"] = qty.abs() >= EXTREME_QTY
    # exact repeat of an earlier line (all 8 columns), ignoring the overlap copy;
    # kept in the analysis (evidence in docs/methodology.md, section 2)
    dup = pd.Series(False, index=df.index)
    dup[~is_overlap] = df.loc[~is_overlap].duplicated(SOURCE_COLUMNS, keep="first")
    df["IsExactDuplicate"] = dup

    df["StockCodeRaw"] = df["StockCode"]
    df["StockCode"] = code
    df["IsStockCodeCaseNormalised"] = df["StockCodeRaw"] != df["StockCode"]
    df["InvoiceDay"] = df["InvoiceDate"].dt.normalize()
    df["LineValue"] = df["Quantity"].astype("float64") * df["Price"]   # unrounded
    return df, overlap_info


def quality_tables(df: pd.DataFrame, overlap_info: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    n_raw = len(df)
    s = []

    def add(stage, desc, rows):
        s.append({"Step": len(s) + 1, "Stage": stage, "Description": desc, "Rows": int(rows)})

    add("Raw rows", f"'{SHEETS[0]}' sheet", (df.SourceSheet == SHEETS[0]).sum())
    add("Raw rows", f"'{SHEETS[1]}' sheet", (df.SourceSheet == SHEETS[1]).sum())
    add("Raw rows", "Both sheets combined", n_raw)
    remaining = df
    for reason in [REASON_OVERLAP, REASON_BAD_INVOICE, REASON_BAD_DATE, REASON_TEST]:
        n = (df.ClassReason == reason).sum()
        remaining = remaining[remaining.ClassReason != reason]
        add("Removed from analysis", reason, -n)
    add("Subtotal", "Unique, valid transaction lines", len(remaining))
    nm = remaining[remaining.LineClass == CLASS_NONMERCH]
    for t, n in nm.NonMerchType.value_counts().items():
        add("Non-merchandise (kept, separated)", t, -n)
    merch = remaining[remaining.LineClass != CLASS_NONMERCH]
    add("Subtotal", "Merchandise lines (before quantity/price checks)", len(merch))
    for reason, n in merch[merch.LineClass == CLASS_EXCLUDED].ClassReason.value_counts().items():
        add("Excluded / anomalous", reason, -n)
    add("Result", CLASS_SALE + " lines", (df.LineClass == CLASS_SALE).sum())
    add("Result", CLASS_CANCEL + " lines", (df.LineClass == CLASS_CANCEL).sum())
    add("Result", "Merchandise lines used in the analysis",
        df.LineClass.isin([CLASS_SALE, CLASS_CANCEL]).sum())
    stages = pd.DataFrame(s)
    # arithmetic check: the waterfall must land exactly on the analysis total
    removed = stages.loc[stages.Rows < 0, "Rows"].sum()
    assert n_raw + removed == stages.iloc[-1].Rows, "Data-quality waterfall does not reconcile"

    merch_lines = df[df.LineClass.isin([CLASS_SALE, CLASS_CANCEL])]
    nonover = df[df.ClassReason != REASON_OVERLAP]
    c = [
        ("Overlap window", f"{overlap_info['window_start']:%Y-%m-%d %H:%M} to "
                           f"{overlap_info['window_end']:%Y-%m-%d %H:%M}", None),
        ("Overlap rows in each sheet (proven identical)", overlap_info["rows_sheet2"], None),
        ("Missing Customer ID (raw rows)", int(df.CustomerID.isna().sum()), n_raw),
        ("Missing Customer ID (merchandise lines used)", int(merch_lines.CustomerID.isna().sum()), len(merch_lines)),
        ("Missing Customer ID (merchandise cancellation lines)",
         int(merch_lines[merch_lines.LineClass == CLASS_CANCEL].CustomerID.isna().sum()),
         int((merch_lines.LineClass == CLASS_CANCEL).sum())),
        ("Missing Description (raw rows)", int(df.Description.isna().sum()), n_raw),
        ("Invalid invoice numbers", int((df.ClassReason == REASON_BAD_INVOICE).sum()), n_raw),
        ("Invalid or missing dates", int(df.InvoiceDate.isna().sum()), n_raw),
        ("Invoices prefixed 'C' (all lines, after overlap)", int(nonover.IsCancellationInvoice.sum()), len(nonover)),
        ("Invoices prefixed 'A' (all lines, after overlap)", int(nonover.Invoice.str.startswith("A").sum()), len(nonover)),
        ("Lines with negative price (after overlap)", int((nonover.Price < 0).sum()), len(nonover)),
        ("Lines with zero price (after overlap)", int((nonover.Price == 0).sum()), len(nonover)),
        ("Lines with negative quantity (after overlap)", int((nonover.Quantity < 0).sum()), len(nonover)),
        ("Cancellation lines with positive quantity (after overlap)",
         int((nonover.IsCancellationInvoice & (nonover.Quantity > 0)).sum()), int(nonover.IsCancellationInvoice.sum())),
        ("Non-standard stock codes (lines, after overlap)", int((~nonover.IsStandardStockCode).sum()), len(nonover)),
        ("Stock codes upper-cased (lines whose code contained lower-case letters)",
         int(nonover.IsStockCodeCaseNormalised.sum()), len(nonover)),
        ("Exact duplicate lines kept (copies beyond the first)", int(df.IsExactDuplicate.sum()), len(nonover)),
        ("Exact duplicate lines among merchandise lines used", int(merch_lines.IsExactDuplicate.sum()), len(merch_lines)),
        ("Extreme quantity lines |qty| >= 10,000 (merchandise, kept, flagged)",
         int(merch_lines.IsExtremeQuantity.sum()), len(merch_lines)),
        ("Distinct countries", int(nonover.Country.nunique()), None),
        ("Earliest invoice date", f"{df.InvoiceDate.min():%Y-%m-%d %H:%M}", None),
        ("Latest invoice date", f"{df.InvoiceDate.max():%Y-%m-%d %H:%M}", None),
    ]
    checks = pd.DataFrame(c, columns=["Check", "Value", "Out of"])
    pct = []
    for v, d in zip(checks["Value"], checks["Out of"]):
        pct.append(v / d if isinstance(v, (int, np.integer)) and d else None)
    checks["Share"] = pct
    return stages, checks


def main() -> None:
    raw = load_raw()
    log(f"Loaded {len(raw):,} raw rows")
    df, overlap_info = classify(raw)
    stages, checks = quality_tables(df, overlap_info)

    out_cols = ["SourceSheet", "SourceRow", "Invoice", "StockCode", "StockCodeRaw", "Description",
                "Quantity", "Price", "LineValue", "InvoiceDate", "InvoiceDay",
                "CustomerID", "Country", "LineClass", "ClassReason", "NonMerchType",
                "IsCancellationInvoice", "IsMissingCustomerID", "IsMissingDescription",
                "IsStandardStockCode", "IsStockCodeCaseNormalised", "IsExactDuplicate",
                "IsExtremeQuantity"]
    df[out_cols].to_parquet(CLASSIFIED, index=False)
    stages.to_csv(PROCESSED_DIR / "data_quality_stages.csv", index=False)
    checks.to_csv(PROCESSED_DIR / "data_quality_checks.csv", index=False)
    pd.DataFrame(RULES_DOC, columns=["Rule", "Condition", "Resulting class"]).to_csv(
        PROCESSED_DIR / "classification_rules.csv", index=False)

    log("Line classes:\n" + df.LineClass.value_counts().to_string())
    log(f"Wrote {CLASSIFIED.name}, data_quality_stages.csv, data_quality_checks.csv")


if __name__ == "__main__":
    main()
