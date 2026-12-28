"""Load both sheets of online_retail_II.xlsx into retail.raw_transactions.

Usage
    python src/load_postgres.py [--host H] [--port P] [--user U] [--dbname D]
    python src/load_postgres.py --csv-only      # just write data/raw_csv/raw_transactions.csv

Connection settings default to the standard libpq environment variables
(PGHOST, PGPORT, PGUSER, PGPASSWORD, PGDATABASE). The data is streamed to
psql's \\copy over stdin, so no intermediate file is written unless --csv-only
is given. sql/01_create_tables.sql must have been run first.
"""
from __future__ import annotations

import argparse
import io
import os
import shutil
import subprocess
import sys
from pathlib import Path

from common import PROJECT_ROOT, load_raw, log

COPY_COLUMNS = ["source_sheet", "source_row", "invoice", "stock_code", "description",
                "quantity", "invoice_date", "price", "customer_id", "country"]


def find_psql() -> str:
    exe = os.environ.get("PSQL") or shutil.which("psql")
    if exe:
        return exe
    for base in (Path("C:/Program Files/PostgreSQL"), Path("/usr/lib/postgresql")):
        if base.exists():
            hits = sorted(base.glob("*/bin/psql*"), reverse=True)
            if hits:
                return str(hits[0])
    sys.exit("psql not found: add it to PATH or set the PSQL environment variable.")


def raw_as_csv() -> bytes:
    df = load_raw().rename(columns={
        "SourceSheet": "source_sheet", "SourceRow": "source_row", "Invoice": "invoice",
        "StockCode": "stock_code", "Description": "description", "Quantity": "quantity",
        "InvoiceDate": "invoice_date", "Price": "price", "CustomerID": "customer_id",
        "Country": "country"})[COPY_COLUMNS]
    buf = io.StringIO()
    # empty fields -> NULL in COPY csv; repr-exact prices (<= 3 decimals in source)
    df.to_csv(buf, index=False, date_format="%Y-%m-%d %H:%M:%S", lineterminator="\n")
    return buf.getvalue().encode("utf-8")


def psql_base(args) -> list[str]:
    cmd = [find_psql(), "-v", "ON_ERROR_STOP=1", "-X", "-q"]
    for flag, val in (("-h", args.host), ("-p", args.port), ("-U", args.user), ("-d", args.dbname)):
        if val:
            cmd += [flag, str(val)]
    return cmd


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for opt in ("--host", "--port", "--user", "--dbname"):
        ap.add_argument(opt)
    ap.add_argument("--csv-only", action="store_true")
    args = ap.parse_args()

    data = raw_as_csv()
    if args.csv_only:
        out = PROJECT_ROOT / "data" / "raw_csv" / "raw_transactions.csv"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        log(f"Wrote {out.relative_to(PROJECT_ROOT)} ({len(data) / 1e6:.0f} MB)")
        return

    copy = (r"\copy retail.raw_transactions (" + ", ".join(COPY_COLUMNS) +
            ") FROM STDIN WITH (FORMAT csv, HEADER true, ENCODING 'UTF8')")
    subprocess.run(psql_base(args) + ["-c", "TRUNCATE retail.raw_transactions"], check=True)
    subprocess.run(psql_base(args) + ["-c", copy], input=data, check=True)
    out = subprocess.run(psql_base(args) + ["-At", "-c",
                         "SELECT source_sheet, count(*) FROM retail.raw_transactions GROUP BY source_sheet ORDER BY source_sheet"],
                         check=True, capture_output=True, text=True)
    log("Loaded into retail.raw_transactions:\n" + out.stdout.strip())


if __name__ == "__main__":
    main()
