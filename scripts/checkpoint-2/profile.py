"""Calculate the Q01–Q08 reference answers directly from the team's Parquet."""

import argparse
import hashlib
import json
from pathlib import Path

import duckdb


ROOT = Path(__file__).resolve().parents[2]
QUERIES = ROOT / "sql/data-skipping/queries"
TABLE_PARAM = "{database:Identifier}.{table:Identifier}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sample", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    manifest = json.loads((ROOT / "artifacts/checkpoint-1/clickbench-sample.json").read_text())
    with args.sample.open("rb") as sample:
        digest = hashlib.file_digest(sample, "sha256").hexdigest()
    if digest != manifest["sample_sha256"]:
        raise ValueError("Parquet SHA-256 differs from the checkpoint-1 sample")

    with duckdb.connect() as db:
        db.read_parquet(str(args.sample)).create_view("raw_hits")
        # In the published Parquet, EventDate counts days since 1970 and URL is binary.
        # The SQL workload's URL predicate searches for the literal ASCII string 'google'.
        db.execute("""
            CREATE VIEW hits AS SELECT * REPLACE (
                DATE '1970-01-01' + EventDate::INTEGER AS EventDate,
                URL::VARCHAR AS URL
            ) FROM raw_hits
        """)
        rows = db.execute("SELECT count(*) FROM hits").fetchone()[0]
        if rows != manifest["rows"]:
            raise ValueError(f"Unexpected row count: {rows}")

        answers = {}
        for path in sorted(QUERIES.glob("Q*.sql")):
            sql = path.read_text()
            count, width = db.execute(sql.replace(TABLE_PARAM, "hits")).fetchone()
            answers[path.stem[:3]] = {
                "matched_rows": count, "width_sum": width,
                "selectivity_pct": round(100 * count / rows, 6),
                "sql_sha256": hashlib.sha256(sql.encode()).hexdigest(),
            }
        if list(answers) != [f"Q{i:02d}" for i in range(1, 9)]:
            raise ValueError("Expected the eight fixed queries Q01–Q08")

        # Inspect the original counter and the most frequent counter in the sample.
        top = db.execute("""
            SELECT CounterID FROM hits GROUP BY CounterID
            ORDER BY count(*) DESC, CounterID LIMIT 1
        """).fetchone()[0]
        days = db.execute("""
            SELECT CounterID, EventDate, count(*), sum(ResolutionWidth)
            FROM hits WHERE CounterID IN (62, ?) GROUP BY CounterID, EventDate
            ORDER BY CounterID, EventDate
        """, [top]).fetchall()

    result = {
        "engine": f"DuckDB {duckdb.__version__}", "sample_sha256": digest, "rows": rows,
        "answers": answers, "q03_pct_of_q02": round(
            100 * answers["Q03"]["matched_rows"] / answers["Q02"]["matched_rows"], 6
        ),
        "most_frequent_counter": top,
        "counter_days": [
            {"counter_id": key, "date": str(day), "matched_rows": count, "width_sum": width}
            for key, day, count, width in days
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
