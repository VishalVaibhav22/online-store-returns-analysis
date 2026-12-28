"""Run the whole local pipeline in order.

    python src/run_pipeline.py              # clean, detect, summarise, Excel, validate
    python src/run_pipeline.py --with-sql   # also rebuild the PostgreSQL tables and compare (needs psql
                                            # and a running server; pass connection options after --)

Each step is a separate script and can also be run on its own. The pipeline
stops at the first failing step.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from common import log

SRC = Path(__file__).resolve().parent
STEPS = ["clean_data.py", "detect_spikes.py", "build_summaries.py", "export_excel.py"]


def run(script: str, *args: str) -> None:
    log(f"=== {script} {' '.join(args)}")
    result = subprocess.run([sys.executable, str(SRC / script), *args])
    if result.returncode != 0:
        log(f"FAILED: {script} (exit code {result.returncode})")
        sys.exit(result.returncode)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--with-sql", action="store_true", help="also run src/run_sql.py before validation")
    ap.add_argument("sql_args", nargs=argparse.REMAINDER,
                    help="options for run_sql.py after --, e.g. -- --port 5432 --user postgres")
    a = ap.parse_args()
    for step in STEPS:
        run(step)
    if a.with_sql:
        run("run_sql.py", *[x for x in a.sql_args if x != "--"])
    run("validate_results.py")
    log("pipeline finished")


if __name__ == "__main__":
    main()
