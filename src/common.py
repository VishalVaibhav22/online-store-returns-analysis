"""Shared paths, constants and the raw-data loader for the Online Store Returns Analysis project.

Every script imports from here so that file locations and analytical
parameters are defined exactly once.
"""
from __future__ import annotations

import time
from pathlib import Path

import pandas as pd

# Paths are resolved relative to this file, so scripts run from any directory.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAW_XLSX = PROJECT_ROOT / "online_retail_II.xlsx"          # source: never modified
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"
RAW_CACHE = PROCESSED_DIR / "raw_combined.parquet"           # typed, lossless cache of both sheets
CLASSIFIED = PROCESSED_DIR / "transactions_classified.parquet"
EXCEL_OUT = PROJECT_ROOT / "excel" / "Returns_Spike_Tracker.xlsx"

SHEETS = ["Year 2009-2010", "Year 2010-2011"]
RAW_COLUMNS = ["Invoice", "StockCode", "Description", "Quantity",
               "InvoiceDate", "Price", "Customer ID", "Country"]
# The same eight columns after loading (Customer ID renamed to CustomerID)
SOURCE_COLUMNS = [c.replace("Customer ID", "CustomerID") for c in RAW_COLUMNS]

# Analytical parameters (documented in docs/methodology.md)
BASELINE_WINDOW_DAYS = 28      # preceding calendar days used for the baseline
MIN_BASELINE_OBS = 20          # minimum valid daily ratios inside the window
SPIKE_SD_MULTIPLIER = 2.0      # threshold = baseline + 2 x sample SD
MIN_SPIKE_CANCEL_LINES = 10    # a spike day needs at least this many cancellation lines
MIN_PRODUCT_SALES_LINES = 100  # eligibility for the main product ranking

# Line classes used everywhere (Python, SQL, Power BI)
CLASS_SALE = "Merchandise sale"
CLASS_CANCEL = "Merchandise cancellation"
CLASS_NONMERCH = "Non-merchandise"
CLASS_EXCLUDED = "Excluded / anomalous"


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _read_sheet(sheet: str) -> pd.DataFrame:
    # Invoice and StockCode mix integers and text in the workbook, so they are
    # read as text. Customer ID is read as a float (blank cells -> NaN) and
    # converted to a nullable integer afterwards.
    df = pd.read_excel(
        RAW_XLSX,
        sheet_name=sheet,
        engine="openpyxl",
        dtype={"Invoice": str, "StockCode": str, "Description": str, "Country": str},
    )
    missing = set(RAW_COLUMNS) - set(df.columns)
    if missing:
        raise ValueError(f"Sheet {sheet!r} is missing columns: {missing}")
    df = df[RAW_COLUMNS].copy()
    df.insert(0, "SourceSheet", sheet)
    # Excel row number of the record (header is row 1) for full traceability
    df.insert(1, "SourceRow", range(2, len(df) + 2))
    return df


def load_raw(force: bool = False) -> pd.DataFrame:
    """Return both yearly sheets stacked, with source sheet and row recorded.

    The first call parses the workbook (a few minutes) and writes a Parquet
    cache; later calls read the cache. Pass force=True, or delete the cache,
    to re-read the workbook. The cache is invalidated automatically if the
    workbook is newer than the cache.
    """
    if (not force and RAW_CACHE.exists()
            and RAW_CACHE.stat().st_mtime >= RAW_XLSX.stat().st_mtime):
        return pd.read_parquet(RAW_CACHE)

    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    frames = []
    for sheet in SHEETS:
        log(f"Reading sheet '{sheet}' from {RAW_XLSX.name} ...")
        frames.append(_read_sheet(sheet))
    df = pd.concat(frames, ignore_index=True)

    df = df.rename(columns={"Customer ID": "CustomerID"})
    df["Invoice"] = df["Invoice"].astype("string").str.strip()
    df["StockCode"] = df["StockCode"].astype("string").str.strip()
    df["Description"] = df["Description"].astype("string")
    df["Country"] = df["Country"].astype("string")
    df["CustomerID"] = pd.to_numeric(df["CustomerID"], errors="coerce").astype("Int64")
    df["Quantity"] = pd.to_numeric(df["Quantity"], errors="coerce").astype("Int64")
    df["Price"] = pd.to_numeric(df["Price"], errors="coerce").astype("float64")
    df["InvoiceDate"] = pd.to_datetime(df["InvoiceDate"], errors="coerce")

    df.to_parquet(RAW_CACHE, index=False)
    log(f"Cached {len(df):,} raw rows to {RAW_CACHE.relative_to(PROJECT_ROOT)}")
    return df
