"""Run the PostgreSQL scripts end to end and export results for cross-checking.

Usage
    python src/run_sql.py [--host H] [--port P] [--user U] [--dbname D] [--skip-load]

Steps: 01_create_tables.sql -> load both sheets (load_postgres.py) -> 02 ... 08.
Each script's console output is saved to sql/output/<script>.txt, and the
tables the Python validator compares are exported to
data/processed/sql_validation/*.csv. Then run:  python src/validate_results.py
"""
from __future__ import annotations

import argparse
import subprocess
import sys

from common import PROCESSED_DIR, PROJECT_ROOT, log
from load_postgres import psql_base

SQL_DIR = PROJECT_ROOT / "sql"
SCRIPTS = ["02_data_cleaning.sql", "03_daily_spikes.sql", "04_product_analysis.sql",
           "05_customer_analysis.sql", "06_country_analysis.sql",
           "07_spike_root_cause.sql", "08_validation.sql"]
EXPORTS = {
    "class_counts.csv":
        "SELECT line_class, count(*) AS lines FROM retail.transactions_classified GROUP BY 1",
    "daily_spikes.csv":
        "SELECT activity_date, sales_lines, cancellation_lines, cancellation_value, "
        "cancel_to_sales_line_ratio, baseline_obs, baseline, baseline_sd, threshold, is_spike, spike_rank "
        "FROM retail.daily_spikes ORDER BY activity_date",
    "product_top10.csv":
        "SELECT excess_rank, stock_code, description, sales_lines, cancellation_lines, "
        "excess_cancellation_lines, cancellation_share FROM retail.product_summary "
        "WHERE excess_rank <= 10 ORDER BY excess_rank",
    "order_match.csv":
        "SELECT invoice, source_invoice, coalesce(products_matched_to_source >= source_invoice_products, false) "
        "AS whole_order FROM retail.cancellation_order_match",
    "country_summary.csv":
        "SELECT country, sales_lines, cancellation_lines, representation_index FROM retail.country_summary",
}


def run_script(base, name: str, out_dir) -> None:
    log(f"Running {name}")
    res = subprocess.run(base + ["-f", str(SQL_DIR / name)], capture_output=True, text=True)
    (out_dir / name.replace(".sql", ".txt")).write_text(res.stdout + res.stderr, encoding="utf-8")
    if res.returncode != 0:
        sys.exit(f"{name} failed:\n{res.stderr}")


def export(base, query: str, path) -> None:
    cmd = base + ["-c", f"\\copy ({query}) TO STDOUT WITH (FORMAT csv, HEADER true)"]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    path.write_text(res.stdout, encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    for opt in ("--host", "--port", "--user", "--dbname"):
        ap.add_argument(opt)
    ap.add_argument("--skip-load", action="store_true", help="raw table already loaded")
    args = ap.parse_args()
    base = psql_base(args)
    base = [b for b in base if b != "-q"]          # keep query output for the logs

    out_dir = SQL_DIR / "output"
    out_dir.mkdir(exist_ok=True)
    if not args.skip_load:
        run_script(base, "01_create_tables.sql", out_dir)
        cmd = [sys.executable, str(PROJECT_ROOT / "src" / "load_postgres.py")]
        for flag in ("host", "port", "user", "dbname"):
            if getattr(args, flag):
                cmd += [f"--{flag}", str(getattr(args, flag))]
        subprocess.run(cmd, check=True)
    for name in SCRIPTS:
        run_script(base, name, out_dir)

    val_dir = PROCESSED_DIR / "sql_validation"
    val_dir.mkdir(exist_ok=True)
    for fname, q in EXPORTS.items():
        export(base, q, val_dir / fname)
    # 08_validation.sql as CSV
    q = (SQL_DIR / "08_validation.sql").read_text(encoding="utf-8")
    body = q[q.index("WITH"):].rstrip().rstrip(";")
    # \copy needs the query on one line: drop '--' comments before joining lines
    body = "\n".join(line.split("--")[0] for line in body.splitlines())
    export(base, " ".join(body.split()),   # all tables are schema-qualified
           val_dir / "validation_totals.csv")
    log(f"Exported SQL results to {val_dir.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
