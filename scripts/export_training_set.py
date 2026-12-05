"""Export the OpenAlbedo learning data for model training.

Writes three files to an output folder (default: data/training/<date>/):
  roof_observations.parquet   model roof estimates per building (latest per roof and source)
  roof_reports.parquet        reviewed people's corrections (use --include-pending to add the rest)
  area_demand.csv             analysis counts per ~10 km tile, highest first

None of these hold personal data. Use roof_reports as labels for the roof-type classifier,
roof_observations to find disagreements with external albedo products (MODIS MCD43A3,
Landsat), and area_demand to choose where to calibrate next.

    python scripts/export_training_set.py --out data/training/latest
"""
import argparse
import sqlite3
import sys
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from openalbedo.learning.store import DEFAULT_PATH  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=str(DEFAULT_PATH))
    ap.add_argument("--out", default=str(ROOT / "data" / "training" / date.today().isoformat()))
    ap.add_argument("--include-pending", action="store_true", help="also export roof reports not yet reviewed")
    a = ap.parse_args()

    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(a.db)
    obs = pd.read_sql_query(
        """SELECT o.* FROM roof_observations o
           JOIN (SELECT building_key, albedo_source, MAX(observed_day) d FROM roof_observations
                 GROUP BY building_key, albedo_source) m
           ON o.building_key = m.building_key AND o.albedo_source = m.albedo_source AND o.observed_day = m.d""", con)
    where = "" if a.include_pending else "WHERE status = 'approved'"
    reports = pd.read_sql_query(f"SELECT * FROM roof_reports {where}", con)
    demand = pd.read_sql_query("SELECT tile, SUM(n) AS requests, COUNT(*) AS days FROM area_demand GROUP BY tile ORDER BY requests DESC", con)
    obs.to_parquet(out / "roof_observations.parquet", index=False)
    reports.to_parquet(out / "roof_reports.parquet", index=False)
    demand.to_csv(out / "area_demand.csv", index=False)
    print(f"{len(obs):,} roof observations, {len(reports):,} roof reports, {len(demand):,} tiles -> {out}")


if __name__ == "__main__":
    main()
